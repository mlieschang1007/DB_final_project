"""Offline pilot preflight using a small in-memory relational fixture."""
from collections import Counter
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tpch_data import TYPES, bounded_insert, parse_row
from tpch_metrics import compare_query
from tpch_queries import DESIGNS, KEYS, ROOT, catalog, statements, views

MODELS = ("source", *DESIGNS)


def fixture():
    conn = sqlite3.connect(":memory:")
    for model in MODELS:
        schema = f"tpch_{model}"
        conn.execute(f"ATTACH DATABASE ':memory:' AS `{schema}`")
        ddl = (ROOT/"sql/schema"/f"{model}.sql").read_text()
        for target, body in re.findall(r"CREATE TABLE (`\w+`\.`\w+`) \(\n(.*?)\n\) ENGINE=", ddl, re.S):
            names = re.findall(r"^  (`\w+`) ", body, re.M)
            key = re.search(r"PRIMARY KEY \(([^)]+)\)", body)[1]
            conn.execute(f"CREATE TABLE {target} ({', '.join(names)}, PRIMARY KEY ({key}))")
    source = {
        "REGION":[{"R_REGIONKEY":1},{"R_REGIONKEY":2},{"R_REGIONKEY":3}],
        "NATION":[{"N_NATIONKEY":1,"N_REGIONKEY":1},{"N_NATIONKEY":2,"N_REGIONKEY":2},
                  {"N_NATIONKEY":3,"N_REGIONKEY":3}],
        "PART":[{"P_PARTKEY":1},{"P_PARTKEY":2}],
        "SUPPLIER":[{"S_SUPPKEY":2,"S_NATIONKEY":1},{"S_SUPPKEY":1,"S_NATIONKEY":1},
                    {"S_SUPPKEY":3,"S_NATIONKEY":3}],
        "PARTSUPP":[{"PS_PARTKEY":1,"PS_SUPPKEY":2},{"PS_PARTKEY":1,"PS_SUPPKEY":1}],
        "CUSTOMER":[{"C_CUSTKEY":1,"C_NATIONKEY":1},{"C_CUSTKEY":2,"C_NATIONKEY":2},
                    {"C_CUSTKEY":3,"C_NATIONKEY":3}],
        "ORDERS":[{"O_ORDERKEY":1,"O_CUSTKEY":1},{"O_ORDERKEY":2,"O_CUSTKEY":2}],
        "LINEITEM":[{"L_ORDERKEY":1,"L_LINENUMBER":4,"L_PARTKEY":1,"L_SUPPKEY":2},
                    {"L_ORDERKEY":1,"L_LINENUMBER":2,"L_PARTKEY":1,"L_SUPPKEY":1}],
    }
    for relation,mappings in source.items():
        fields=TYPES[relation]
        for mapping in mappings:
            row=[]
            for field in fields:
                name=field["attribute"]
                typ=field["mysql_type"]
                default=None if field["nullable"]=="yes" else ("1995-01-01" if typ=="DATE" else
                    1 if typ in {"INT","BIGINT"} else "1.00" if typ.startswith("DECIMAL") else "x")
                row.append(mapping.get(name,default))
            conn.execute(f"INSERT INTO tpch_source.`{relation}` VALUES ({', '.join('?' for _ in row)})",row)
    transformed=0
    for statement in statements((ROOT/"sql/schema/forward_mapping.sql").read_text()):
        match=re.search(r"INSERT INTO tpch_(unf|nf1|nf2|nf4)\.`(\w+)`",statement)
        assert match
        sql,_,count=bounded_insert(statement,*match.groups())
        assert sql.count("%s")==2*count
        conn.execute(sql.replace("%s","?"),(0,10000)*count)
        transformed+=1
    assert transformed==31
    for model in MODELS:
        schema=f"tpch_{model}"
        for statement in views(model):
            conn.execute(statement.replace("CREATE VIEW ",f"CREATE VIEW `{schema}`.",1))
    for model in DESIGNS:
        for relation in KEYS:
            expected=Counter(conn.execute(f"SELECT * FROM tpch_source.q_{relation}"))
            actual=Counter(conn.execute(f"SELECT * FROM tpch_{model}.q_{relation}"))
            assert actual==expected,(model,relation)
    assert conn.execute("SELECT L01_L_LINENUMBER,L02_L_LINENUMBER,L03_L_LINENUMBER FROM tpch_unf.ORDER_UNF WHERE O_ORDERKEY=1").fetchone()==(2,4,None)
    assert conn.execute("SELECT COUNT(*) FROM tpch_nf1.ORDERS_RESIDUAL").fetchone()==(1,)
    assert conn.execute("SELECT COUNT(*) FROM tpch_nf1.PART_RESIDUAL").fetchone()==(1,)
    assert conn.execute("SELECT COUNT(*) FROM tpch_nf2.CUSTOMER_RESIDUAL").fetchone()==(1,)
    assert conn.execute("SELECT COUNT(*) FROM tpch_nf2.SUPPLIER_RESIDUAL").fetchone()==(1,)
    conn.close()


def main():
    fixture()
    columns,_=catalog()
    assert sum(map(len,columns.values()))==61
    field=next(f for f in TYPES["LINEITEM"] if f["attribute"]=="L_QUANTITY")
    assert parse_row(b"17|\n",[field])[0]==17
    compare_query(20,[("A","first"),("A","second"),("B","third")],
                  [("A","second"),("A","first"),("B","third")])
    prefix=[(i,200-i,0) for i in range(1,10)]
    tied=(10,20,1)
    alternative=(11,20,1)
    compare_query(3,prefix+[tied],prefix+[alternative],lambda: prefix+[tied,alternative])
    try:
        compare_query(3,prefix+[tied],prefix+[(12,19,1)],lambda: prefix+[tied,alternative])
    except RuntimeError:
        pass
    else:
        raise AssertionError("Wrong Top-N boundary was accepted")
    print("Offline fixture passed: 31 transforms, 32 reconstructions, 61 attributes and Top-N ties.")


if __name__=="__main__":
    main()
