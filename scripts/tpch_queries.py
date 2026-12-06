"""Compile official default-template SQL against only the selected layout."""
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[1]
DESIGNS = ("unf", "nf1", "nf2", "nf4")
KEYS = {
    "REGION": ("R_REGIONKEY",), "NATION": ("N_NATIONKEY",),
    "PART": ("P_PARTKEY",), "SUPPLIER": ("S_SUPPKEY",),
    "PARTSUPP": ("PS_PARTKEY", "PS_SUPPKEY"), "CUSTOMER": ("C_CUSTKEY",),
    "ORDERS": ("O_ORDERKEY",), "LINEITEM": ("L_ORDERKEY", "L_LINENUMBER"),
}
# SQL spellings in strings and comments must survive the relation rewrite.
TOKEN = re.compile(r"--[^\n]*|/\*[\s\S]*?\*/|'(?:''|[^'])*'|[a-zA-Z_][a-zA-Z_0-9]*|;")


def digest(value):
    return hashlib.sha256(value).hexdigest()


def catalog():
    columns = defaultdict(list)
    groups = defaultdict(list)
    with (ROOT / "design/gate02/source_dictionary.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            columns[row["relation"]].append(row)
    with (ROOT / "design/gate02/attribute_mapping.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            model = "nf4" if row["design"] == "nf4_candidate" else row["design"]
            key = (model, row["source_table"], row["target_table"], row["slot"])
            groups[key].append(row)
    return dict(columns), dict(groups)


def statements(sql):
    start = 0
    for token in TOKEN.finditer(sql):
        if token[0] == ";":
            yield sql[start:token.start()].strip()
            start = token.end()
    if sql[start:].strip():
        raise ValueError("Unterminated SQL")


def render(sql):
    return TOKEN.sub(lambda token: "q_" + token[0].upper()
                     if token[0].upper() in KEYS else token[0], sql)


def views(model):
    columns, groups = catalog()
    for relation, fields in columns.items():
        names = [c["attribute"] for c in fields]
        projections = []
        for (design, origin, table, slot), rows in groups.items():
            if (design, origin) != (model, relation):
                continue
            target = {r["source_attribute"]: r["target_attribute"] for r in rows}
            role = rows[0]["occurrence_role"]
            predicate = f" WHERE `{target[KEYS[relation][0]]}` IS NOT NULL" if slot else ""
            values = ", ".join(f"`{target[name]}` AS `{name}`" for name in names)
            projections.append(
                f"SELECT {values}, '{table}' AS _physical, '{role}' AS _role, "
                f"{int(table.endswith('_RESIDUAL'))} AS _residual FROM `{table}`{predicate}"
            )
        if not projections:
            raise ValueError(f"No occurrence mapping for {model}/{relation}")
        yield f"CREATE VIEW `raw_{relation}` AS " + " UNION ALL ".join(projections)
        # Only master entities may legitimately be represented more than once.
        # Consistency and multiplicity are checked against raw_* before timing.
        unique = (model in {"source", "nf4"} or relation in {"LINEITEM", "PARTSUPP"}
                  or (model == "nf2" and relation in {"ORDERS", "PART"})
                  or (model == "unf" and relation in {"ORDERS", "PART"}))
        distinct = "" if unique else "DISTINCT "
        yield f"CREATE VIEW `q_{relation}` AS SELECT {distinct}" + ", ".join(
            f"`{name}`" for name in names
        ) + f" FROM `raw_{relation}`"
