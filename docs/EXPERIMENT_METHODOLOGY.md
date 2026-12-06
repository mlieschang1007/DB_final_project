# SF0.1 experimental methodology

## Study and workflow

Compare the same SF0.1 source data under four layouts. The layout, including its keys, supporting indexes and reconstruction views, is the experimental treatment. The run uses MySQL 8.0.44 InnoDB, one DBGEN dataset, the same default QGEN parameters for all layouts and a fixed serial schedule. Data allocation, logical redundancies and query timings are separate measurements. This work is an academic TPC-H-derived study.

```mermaid
flowchart LR
  A["DBGEN + sha256"] --> B["Load and verify source tables"]
  B --> C["Build four layouts from source"]
  C --> D["Exact projection checks and payload totals"]
  D --> E["InnoDB storage snapshots"]
  E --> F["Compare Q1–Q22 with source"]
  F --> G["Warm up, measure three times, export"]
```

The measured dataset had 866,602 rows across REGION (5), NATION (25), PART (20,000), SUPPLIER (1,000), PARTSUPP (80,000), CUSTOMER (15,000), ORDERS (150,000) and LINEITEM (600,572). The dataset manifest records bytes, hashes, row counts and generator provenance. The source loader reads typed pipe-delimited rows and commits the position and row count with each batch. The source-only ledger is operational metadata.

## Validation

1. Check all eight source files for the expected counts, hashes and repeating group capacity. Compare loaded typed rows against the files in canonical primary-key order using bounded database ranges.
2. Materialize each layout with the same source and bounded native SQL. Compare all 31 physical tables tuple by tuple with the mapped forward projection. Check for extra keys and reconcile counts with the build ledger. The offline fixture independently exercises 32 small view reconstruction cases, including residual rows and short slot groups.
3. Compare Q1–Q22 to the corresponding query on the canonical source schema for each of four layouts. Compare typed result multisets and ordering-key groups. At a top-N boundary, the comparator can check legal tie selections against an unrestricted source result. The test yields 88 equivalence decisions. Every timed result is compared again before its attempt is marked committed.
4. Require unique, positive Performance Schema statement timing from each tagged event, plus positive measured client time. Retain failure status, its code and evidence where it occurs. The archived run yielded 88 warm-ups and 264 measurements, with zero timeouts, failed or invalid timings.

The [loader](../scripts/tpch_data.py), [exact comparison and metrics](../scripts/tpch_metrics.py) and [query schedule](../scripts/workload.py) implement these steps.

## Storage efficiency

For measured layout S, total size is the sum of InnoDB DATA_LENGTH plus INDEX_LENGTH over its base tables. DATA_LENGTH reports clustered data allocation, including the primary key. INDEX_LENGTH reports secondary index allocation. Use the third of three observations in the exported summary, and retain all readings. Per-table tablespace allocation and apparent file size are recorded separately. Residual tables count. Staging, the source ledger, views, logs, and internal or temporary files do not.

```text
Storage ratio(S) = Total size(S) / Total size(UNF)
Storage saving(S) = 100 × (1 − Storage ratio(S))
```

For example, the reference layout used 191,070,208 bytes versus UNF's 237,043,712 bytes, for 19.39% saving.

## Logical data redundancy

The reference population contains one logical occurrence per source fact, where a fact is identified by the source relation, original primary key and attribute. A different order's reference to the same customer is a separate source fact. Copies of that customer's name in several order rows are surplus for the same original fact.

The metric uses the [declared business keys](NORMALIZATION.md#declared-business-model) to identify source facts. It does not run an FD or MVD inference algorithm or subtract every value that can be derived from DBGEN rules. In particular, if two source parts share a manufacturer, both `PART.P_MFGR` values belong to their respective source part rows. Each occurrence is included once in the source baseline. If a layout stores the manufacturer of one part once for each of its suppliers, the additional copies of that part's manufacturer count as surplus. This compares all four layouts against the same population of facts and avoids charging a layout for repetition already present in the common input. It deliberately leaves generator-induced redundancy across distinct source facts outside the numerator.

The code accumulates count and byte totals by mapped source relation/attribute during exact physical validation. It subtracts the corresponding baseline counted from the authenticated source files. All four layouts use the same rule. Count each original PK or FK fact once, with additional copies eligible for redundancy. Target NULLs contribute zero bytes and zero occurrences. The byte model uses BIGINT 8, INT 4, DATE 3, DECIMAL(15,2) 7, and UTF-8 length for text. Source CHAR padding is right-trimmed and VARCHAR whitespace is retained. The denominator is all counted non-NULL logical payload in the measured layout.

```text
Redundant bytes(S) = sum over source attributes of (layout bytes − source bytes)
Redundant occurrences(S) = sum over source attributes of (layout count − source count)
Redundant byte ratio(S) = Redundant bytes(S) / Total logical payload bytes(S)
```

The measured SF0.1 source contains 20,000 PART manufacturer occurrences totaling 280,000 logical bytes. 1NF stores 80,000 mapped occurrences totaling 1,120,000 bytes. The metric records the surplus of 60,000 occurrences and 840,000 bytes for that attribute. The original eight-table layout stores the same 20,000 manufacturer occurrences once each and records zero surplus for the attribute. Across all 61 attributes it measured 98,314,494 logical bytes and zero surplus, while retaining DBGEN's original manufacturer and brand values. [Saved attribute breakdown](../results/reference/redundancy_by_attribute.csv)

## Query latency

The workload runs all 22 default query bindings against each layout with one warm-up and three measured repetitions. Of 352 performance executions, 264 enter the timing statistics. The observer matches each statement event by worker thread and unique SQL comment. Server milliseconds equal the sum of statement picoseconds divided by 1,000,000,000. Client milliseconds equal elapsed monotonic nanoseconds during execution and row consumption divided by 1,000,000. Q15 includes its create-view, SELECT and drop-view statements. Validation, plan capture and attempt-evidence writing occur outside the timers. Validation SELECTs have a 180-second statement setting and measured SELECTs use 120 seconds.

Summaries report median, mean, sample standard deviation, minimum and maximum for each query and layout. The per-query speedup divides the UNF median by the layout median. The workload speedup divides the two sums of Q1–Q22 medians. The sums are descriptive aggregates and are distinct from end-to-end wall time and concurrent throughput.

## Interpretation

The eight-table reference had the smallest allocation and the fastest median on 18 of 22 queries. It reduced the sum of server medians from 102.733 seconds to 5.675 seconds. The variation of small differences and tail latency are weakly characterized by three measurements. Physical index choices, reconstruction work, fixed order, host conditions, cache state and one fractional scale limit generalization. The conditional 4NF proof and the measurement results address different questions.

Read the [archived reference CSVs](../results/reference/README.md) and use the [portable execution guide](../README.md) to run the same comparison on another instance. Reproduction should preserve the dataset and query semantics. Absolute timings naturally depend on the new host.
