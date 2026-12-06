"""Generate SF0.1 SQL from a locally obtained TPC-H toolkit."""
import json
import os
from pathlib import Path
import re
import subprocess

from adapt_qgen_mysql import adapt
from tpch_queries import DESIGNS, ROOT, digest, render


def build_queries(toolkit, output):
    reference = json.loads((ROOT / "results/reference/query_sql_hashes.json").read_text())
    for model in ("source", *DESIGNS):
        (output/model).mkdir(parents=True)
    env = dict(os.environ, DSS_CONFIG=str(toolkit), DSS_QUERY=str(toolkit/"queries"))
    generated = {}
    for query in range(1, 23):
        raw = subprocess.check_output(
            [str(toolkit/"qgen"), "-a", "-d", "-s", "0.1", "-r", "1", str(query)],
            cwd=toolkit, env=env, text=True, timeout=15,
        )
        raw = re.sub(r"(?m)^--#SET ROWS_FETCH (-?\d+)[ \t]*$", r"-- TPCH_ROW_LIMIT \1", raw)
        sql = render(adapt(query, raw))
        checksum = digest(sql.encode())
        if checksum != reference[str(query)]:
            raise RuntimeError(f"Q{query} differs from the archived SF0.1 MySQL SQL hash")
        for model in ("source", *DESIGNS):
            (output/model/f"q{query:02}.sql").write_text(sql)
        generated[str(query)] = checksum
    (output/"query_sql_hashes.json").write_text(json.dumps(generated, indent=2)+"\n")
