# Publication scope

The public repository is a source-only reproduction package for the completed SF0.1 normalization study.

| Include | Keep out |
|---|---|
| README, experimental methodology, schema design and dependency explanation | Personal SSH, tmux, Codex and shared-server deployment procedures |
| Original project schemas, transformation and publication-side runner, validation and aggregation code | Venv, MySQL installation or data directory, socket, logs, checkpoints and private environment settings |
| The four author-provided `img/*.webp` ER diagrams | Dataset files and SF1 recovery data |
| Reviewed reference CSVs and final metrics | Complete journals, PIDs and machine-specific runtime records |
| A dependency pin and hashes of the generated SQL | Toolkit archive, source, binaries, copied query templates and pregenerated toolkit-derived SQL |

The repository identifies its results as an academic TPC-H-derived comparison. A reader obtains the toolkit from TPC under its terms and generates the SQL locally. Retain the published source schema and result figures with clear TPC-H attribution. The archived experiment can be distinguished from independent reproductions by its reference CSVs.

Before publication, stage only the listed materials in a separate Git worktree and inspect the staged name and content lists. A remote release is a separate step.
