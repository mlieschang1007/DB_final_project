"""Calculate SF0.1 summaries from a completed portable run."""

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import statistics as stats

MODELS = ("unf", "nf1", "nf2", "nf4")
QUERIES = range(1, 23)
SCOPES = ("server", "client")
TOTALS = ("total_occurrences", "redundant_occurrences", "total_bytes", "redundant_bytes")


def csv_rows(path):
    with path.open(newline="") as file:
        return list(csv.DictReader(file))


def put_csv(path, rows):
    with path.open("x", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def summarize(out, accepted, storage, redundancy):
    table_storage = []
    for row in storage:
        if row["read_index"] == "3":
            table_storage.append(dict(row, total_database_bytes=int(row["data_bytes"])+int(row["index_bytes"])))
    overall = []
    for model in MODELS:
        rows = [r for r in table_storage if r["schema"] == model]
        data, index = [sum(int(r[k]) for r in rows) for k in ("data_bytes","index_bytes")]
        red = aggregate_redundancy(r for r in redundancy if r["schema"] == model)
        total = data+index
        baseline = overall[0]["total_database_bytes"] if overall else total
        overall.append(dict(schema=model, tables=len(rows), data_bytes=data, index_bytes=index,
                            total_database_bytes=total, storage_ratio_to_unf=total/baseline,
                            storage_saving_percent=100*(1-total/baseline), **red))
    relations = sorted({row["source_table"] for row in redundancy})
    by_relation = [dict(schema=m, source_relation=rel, **aggregate_redundancy(
        r for r in redundancy if r["schema"] == m and r["source_table"] == rel))
        for m in MODELS for rel in relations]
    attributes = [dict(row,redundant_byte_ratio=int(row["redundant_bytes"])/int(row["total_bytes"])
                       if int(row["total_bytes"]) else None) for row in redundancy]
    latency = []
    workload = []
    comparisons = []
    for scope in SCOPES:
        medians = {}
        for model in MODELS:
            for query in QUERIES:
                values = [accepted[model, query, "measured", rep][f"{scope}_latency_ms"] for rep in (1,2,3)]
                median = medians[model,query] = stats.median(values)
                latency.append(dict(scope=scope, schema=model, query_id=query, n=len(values),
                                    median_ms=median, mean_ms=stats.mean(values), sample_sd_ms=stats.stdev(values),
                                    min_ms=min(values), max_ms=max(values),
                                    speedup_vs_unf=medians["unf",query]/median))
        for query in QUERIES:
            comparisons.append(dict(scope=scope,query_id=query,**{m:medians[m,query] for m in MODELS}))
        baseline = sum(medians["unf", q] for q in QUERIES)
        for model in MODELS:
            subtotal = sum(medians[model,q] for q in QUERIES)
            ratios = [medians["unf",q]/medians[model,q] for q in QUERIES]
            rep_sums = [sum(accepted[model,q,"measured",rep][f"{scope}_latency_ms"] for q in QUERIES)
                        for rep in (1,2,3)]
            workload.append(dict(scope=scope,schema=model,sum_query_medians_ms=subtotal,
                                 speedup_of_sums_vs_unf=baseline/subtotal,
                                 geometric_mean_query_speedup_vs_unf=math.exp(stats.mean(map(math.log,ratios))),
                                 queries_faster_than_unf=sum(x>1 for x in ratios),
                                 rep1_sum_ms=rep_sums[0],rep2_sum_ms=rep_sums[1],rep3_sum_ms=rep_sums[2]))
    for name, rows in (
        ("overall",overall), ("storage_by_table",table_storage), ("redundancy_by_relation",by_relation),
        ("redundancy_by_attribute",attributes), ("latency_summary",latency),
        ("query_medians",comparisons), ("workload_summary",workload)):
        put_csv(out/(name+".csv"),rows)
    return overall, by_relation, latency, workload


def aggregate_redundancy(rows):
    rows = list(rows)
    totals = {key:sum(int(row[key]) for row in rows) for key in TOTALS}
    denominator = totals["total_bytes"]
    return dict(totals, redundant_byte_ratio=totals["redundant_bytes"]/denominator if denominator else None)



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Output directory of a completed experiment")
    args = parser.parse_args()
    run = args.run
    if json.loads((run/"outcome.json").read_text())["status"] != "completed":
        parser.error("This summary requires a complete workload; inspect attempts.jsonl for failures")
    accepted = {}
    for row in csv_rows(run/"latency.csv"):
        if row["status"] != "committed":
            continue
        key = row["schema"], int(row["query_id"]), row["kind"], int(row["repetition"])
        if key in accepted:
            parser.error(f"Duplicate committed execution {key}")
        for scope in SCOPES:
            field = f"{scope}_latency_ms"
            row[field] = float(row[field])
            if not (math.isfinite(row[field]) and row[field] > 0):
                parser.error(f"Invalid latency for {key}")
        accepted[key] = row
    expected = {(m,q,kind,rep) for m in MODELS for q in QUERIES
                for kind,rep in (("warmup",1),("measured",1),("measured",2),("measured",3))}
    if set(accepted) != expected:
        parser.error("Missing or unexpected committed executions")
    storage = csv_rows(run/"storage.csv")
    table_rows = Counter((r["schema"],r["table"]) for r in storage if r["read_index"] == "3")
    if any(n != 1 for n in table_rows.values()) or len(table_rows) != 31:
        parser.error("Missing or unexpected storage rows")
    redundancy = csv_rows(run/"redundancy.csv")
    if Counter(r["schema"] for r in redundancy) != {m:61 for m in MODELS}:
        parser.error("Missing or unexpected redundancy rows")
    output = run/"summary"
    output.mkdir()
    summarize(output, accepted, storage, redundancy)
    print(f"Summary saved in {output}")


if __name__ == "__main__":
    main()
