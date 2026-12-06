"""Run the serial SF0.1 comparison on a caller-provided private MySQL socket."""
import argparse
from contextlib import ExitStack
import getpass
import json
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from query_build import build_queries
from tpch_data import build_design, file_hash, generate, load_source, prepare_schema
from tpch_queries import DESIGNS, ROOT
from workload import export_csv, work_queries


class State:
    def __init__(self, directory, identity):
        self.directory = directory
        self.data = {"identity": identity, "done": {}}
        self.attempts = []
        self.write_json(directory/"journal.json", self.data)

    @staticmethod
    def write_json(path, data):
        temporary = path.with_suffix(".tmp")
        with temporary.open("w") as stream:
            json.dump(data, stream, ensure_ascii=True)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)

    def done(self, key):
        return key in self.data["done"]

    def mark(self, key, result):
        self.data["done"][key] = result
        self.write_json(self.directory/"journal.json", self.data)

    def progress(self, phase, count):
        print(f"{phase} {count}", flush=True)

    def attempt(self, record):
        with (self.directory/"attempts.jsonl").open("a") as stream:
            stream.write(json.dumps(record)+"\n")
            stream.flush()
            os.fsync(stream.fileno())
        self.attempts.append(record)


def toolkit_path(path):
    path = path.resolve()
    if not (path/"dists.dss").is_file():
        raise ValueError("Toolkit directory must contain dists.dss")
    for filename in ("dbgen", "qgen"):
        executable = path/filename
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise ValueError(f"Build {filename} in the toolkit directory first")
    if any(not (path/"queries"/f"{q}.sql").is_file() for q in range(1, 23)):
        raise ValueError("The toolkit must include all 22 original query templates")
    return path


def connect(socket, user, password, autocommit):
    import pymysql
    from tpch_metrics import VALIDATION_MS

    connection = pymysql.connect(unix_socket=str(socket), user=user, password=password,
                                 autocommit=autocommit, charset="utf8mb4", connect_timeout=5,
                                 read_timeout=200, write_timeout=20)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET SESSION sql_mode='ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION,"
                           "ERROR_FOR_DIVISION_BY_ZERO,NO_ZERO_DATE,NO_ZERO_IN_DATE'")
            cursor.execute("SET SESSION time_zone='+00:00', max_execution_time=%s", (VALIDATION_MS,))
            cursor.execute("SET SESSION foreign_key_checks=1")
    except Exception:
        connection.close()
        raise
    return connection


def preflight(connection, socket, datadir, schemas):
    with connection.cursor() as cursor:
        cursor.execute("SELECT @@version, @@datadir, @@socket, @@skip_networking, @@performance_schema, "
                       "@@innodb_page_size, @@innodb_file_per_table, @@innodb_buffer_pool_size")
        version, actual_data, actual_socket, skip_net, perf, page_size, file_per_table, buffer = cursor.fetchone()
        if (version.split("-")[0] != "8.0.44" or Path(actual_data).resolve() != datadir
                or Path(actual_socket).resolve() != socket):
            raise RuntimeError("Expected MySQL 8.0.44 with the exact supplied private socket and datadir")
        if (skip_net, perf, page_size, file_per_table) != (1, 1, 16384, 1):
            raise RuntimeError("Require skip_networking, Performance Schema and 16 KiB InnoDB file-per-table")
        cursor.execute("SELECT COUNT(*) FROM information_schema.plugins "
                       "WHERE PLUGIN_NAME='mysqlx' AND PLUGIN_STATUS='ACTIVE'")
        if cursor.fetchone()[0]:
            raise RuntimeError("Disable the MySQL X Plugin before running the experiment")
        cursor.execute("SELECT NAME,ENABLED FROM performance_schema.setup_consumers WHERE NAME IN "
                       "('global_instrumentation','thread_instrumentation','events_statements_current',"
                       "'events_statements_history')")
        consumers = dict(cursor.fetchall())
        if len(consumers) != 4 or set(consumers.values()) != {"YES"}:
            raise RuntimeError("Enable Performance Schema statement history and thread instrumentation")
        cursor.execute("SELECT GET_LOCK(%s,0)", ("normalization_sf01_runner",))
        if cursor.fetchone()[0] != 1:
            raise RuntimeError("Another runner already holds this experiment ID")
        for name in schemas.values():
            cursor.execute("SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s", (name,))
            if cursor.fetchone():
                raise RuntimeError(f"Refusing to reuse or overwrite existing schema {name}")
    return dict(version=version, innodb_page_size=page_size, innodb_buffer_pool_bytes=buffer)


def run(args):
    from tpch_metrics import now, source_payload, storage, validate_layout, verify_import

    toolkit = toolkit_path(args.toolkit)
    socket, datadir = args.socket.resolve(strict=True), args.datadir.resolve(strict=True)
    if (not stat.S_ISSOCK(socket.stat().st_mode) or not datadir.is_dir() or
            any(path.stat().st_uid != os.getuid() for path in (socket, socket.parent, datadir))):
        raise ValueError("Supply a private MySQL socket and datadir owned by the invoking user")
    if any(path.stat().st_mode & 0o077 for path in (socket.parent, datadir)):
        raise ValueError("Use private socket and data directories with mode 0700")
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or args.output.is_symlink():
        raise ValueError("Use a new output directory")
    schemas = {name: f"norm_{args.id}_{name}" for name in ("source", *DESIGNS)}
    password = getpass.getpass("Private MySQL password: ") if args.ask_password else ""
    with ExitStack() as stack:
        writer = stack.enter_context(connect(socket, args.user, password, False))
        metadata = preflight(writer, socket, datadir, schemas)
        reader = stack.enter_context(connect(socket, args.user, password, True))
        observer = stack.enter_context(connect(socket, args.user, password, True))
        output.mkdir()
        state = State(output, dict(experiment_id=args.id, sf=0.1, schemas=schemas, mysql=metadata,
                                   started_at=now(), dbgen_sha256=file_hash(toolkit/"dbgen"),
                                   qgen_sha256=file_hash(toolkit/"qgen")))
        try:
            build_queries(toolkit, output/"queries")
            print("Generate and hash the common SF0.1 dataset", flush=True)
            dataset = output/"data"
            manifest = generate(dataset, toolkit, 0.1, state, check=lambda: None)
            baseline = source_payload(dataset, manifest, state, check=lambda: None)
            prepare_schema(writer, "source", schemas, state)
            print("Load and verify all eight source tables", flush=True)
            load_source(writer, schemas["source"], dataset, manifest, state, check=lambda: None)
            verify_import(observer, schemas["source"], dataset, manifest, state, check=lambda: None)
            for model in DESIGNS:
                print(f"Materialize and verify {model}", flush=True)
                prepare_schema(writer, model, schemas, state)
                build_design(writer, model, schemas, state, check=lambda: None)
                state.mark("redundancy:"+model, validate_layout(reader, observer, schemas, model, baseline,
                                                                 state, check=lambda: None))
                state.mark("storage:"+model, storage(observer, model, schemas[model], datadir))
            work_queries(reader, observer, schemas, output/"queries", state, check=lambda: None)
            done = state.data["done"]
            committed = [r for r in state.attempts if r["status"] == "committed"]
            if len(committed) != 352 or sum(r["kind"] == "measured" for r in committed) != 264:
                raise RuntimeError("The serial schedule did not produce all expected measurements")
            export_csv(output/"latency.csv", state.attempts)
            export_csv(output/"storage.csv", [r for m in DESIGNS for r in done["storage:"+m]])
            export_csv(output/"redundancy.csv", [r for m in DESIGNS for r in done["redundancy:"+m]])
            state.mark("complete", {"at": now()})
        except (Exception, KeyboardInterrupt) as error:
            state.write_json(output/"outcome.json", {"status": "interrupted" if isinstance(error, KeyboardInterrupt)
                             else "failed", "reason": type(error).__name__, "at": now()})
            raise
        state.write_json(output/"outcome.json", {"status": "completed", "at": now()})
    print(f"Results saved in {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_subparsers(dest="action", required=True)
    check = action.add_parser("check", help="Validate the layouts offline; optionally verify QGEN output")
    check.add_argument("--toolkit", type=Path)
    start = action.add_parser("run", help="Build and measure a fresh SF0.1 experiment")
    start.add_argument("--toolkit", type=Path, required=True)
    start.add_argument("--socket", type=Path, required=True)
    start.add_argument("--datadir", type=Path, required=True)
    start.add_argument("--id", required=True)
    start.add_argument("--output", type=Path, required=True)
    start.add_argument("--user", default="root")
    start.add_argument("--ask-password", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "check":
        from verify_pilot import main as check_fixture
        check_fixture()
        if args.toolkit:
            from tempfile import TemporaryDirectory
            scratch = ROOT/"work"
            scratch.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=scratch) as folder:
                build_queries(toolkit_path(args.toolkit), Path(folder)/"queries")
            print("Q1–Q22 SQL hashes match the archived experiment.")
        return
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,30}", args.id):
        parser.error("Use a new experiment ID of 3–31 lowercase letters, digits or underscores")
    try:
        run(args)
    except KeyboardInterrupt:
        parser.exit(130, "Interrupted. Preserve the output and use a new experiment ID.\n")
    except Exception as error:
        parser.exit(1, f"Experiment failed: {error}\n")


if __name__ == "__main__":
    main()
