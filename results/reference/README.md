# Original SF0.1 results for all four layouts

These are the observed results from the completed MySQL 8.0.44 run. Every layout used the same DBGEN SF0.1 source data and the same Q1–Q22 parameters. The 4NF row uses the eight original TPC-H tables and is classified under our [declared business-semantic model](../../docs/NORMALIZATION.md#declared-business-model). The portable workflow generates a separate run whose times depend on the reader's environment.

## Comparison of UNF, 1NF, 2NF and 4NF

| Layout | Database size (bytes) | Storage saving vs UNF | Redundant bytes | Redundant byte ratio | Server sum of medians | Client sum of medians | Server speedup vs UNF |
|---|---:|---:|---:|---:|---:|---:|---:|
| UNF | 237,043,712 | 0.00% | 75,039,840 | 43.29% | 102.733 s | 102.784 s | 1.00× |
| 1NF | 552,484,864 | -133.07% | 282,187,129 | 74.16% | 87.832 s | 87.876 s | 1.17× |
| 2NF | 238,616,576 | -0.66% | 49,745,541 | 33.60% | 21.492 s | 21.540 s | 4.78× |
| 4NF (under the declared model) | 191,070,208 | 19.39% | 0 | 0.00% | 5.675 s | 5.721 s | 18.10× |

## Comparison baselines

| Metric | Reference and calculation |
|---|---|
| Storage efficiency | **UNF** is the relative baseline at 237,043,712 bytes. Measure each layout's own InnoDB base-table data and secondary-index bytes, including residual tables. Divide the layout size by UNF for the storage ratio. Saving is `100 × (1 − ratio)` percent. A negative saving means the layout used more bytes than UNF. |
| Data redundancy | **The untransformed eight-table TPC-H-derived source** supplies the baseline of 98,314,494 logical bytes, with one occurrence of every original source fact. Redundant bytes are the measured layout's logical bytes minus that common baseline. Each redundancy ratio uses the **measured layout's total logical payload** as its denominator. The independently materialized 4NF reference matched the source baseline on all 61 attributes. Its zero is source-relative and does not classify dependencies already present in the source. |
| Query performance | **UNF** is the relative latency baseline. The primary timing is the server median of three measured repetitions per query, with warm-ups excluded. Per-query speedup is the UNF median divided by the compared layout's median for the same query. For the summary above, divide the UNF sum of its 22 medians (102.733 s) by the compared layout's sum. Client latency uses a separate baseline of 102.784 s for the UNF sum of client medians. The sum is a descriptive aggregate. |

The source schema also provides the result oracle for checking query equivalence. The source comparisons are outside the measured time.

## Figures from the original run

| Metric | PNG preview | PDF | SVG |
|---|---|---|---|
| Storage efficiency | [PNG](figures/storage.png) | [PDF](figures/storage.pdf) | [SVG](figures/storage.svg) |
| Logical redundancy | [PNG](figures/redundancy.png) | [PDF](figures/redundancy.pdf) | [SVG](figures/redundancy.svg) |
| Server query latency | [PNG](figures/query-server-latency.png) | [PDF](figures/query-server-latency.pdf) | [SVG](figures/query-server-latency.svg) |
| Client query latency | [PNG](figures/query-client-latency.png) | [PDF](figures/query-client-latency.pdf) | [SVG](figures/query-client-latency.svg) |

## Detailed numerical evidence

- [Overall storage and logical redundancy totals](overall.csv)
- [Per-table storage](storage_by_table.csv)
- [Redundancy by relation](redundancy_by_relation.csv) and [by attribute](redundancy_by_attribute.csv)
- [264 successful measured repetitions](measured_success.csv) with original server and client timing values
- [Per-query medians, mean, sample deviation, min/max and speedup](latency_summary.csv)
- [Server and client medians](query_medians.csv) and [workload summaries](workload_summary.csv)
- [SHA-256 of all 22 archived SQL texts](query_sql_hashes.json)

The original run passed 8 source-table checks, 31 target-table checks, 88 query-equivalence checks, 88 warm-ups, and 264 measured executions. It recorded zero failed, timed-out, or invalid query measurements. The raw public timing subset retains all measured timing and result counters and drops local runtime identifiers. Lab runtime logs, data, and database files are outside this package.
