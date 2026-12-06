# Database normalization at TPC-H SF0.1

This academic study compares UNF, 1NF, 2NF, and 4NF in MySQL 8.0.44. The 4NF layout uses the eight original TPC-H tables and satisfies 4NF under our [declared business-semantic model](docs/NORMALIZATION.md#declared-business-model). That model includes the original keys and foreign keys and excludes additional DBGEN-imposed dependencies, such as brand determining manufacturer. Each layout preserves the same source facts and executes the same Q1–Q22 parameters. We report allocated storage, logical redundancy added relative to the source, and sequential query latency. This is a TPC-H-derived study and carries no official TPC-H score.

| Layout | Total database bytes | Source-relative redundant bytes | Sum of 22 median server latencies |
|---|---:|---:|---:|
| UNF | 237,043,712 | 75,039,840 | 102.733 s |
| 1NF | 552,484,864 | 282,187,129 | 87.832 s |
| 2NF | 238,616,576 | 49,745,541 | 21.492 s |
| 4NF (under the declared model) | 191,070,208 | 0 | 5.675 s |

- [Normalization, the conditional 4NF proof and the excluded DBGEN dependencies](docs/NORMALIZATION.md)
- [Experimental method, validation and interpretation](docs/EXPERIMENT_METHODOLOGY.md)
- [Original SF0.1 results for all four layouts, comparison baselines and figures](results/reference/README.md)
- [Repository inclusion and exclusion rules](docs/PUBLICATION_SCOPE.md)

## Physical schema diagrams

| Layout | ER diagram | DDL |
|---|---|---|
| UNF | [img/unf.webp](img/unf.webp) | [unf.sql](sql/schema/unf.sql) |
| 1NF | [img/1nf.webp](img/1nf.webp) | [nf1.sql](sql/schema/nf1.sql) |
| 2NF | [img/2nf.webp](img/2nf.webp) | [nf2.sql](sql/schema/nf2.sql) |
| 4NF (under the declared model) | [img/4nf.webp](img/4nf.webp) | [nf4.sql](sql/schema/nf4.sql) |

The [source DDL](sql/schema/source.sql), [independent transformations](sql/schema/forward_mapping.sql) and [attribute mapping](design/gate02/attribute_mapping.csv) specify what is loaded and how the layouts preserve it. All run-specific directories and socket paths are provided by the reader. The workflow below targets Linux with Python 3.8 or newer, a C compiler, GNU Make, an independently obtained TPC-H V3.0.1 toolkit, and an isolated MySQL Community Server 8.0.44. It does not need a remote database or the original research server.

## 1. Set up Python and check the design

From the checkout root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -BI scripts/experiment.py check
```

The offline fixture needs PyMySQL for imports and no MySQL process. It checks 31 transformations, 32 reconstruction cases, the 61-attribute mapping, and result comparison behavior at Top-N ties. These checks and QGEN hash verification were exercised from a relocated checkout. The original SF0.1 run used the same transformation, validation and timing logic. The new portable launcher has yet to complete a live end-to-end run.

## 2. Build the toolkit and verify the SQL

Obtain the V3.0.1 toolkit from the [TPC downloads page](https://www.tpc.org/tpc_documents_current_versions/current_specifications5.asp), follow its license, and extract it separately. Set `TPCH_DBGEN_DIR` to the extracted `dbgen` directory containing `makefile.suite`, `dists.dss`, and `queries/`. Build in your own clean copy of the source to avoid mixing object files from different dialect builds.

```bash
read -r -p 'Path to your extracted TPC-H dbgen directory: ' TPCH_DBGEN_DIR
make -C "$TPCH_DBGEN_DIR" -f makefile.suite -j1 \
  CC=gcc MACHINE=LINUX WORKLOAD=TPCH DATABASE=DB2 dbgen qgen
.venv/bin/python -BI scripts/experiment.py check --toolkit "$TPCH_DBGEN_DIR"
```

`DATABASE=DB2` selects an upstream QGEN output mode with explicit row-limit comments. The Python adapter translates those comments and interval syntax into MySQL equivalents. The checker requires each resulting statement to match the archived final SQL hash, including the SF0.1 Q11 factor and the three statements of Q15. The actual workload runs on **MySQL**. QGEN templates and data are generated from the reader's toolkit and are absent from this repository.

## 3. Prepare a private MySQL instance

Use a dedicated, user-owned MySQL 8.0.44 Unix-socket server. An existing dedicated instance is acceptable if its socket is inside a user-owned private directory, the data directory is user-owned and private (mode 0700), classic TCP and the X Plugin are disabled, and Performance Schema statement history is enabled. The runner checks these requirements and uses new schema names. A separate database instance keeps the experiment away from production or other users' data.

For a new instance, see the [private MySQL setup](docs/PRIVATE_MYSQL.md). Then set your socket and data directory in the checkout terminal:

```bash
read -r -p 'Private MySQL Unix socket path: ' MYSQL_SOCKET
read -r -p 'Private MySQL data directory path: ' MYSQL_DATADIR
```

## 4. Run and summarize one experiment

Choose a fresh experiment ID and output directory. By default the runner uses the private MySQL `root` account through the Unix socket. Supply `--user ACCOUNT --ask-password` if your dedicated instance uses a password-protected account with the required permissions.

```bash
.venv/bin/python -BI scripts/experiment.py run \
  --toolkit "$TPCH_DBGEN_DIR" --socket "$MYSQL_SOCKET" --datadir "$MYSQL_DATADIR" \
  --id sf01_example --output work/sf01_example
.venv/bin/python -BI scripts/summarize.py work/sf01_example
```

The runner generates and validates a single eight-file dataset, loads it into one canonical source schema, builds the four layouts independently, checks the materialized rows, and measures storage and redundancy. It verifies each layout's 22 query outputs against the source before timing that layout. The schedule is one warm-up and three measured executions per layout/query. Outputs include `journal.json`, `attempts.jsonl`, `outcome.json` and the three raw CSVs. The summary command writes a `summary/` subdirectory. Validation and timing failures stop the run and leave evidence in place. The portable runner does not implement automatic resume. After interruption or failure, preserve its output and use a fresh experiment ID only after reviewing the cause.

Archived reference timings give an example of the observed comparison. New timings depend on the reader's host, cache state and database configuration.
