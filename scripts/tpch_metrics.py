"""Stream reconstruction, measure storage and redundancy, and time pilot SQL."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from itertools import groupby, zip_longest
import re
import time
from uuid import uuid4

from pymysql.cursors import SSCursor
from tpch_data import KEY_WINDOW, TYPES, bounded_insert, file_hash, parse_row, transform_statements, translate
from tpch_queries import KEYS, ROOT, catalog, statements
from validate_relation import canonical_value, compare_relation

ORDER_FIELDS = {
    1: (0,1), 2: (0,2,1,3), 3: (1,2), 4: (0,), 5: (1,), 7: (0,1,2),
    8: (0,), 9: (0,1), 10: (2,), 11: (1,), 12: (0,), 13: (1,0),
    15: (0,), 16: (3,0,1,2), 18: (4,3), 20: (0,), 21: (1,0), 22: (0,),
}
LIMITS = {2: 100, 3: 10, 10: 20, 18: 100, 21: 100}
MAX_ROWS = 100000
VALIDATION_MS = 180000
BENCHMARK_MS = 120000


def now():
    return datetime.now(timezone.utc).isoformat()


def row_bytes(row):
    encoded = [canonical_value(value) for value in row]
    return b"".join(tag + len(raw).to_bytes(8, "big") + raw for tag, raw in encoded)


def key_indexes(relation):
    names = [field["attribute"] for field in TYPES[relation]]
    return tuple(names.index(key) for key in KEYS[relation])


def order_clause(relation):
    return ", ".join(f"`{key}`" for key in KEYS[relation])


def leading_rows(stream, fields, indexes, check):
    """Yield complete leading-key groups in their canonical PK order."""
    prior = None
    pending = []
    while True:
        start = stream.tell()
        line = stream.readline()
        row = parse_row(line, fields) if line else None
        key = row[indexes[0]] if row is not None else None
        if pending and key != prior:
            yield prior, start, sorted(pending, key=lambda value: tuple(value[i] for i in indexes))
            pending = []
        if row is None:
            return
        if prior != key:
            check()
            if prior is not None and key < prior:
                raise RuntimeError("Generator leading keys are out of order")
        prior = key
        pending.append(row)


def verify_import(connection, schema, folder, manifest, state, check):
    for relation, fields in TYPES.items():
        stage = "import_validation:"+relation
        if state.done(stage):
            if state.data["done"][stage]["rows"] != manifest["dataset"][relation]["rows"]:
                raise RuntimeError(f"Existing source verification disagrees for {relation}")
            continue
        indexes = key_indexes(relation)
        names = [f["attribute"] for f in fields]
        pk = KEYS[relation][0]
        qualified = f"`{schema}`.`{relation}`"
        range_sql = (f"SELECT * FROM {qualified} FORCE INDEX (PRIMARY) "
                     f"WHERE `{pk}` >= %s AND `{pk}` < %s ORDER BY {order_clause(relation)}")
        partial = state.data["done"].get(stage+":range",
            dict(offset=0, next_key=-(2**63), rows=0, chain="0"*64))
        with (folder/(relation.lower()+".tbl")).open("rb") as stream:
            stream.seek(partial["offset"])
            expected = []
            for key, offset, group in leading_rows(stream, fields, indexes, check):
                expected.extend(group)
                if len(expected) >= 8192 or offset == manifest["dataset"][relation]["bytes"]:
                    with connection.cursor() as cursor:
                        cursor.execute(range_sql, (partial["next_key"],key+1))
                        result = compare_relation(expected,cursor,names,indexes)
                    partial = dict(offset=offset,next_key=key+1,rows=partial["rows"]+result.rows,
                                   chain=sha256((partial["chain"]+result.sha256).encode("ascii")).hexdigest())
                    state.mark(stage+":range",partial)
                    expected = []
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT `{pk}` FROM {qualified} FORCE INDEX (PRIMARY) WHERE `{pk}` >= %s LIMIT 1",
                           (partial["next_key"],))
            if cursor.fetchone() is not None or partial["rows"] != manifest["dataset"][relation]["rows"]:
                raise RuntimeError(f"Extra or missing source rows for {relation}")
        state.mark(stage,dict(rows=partial["rows"],sha256=partial["chain"],digest_kind="ordered range hash chain"))


def logical_width(field, value):
    if value is None:
        return 0
    typ = field["mysql_type"]
    if typ in {"BIGINT", "INT", "DATE", "DECIMAL(15,2)"}:
        return {"BIGINT": 8, "INT": 4, "DATE": 3, "DECIMAL(15,2)": 7}[typ]
    return len(value.encode("utf-8"))


def source_payload(folder, manifest, state, check):
    """Compute one-copy byte weights from the authenticated DBGEN stream."""
    totals = {}
    for relation, fields in TYPES.items():
        stage = "source_payload:" + relation
        path = folder / (relation.lower() + ".tbl")
        meta = manifest["dataset"][relation]
        snapshot = state.data["done"].get(stage)
        if snapshot:
            if file_hash(path, check) != meta["sha256"]:
                raise RuntimeError(f"Authenticated dataset changed: {relation}")
            totals.update(snapshot)
            continue
        text = [(i,f["mysql_type"].startswith("CHAR(")) for i,f in enumerate(fields)
                if "CHAR" in f["mysql_type"]]
        widths = [0]*len(fields)
        digest = sha256()
        rows = 0
        parent, children = None, 0
        maximum = {"LINEITEM":7, "PARTSUPP":4}.get(relation)
        with path.open("rb") as stream:
            for line in stream:
                if rows % 8192 == 0:
                    check()
                digest.update(line)
                rows += 1
                if maximum:
                    key = line.split(b"|",1)[0]
                    children = children+1 if key == parent else 1
                    parent = key
                    if children > maximum:
                        raise RuntimeError(f"Source group exceeds slot capacity: {relation}")
                if text:
                    if not line.endswith(b"|\n"):
                        raise RuntimeError("Invalid authenticated source delimiter")
                    pieces = line[:-2].split(b"|")
                    if len(pieces) != len(fields):
                        raise RuntimeError("Invalid authenticated source row shape")
                    for i,char in text:
                        widths[i] += len(pieces[i].rstrip(b" ") if char else pieces[i])
        if rows != meta["rows"] or digest.hexdigest() != meta["sha256"]:
            raise RuntimeError(f"Authenticated dataset changed: {relation}")
        result = {}
        for i,field in enumerate(fields):
            size = widths[i] if "CHAR" in field["mysql_type"] else rows*logical_width(field, 0)
            result[relation+"."+field["attribute"]] = [rows,size]
        state.mark(stage,result)
        totals.update(result)
    return totals


def validate_layout(reader, source_reader, schemas, model, baseline, state, check):
    """Verify stored physical tuples against indexed windows of the lossless forward mapping."""
    source, measured = schemas["source"], schemas[model]
    physical = defaultdict(list)
    _, mapping = catalog()
    for (design, _, table, _), rows in mapping.items():
        if design == model:
            # INSERT/DDL physical order is restored below using target column names.
            physical[table].extend(rows)
    combined = defaultdict(lambda: [0,0])
    ddl = (ROOT/"sql/schema"/f"{model}.sql").read_text()
    for sql,table in transform_statements(model):
        stage = f"physical_validation:{model}:{table}"
        final = state.data["done"].get(stage)
        if final is None:
            cols = re.search(r"INSERT INTO [^\n]+? \(([^\n]*)\)\n",sql)[1]
            names = re.findall(r"`([^`]+)`",cols)
            column_mapping = {field["target_attribute"]:field for field in physical[table]}
            fields = [column_mapping[name] for name in names]
            pk = re.search(rf"CREATE TABLE `tpch_{model}`\.`{table}` \(.*?PRIMARY KEY \(([^)]+)\)",ddl,re.S)[1]
            key_names = re.findall(r"`([^`]+)`",pk)
            indexes = tuple(names.index(key) for key in key_names)
            order_positions = ", ".join(str(i+1) for i in indexes)
            bounded, relation, repetitions = bounded_insert(sql,model,table)
            expected_sql = translate(bounded[re.search(r"INSERT INTO [^\n]*\n",bounded).end():],schemas)
            expected_sql += f" ORDER BY {order_positions}"
            first = key_names[0]
            actual_sql = (f"SELECT {cols} FROM `{measured}`.`{table}` FORCE INDEX (PRIMARY) "
                          f"WHERE `{first}` >= %s AND `{first}` < %s ORDER BY {pk}")
            driver = KEYS[relation][0]
            with source_reader.cursor() as cursor:
                cursor.execute(f"SELECT MAX(`{driver}`) FROM `{source}`.`{relation}`")
                upper = cursor.fetchone()[0]
            partial = state.data["done"].get(stage+":range",dict(next_key=0,rows=0,totals={},chain="0"*64))
            sums = defaultdict(lambda:[0,0],partial["totals"])
            fixed = {"BIGINT":8,"INT":4,"DATE":3,"DECIMAL(15,2)":7}
            weights = [(sums[f["source_table"]+"."+f["source_attribute"]], fixed.get(f["target_type"]))
                       for f in fields]
            end = object()
            lower = partial["next_key"]
            while upper is not None and lower <= upper:
                check()
                stop = min(lower+KEY_WINDOW,upper+1)
                digest = sha256()
                with reader.cursor(SSCursor) as actual, source_reader.cursor(SSCursor) as expected:
                    actual.execute(actual_sql,(lower,stop))
                    expected.execute(expected_sql,(lower,stop)*repetitions)
                    for left,right in zip_longest(expected,actual,fillvalue=end):
                        if left is end or right is end or left != right:
                            raise RuntimeError(f"Stored row differs from the exact forward projection: {model}/{table}")
                        for value,(total,width) in zip(right,weights):
                            if value is not None:
                                total[0] += 1
                                total[1] += width if width is not None else len(value.encode("utf-8"))
                        digest.update(row_bytes(right))
                        partial["rows"] += 1
                partial.update(next_key=stop,totals=dict(sums),
                               chain=sha256((partial["chain"]+digest.hexdigest()).encode("ascii")).hexdigest())
                state.mark(stage+":range",partial)
                lower = stop
            with reader.cursor() as cursor:
                cursor.execute(f"SELECT 1 FROM `{measured}`.`{table}` WHERE `{first}` < 0 OR `{first}` >= %s LIMIT 1",(lower,))
                if cursor.fetchone() is not None:
                    raise RuntimeError(f"Unexpected row outside the source key domain: {model}/{table}")
            if partial["rows"] != state.data["done"][f"transform:{model}:{table}"]:
                raise RuntimeError(f"Validation count differs from committed transform ledger: {model}/{table}")
            final = dict(rows=partial["rows"],sha256=partial["chain"],
                         totals={key:value for key,value in sums.items() if value[0]})
            state.mark(stage, final)
        for identity,(count,size) in final["totals"].items():
            combined[identity][0] += count
            combined[identity][1] += size
    if set(combined) != set(baseline):
        raise RuntimeError(f"Source attribute coverage mismatch for {model}")
    result = []
    for identity,(count,size) in sorted(combined.items()):
        source_count,source_bytes=baseline[identity]
        if count < source_count or size < source_bytes:
            raise RuntimeError(f"Original occurrences not preserved: {model}/{identity}")
        relation,field=identity.split(".")
        result.append(dict(schema=model,source_table=relation,source_attribute=field,
            target_table="all mapped base tables",role="one representative per original fact",
            total_occurrences=count,redundant_occurrences=count-source_count,
            total_bytes=size,redundant_bytes=size-source_bytes,
            dependency_rule="validated lossless projection and canonical source occurrence",
            exclusion_reason="NULL slots and physical overhead excluded"))
    return result


def storage(connection, model, schema, datadir):
    result = []
    with connection.cursor() as cursor:
        cursor.execute("SET SESSION information_schema_stats_expiry=0")
        for reading in range(1,4):
            cursor.execute("SELECT TABLE_NAME, DATA_LENGTH, INDEX_LENGTH, DATA_FREE "
                           "FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE' "
                           "ORDER BY TABLE_NAME", (schema,))
            for table, data, index, free in cursor.fetchall():
                path = datadir / schema / (table+".ibd")
                if path.resolve() != path or not path.is_file():
                    raise RuntimeError(f"Missing private tablespace for {model}/{table}")
                info = path.stat()
                result.append(dict(schema=model, table=table, read_index=reading, data_bytes=data,
                                   index_bytes=index, data_free_bytes=free, physical_allocated_bytes=info.st_blocks*512,
                                   apparent_bytes=info.st_size, timestamp=now(), status="observed"))
        for table in {item["table"] for item in result}:
            cursor.execute(f"SHOW INDEX FROM `{schema}`.`{table}`")
            # Store plain JSON lists, including any automatically created supporting indexes.
            indexes = list(cursor.fetchall())
            for item in result:
                if item["table"] == table:
                    item["indexes"] = indexes
    if not result:
        raise RuntimeError(f"No measured base tables in {model}")
    return result


def fetch_bounded(cursor):
    rows = cursor.fetchmany(MAX_ROWS + 1)
    if len(rows) > MAX_ROWS:
        raise RuntimeError("Query result exceeds the reviewed client bound")
    return list(rows)


def execute_sql(worker, observer, schema, sql, timed):
    worker.select_db(schema)
    with worker.cursor() as settings:
        settings.execute("SET SESSION max_execution_time=%s", (BENCHMARK_MS if timed else VALIDATION_MS,))
    parts = list(statements(sql))
    tags = [f"/*tpch_{uuid4().hex}*/" for _ in parts]
    with worker.cursor(SSCursor) as cursor:
        if timed:
            with observer.cursor() as inspect:
                inspect.execute("SELECT THREAD_ID FROM performance_schema.threads WHERE PROCESSLIST_ID=%s",
                                (worker.thread_id(),))
                thread_id, = inspect.fetchone()
        rows = None
        created_view = False
        started = time.perf_counter_ns()
        try:
            for index, (tag, statement) in enumerate(zip(tags, parts)):
                cursor.execute(tag + " " + statement)
                if len(parts) == 3 and index == 0:
                    created_view = True
                if cursor.description:
                    rows = fetch_bounded(cursor)
                if len(parts) == 3 and index == 2:
                    created_view = False
        finally:
            if created_view:
                cursor.execute(parts[-1])
        client = time.perf_counter_ns() - started
    if rows is None:
        raise RuntimeError("No result set")
    if not timed:
        return rows, {}
    events = []
    with observer.cursor() as inspect:
        for tag in tags:
            inspect.execute(
                "SELECT EVENT_ID,TIMER_WAIT,ROWS_EXAMINED,ROWS_SENT,MYSQL_ERRNO "
                "FROM performance_schema.events_statements_history WHERE THREAD_ID=%s "
                "AND LEFT(SQL_TEXT,%s)=%s", (thread_id,len(tag),tag))
            matches = inspect.fetchall()
            if len(matches) != 1 or matches[0][1] is None or matches[0][1] <= 0 or matches[0][4]:
                raise RuntimeError("Statement event missing, duplicated or invalid")
            events.append(matches[0])
    server = sum(event[1] for event in events)
    return rows, dict(thread_id=thread_id, event_id=";".join(str(event[0]) for event in events),
                      server_timer_ps=server, client_elapsed_ns=client,
                      server_latency_ms=server/1e9, client_latency_ms=client/1e6,
                      rows_examined=sum(event[2] for event in events), rows_returned=len(rows))


def explain(worker, schema, sql):
    worker.select_db(schema)
    parts = list(statements(sql))
    with worker.cursor() as cursor:
        if len(parts) == 3:
            cursor.execute(parts[0])
        try:
            cursor.execute("EXPLAIN FORMAT=JSON " + parts[1 if len(parts) == 3 else 0])
            return cursor.fetchone()[0]
        finally:
            if len(parts) == 3:
                cursor.execute(parts[2])


def grouped(query, rows):
    indexes = ORDER_FIELDS.get(query)
    if not indexes:
        return [((), Counter(row_bytes(row) for row in rows))]
    groups = []
    seen = set()
    for key, members in groupby(rows, lambda row: row_bytes(tuple(row[i] for i in indexes))):
        if key in seen:
            raise RuntimeError(f"Noncontiguous equal ORDER BY keys in Q{query}")
        seen.add(key)
        groups.append((key, Counter(row_bytes(row) for row in members)))
    return groups


def compare_query(query, reference, actual, full_reference=None):
    expected = grouped(query, reference)
    observed = grouped(query, actual)
    if expected == observed:
        return
    limit = LIMITS.get(query)
    if not limit or len(actual) != limit or len(reference) != limit or full_reference is None:
        raise RuntimeError(f"Query validation mismatch Q{query}")
    unrestricted = grouped(query, full_reference())
    for bounded in (expected, observed):
        if bounded[:-1] != unrestricted[:len(bounded)-1] or len(bounded) > len(unrestricted):
            raise RuntimeError(f"Non-boundary Top-N mismatch Q{query}")
        boundary, subset = bounded[-1]
        key, population = unrestricted[len(bounded)-1]
        if boundary != key or any(count > population[row] for row, count in subset.items()):
            raise RuntimeError(f"Invalid boundary tie selection Q{query}")


def result_hash(query, rows):
    digest = sha256()
    for key, bag in grouped(query, rows):
        digest.update(len(key).to_bytes(8,"big") + bytes(key))
        for row, count in sorted(bag.items()):
            digest.update(len(row).to_bytes(8,"big") + row + count.to_bytes(8,"big"))
    return digest.hexdigest()


def full_limit_sql(sql):
    unbounded, removed = re.subn(r"\bLIMIT \d+;\s*$", ";\n", sql)
    if removed != 1:
        raise RuntimeError("Cannot construct Top-N validation query")
    return unbounded
