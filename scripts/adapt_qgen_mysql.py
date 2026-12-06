"""Translate one official QGEN output stream produced by the MYSQL build.

Run QGEN in official default-substitution mode (-d), with an approved scale
factor, one query ID, and without the default-rowcount override (-N). This
adapter preserves parameters and order, adapting only row limits and interval
syntax used by the supplied templates. It does not execute SQL.
"""

import argparse
import re
import sys


ROW_COUNTS = {2: 100, 3: 10, 10: 20, 18: 100, 21: 100}
MARKER = re.compile(r"(?m)^-- TPCH_ROW_LIMIT (-?\d+)[ \t]*$")
TOKENS = re.compile(
    r"--[^\n]*|/\*[\s\S]*?\*/|'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|`(?:``|[^`])*`|"
    r"\binterval\s+'(?P<amount>\d+)'\s+(?P<unit>day|month|year)\b"
    r"(?:\s*\((?P<precision>\d+)\))?|;",
    re.IGNORECASE,
)


def adapt(query_id, output):
    if not 1 <= query_id <= 22:
        raise ValueError("TPC-H query ID must be between 1 and 22")
    expected = ROW_COUNTS.get(query_id, -1)
    markers = list(MARKER.finditer(output))
    if len(markers) != 1 or int(markers[0][1]) != expected:
        raise ValueError(f"Q{query_id} requires one terminal row-limit marker with value {expected}")
    marker = markers[0]
    if output[marker.end():].strip():
        raise ValueError("Unexpected SQL after the row-limit marker")
    sql = output[:marker.start()].rstrip()

    def convert_interval(token):
        if token["amount"] is None:
            return token[0]
        if token["precision"] and len(token["amount"]) > int(token["precision"]):
            raise ValueError("Interval literal exceeds declared precision")
        return f"INTERVAL {token['amount']} {token['unit'].upper()}"

    sql = TOKENS.sub(convert_interval, sql)
    statements = [token for token in TOKENS.finditer(sql) if token[0] == ";"]
    expected_statements = 3 if query_id == 15 else 1
    if len(statements) != expected_statements or statements[-1].end() != len(sql):
        raise ValueError(f"Q{query_id} did not emit the expected complete statement sequence")
    if expected > 0:
        sql = f"{sql[:-1].rstrip()}\nLIMIT {expected};"
    return sql + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query_id", type=int)
    args = parser.parse_args()
    try:
        sys.stdout.write(adapt(args.query_id, sys.stdin.read()))
    except ValueError as error:
        parser.error(str(error))
