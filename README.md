# LoopOps

**Reusable Packaging Operations & Decision Engineering Lab**

LoopOps is a reproducible operations testbed for reusable-packaging networks. It is designed to connect benchmarked delivery/backhaul routing with package-level lifecycle simulation and capacity-constrained cleaning and inventory planning.

The software license has not yet been selected; do not describe the repository as open-source until a license is added. The project is an engineering and decision-support prototype. It is not an industrially validated digital twin and does not claim a novel optimization algorithm.

## Current milestone: v0.1 — Benchmark integrity

This bootstrap currently implements only the first data-acquisition and provenance layer:

- acquire the public Dryad dataset through its documented API;
- preserve the original metadata response and archive;
- record retrieval time, archive SHA-256, file-level SHA-256 values, and file sizes;
- safely extract archive members (rejecting absolute paths, parent traversal, and symlinks);
- inspect CSV files without assuming the number of instances in advance.

The routing adapter and solver are deliberately not implemented yet. They depend on an inspection of the downloaded files and a documented decision about distance semantics, vehicle count, capacity, and the backhaul convention.

## Requirements

- Python 3.11 or newer
- Internet access for the one-time public dataset acquisition

Optional development tools:

```bash
python -m pip install -e '.[dev]'
```

Optional routing dependency, to be added when the adapter is ready:

```bash
python -m pip install -e '.[routing]'
```

## Acquire the source dataset

From the repository root:

```bash
python -m pip install -e .
loopops acquire-dryad --output data/raw
```

Equivalent command without installing the console script:

```bash
PYTHONPATH=src python -m loopops acquire-dryad --output data/raw
```

The acquisition command downloads the latest public version associated with DOI `10.5061/dryad.6hdr7srbv`, saves the metadata JSON and ZIP archive, extracts the archive into a separate directory, and writes a manifest. Raw downloaded data is excluded from Git by `.gitignore`.

## Inspect the acquired CSV data

```bash
loopops inspect-csvs --root data/raw/dryad_6hdr7srbv
```

This reports each CSV's relative path, row count, headers, and a small sample. It does not modify source files.

## Run tests and static checks

```bash
python -m pytest
ruff check .
mypy src
```

## Data boundary

The Dryad package contains distinct datasets: classical VRP-with-backhauls instances, EVRPBTW instances, and a separate real-world dispatching case. These must remain distinct benchmark groups. They are freight-routing data, not reusable-packaging transaction or asset-event data. Synthetic lifecycle scenarios will be stored separately and labelled with scenario IDs and seeds.

See [`docs/data-provenance.md`](docs/data-provenance.md) before using or redistributing raw data.
