"""Bounded source import and independent builds for the SSH pilot."""
from datetime import date
from decimal import Decimal
from pathlib import Path
import hashlib
import json
import os
import re
import subprocess
import time

from tpch_queries import DESIGNS, KEYS, ROOT, catalog, statements, views

CHUNK = 8192
KEY_WINDOW = 10000
ORDER = tuple(KEYS)
TYPES = catalog()[0]
TOKEN = re.compile(r"tpch_(source|unf|nf1|nf2|nf4)\b")
COUNTS = dict(REGION=5, NATION=25, PART=200000, SUPPLIER=10000,
              PARTSUPP=800000, CUSTOMER=150000, ORDERS=1500000)


def file_hash(path, check=lambda: None):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            check()
            digest.update(chunk)
    return digest.hexdigest()


def translate(sql, schemas):
    return TOKEN.sub(lambda m: schemas[m[1]], sql)


def generate(folder, toolkit, sf, state, check):
    manifest_path = folder / "dataset_manifest.json"
    # The entire directory is allocated once. A failed DBGEN run is retained
    # and cannot be overwritten under that experiment ID.
    if not folder.exists():
        folder.mkdir()
        argv = [str(toolkit / "dbgen"), "-s", str(sf)]
        env = dict(os.environ, DSS_CONFIG=str(toolkit), DSS_PATH=str(folder))
        with (folder / "dbgen.log").open("x") as log:
            child = subprocess.Popen(argv, cwd=folder, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                while child.poll() is None:
                    check()
                    time.sleep(0.25)
                if child.returncode:
                    raise RuntimeError(f"DBGEN exited {child.returncode}")
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=10)
        info = {"sf": sf, "argv": argv, "dataset": {}, "dbgen_sha256": file_hash(toolkit / "dbgen"),
                "distribution_sha256": file_hash(toolkit / "dists.dss"), "seed": "DBGEN defaults"}
        for relation in ORDER:
            path = folder / (relation.lower() + ".tbl")
            count = 0
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for row in stream:
                    if count % CHUNK == 0:
                        check()
                    digest.update(row)
                    count += 1
            expected = COUNTS.get(relation)
            if expected is not None and count != expected * (1 if relation in {"REGION","NATION"} else sf):
                raise RuntimeError(f"Unexpected source row count for {relation}: {count}")
            if relation == "LINEITEM" and not 1500000 * sf <= count <= 10500000 * sf:
                raise RuntimeError("LINEITEM count violates generator slot bounds")
            info["dataset"][relation] = {"rows": count, "sha256": digest.hexdigest(), "bytes": path.stat().st_size}
        state.write_json(manifest_path, info)
    if not manifest_path.is_file():
        raise RuntimeError("Incomplete DBGEN output retained. A fresh experiment ID is required")
    info = json.loads(manifest_path.read_text())
    if info["sf"] != sf:
        raise RuntimeError("Dataset scale changed")
    return info


def parse_row(raw, fields):
    if not raw.endswith(b"|\n"):
        raise ValueError("Malformed TPC-H line terminator")
    tokens = raw[:-2].decode("utf-8").split("|")
    if len(tokens) != len(fields):
        raise ValueError("Unexpected TPC-H field count")
    parsed = []
    for value, field in zip(tokens, fields):
        typ = field["mysql_type"]
        # DBGEN emits text fields directly. Empty text is not a SQL NULL marker.
        if typ in {"INT","BIGINT"}:
            if not re.fullmatch(r"-?\d+", value):
                raise ValueError("Invalid integral field")
            result = int(value)
            bits = 32 if typ == "INT" else 64
            if not -(1 << (bits - 1)) <= result < 1 << (bits - 1):
                raise ValueError("Integer outside target type")
        elif typ == "DATE":
            result = date.fromisoformat(value)
        elif typ.startswith("DECIMAL"):
            pattern = r"\d{1,13}(?:\.\d{2})?" if field["attribute"] == "L_QUANTITY" else r"-?\d{1,13}\.\d{2}"
            if not re.fullmatch(pattern, value):
                raise ValueError("Invalid exact DECIMAL field")
            result = Decimal(value)
        else:
            if len(value) > int(typ.split("(")[1][:-1]):
                raise ValueError("Text exceeds its declared domain")
            result = value
        parsed.append(result)
    return tuple(parsed)


def prepare_schema(connection, model, schemas, state):
    schema = schemas[model]
    path = ROOT / "sql/schema" / f"{model}.sql"
    ddl = tuple(statements(translate(path.read_text(), schemas)))
    with connection.cursor() as cursor:
        cursor.execute("SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s", (schema,))
        if cursor.fetchone():
            raise RuntimeError(f"Uncheckpointed schema {schema} exists. Preserve it and use reviewed recovery")
        for statement in ddl:
            cursor.execute(statement)
        cursor.execute(f"USE `{schema}`")
        if model == "source":
            cursor.execute("CREATE TABLE _pilot_batches (stage VARCHAR(96) PRIMARY KEY, position BIGINT NOT NULL, "
                           "rows_done BIGINT NOT NULL) ENGINE=InnoDB")
        for statement in views(model):
            cursor.execute(statement)
        snapshots = table_definitions(cursor, schema)
    state.mark("ddl:" + model, snapshots)


def table_definitions(cursor, schema, metadata=None):
    cursor.execute("SELECT TABLE_NAME,TABLE_TYPE FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME", (schema,))
    snapshot = {}
    for name, kind in cursor.fetchall():
        cursor.execute(f"SHOW CREATE {'VIEW' if kind == 'VIEW' else 'TABLE'} `{schema}`.`{name}`")
        row = cursor.fetchone()
        snapshot[name] = row[1]
        if metadata is not None:
            metadata[name] = {"kind":kind}
            if kind == "VIEW":
                metadata[name].update(character_set_client=row[2], collation_connection=row[3])
    return snapshot


def position(cursor, ledger, stage):
    cursor.execute(f"SELECT position, rows_done FROM {ledger} WHERE stage=%s", (stage,))
    return cursor.fetchone() or (0, 0)


def commit_batch(connection, cursor, ledger, stage, offset, count):
    cursor.execute(f"INSERT INTO {ledger} (stage,position,rows_done) VALUES (%s,%s,%s) "
                   "ON DUPLICATE KEY UPDATE position=%s,rows_done=%s",
                   (stage, offset, count, offset, count))
    connection.commit()


def load_source(connection, schema, folder, manifest, state, check):
    ledger = f"`{schema}`._pilot_batches"
    with connection.cursor() as cursor:
        for relation in ORDER:
            stage = "source:" + relation
            fields = TYPES[relation]
            cols = ", ".join(f'`{field["attribute"]}`' for field in fields)
            values = ", ".join(["%s"] * len(fields))
            insert = f"INSERT INTO `{schema}`.`{relation}` ({cols}) VALUES ({values})"
            offset, count = position(cursor, ledger, stage)
            path = folder / (relation.lower() + ".tbl")
            expected = manifest["dataset"][relation]
            if state.done(stage):
                if (offset, count) != (expected["bytes"], expected["rows"]) or state.data["done"][stage] != count:
                    raise RuntimeError(f"Completed load does not reconcile with the transactional ledger: {relation}")
                continue
            with path.open("rb") as stream:
                stream.seek(offset)
                while True:
                    check()
                    batch = []
                    for _ in range(CHUNK):
                        raw = stream.readline()
                        if not raw:
                            break
                        batch.append(parse_row(raw, fields))
                    if not batch:
                        break
                    cursor.executemany(insert, batch)
                    count += len(batch)
                    commit_batch(connection, cursor, ledger, stage, stream.tell(), count)
                    if count % (8 * CHUNK) == 0:
                        state.progress(stage, count)
                offset = stream.tell()
            if count != expected["rows"] or offset != expected["bytes"]:
                raise RuntimeError(f"Source reconciliation failed for {relation}")
            state.mark(stage, count)


def bounded_insert(statement, model, table):
    if table == "ORDER_UNF":
        statement = statement.replace("FROM tpch_source.LINEITEM l)", "FROM tpch_source.LINEITEM l WHERE l.L_ORDERKEY >= %s AND l.L_ORDERKEY < %s)")
        return statement + "\nWHERE o.O_ORDERKEY >= %s AND o.O_ORDERKEY < %s", "ORDERS", 2
    if table == "PRODUCT_UNF":
        statement = statement.replace("ON n.N_REGIONKEY=r.R_REGIONKEY)", "ON n.N_REGIONKEY=r.R_REGIONKEY\nWHERE ps.PS_PARTKEY >= %s AND ps.PS_PARTKEY < %s)")
        return statement + "\nWHERE p.P_PARTKEY >= %s AND p.P_PARTKEY < %s", "PART", 2
    special = {
        "ORDER_LINE_FLAT": ("LINEITEM","l"), "PRODUCT_SUPPLIER_FLAT": ("PARTSUPP","ps"),
        "ORDERS_WIDE": ("ORDERS","o"), "SUPPLIER_WIDE": ("SUPPLIER","s"),
    }
    aliases = dict(REGION="r", NATION="n", PART="p", SUPPLIER="s", PARTSUPP="ps",
                   CUSTOMER="c", ORDERS="o", LINEITEM="l")
    relation, alias = special.get(table, (table.replace("_RESIDUAL",""), "src_missing"))
    predicate = "AND" if table.endswith("_RESIDUAL") or table == "SUPPLIER_WIDE" else "WHERE"
    if not table.endswith("_RESIDUAL") and table not in special:
        alias = aliases[table]
    key = KEYS[relation][0]
    return f"{statement}\n{predicate} {alias}.{key} >= %s AND {alias}.{key} < %s", relation, 1


def transform_statements(model):
    for statement in statements((ROOT / "sql/schema/forward_mapping.sql").read_text()):
        match = re.search(r"INSERT INTO tpch_(unf|nf1|nf2|nf4)\.`(\w+)`", statement)
        if match and match[1] == model:
            yield statement, match[2]


def build_design(connection, model, schemas, state, check):
    source = schemas["source"]
    ledger = f"`{source}`._pilot_batches"
    for statement,table in transform_statements(model):
        stage = f"transform:{model}:{table}"
        statement, relation, repetitions = bounded_insert(statement, model, table)
        sql = translate(statement, schemas)
        if sql.count("%s") != repetitions * 2:
            raise RuntimeError(f"Invalid batch predicate for {table}")
        with connection.cursor() as cursor:
            lower, count = position(cursor, ledger, stage)
            key = KEYS[relation][0]
            cursor.execute(f"SELECT MAX(`{key}`) FROM `{source}`.`{relation}`")
            upper = cursor.fetchone()[0]
            if state.done(stage):
                if state.data["done"][stage] != count or (upper is not None and lower <= upper):
                    raise RuntimeError(f"Completed transform does not reconcile with its ledger: {table}")
                continue
            while upper is not None and lower <= upper:
                check()
                end = lower + KEY_WINDOW
                cursor.execute(sql, (lower, end) * repetitions)
                count += cursor.rowcount
                commit_batch(connection, cursor, ledger, stage, end, count)
                lower = end
                if lower % (10 * KEY_WINDOW) == 0:
                    state.progress(stage, count)
            state.mark(stage, count)
