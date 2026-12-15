# LoopOps

**Reusable Packaging Operations & Decision Engineering Lab**

LoopOps is a reproducible operations testbed for reusable-packaging networks. It is designed to connect benchmarked delivery/backhaul routing with package-level lifecycle simulation and capacity-constrained cleaning and inventory planning.

The software license has not yet been selected; do not describe the repository as open-source until a license is added. The project is an engineering and decision-support prototype. It is not an industrially validated digital twin and does not claim a novel optimization algorithm.

## Current milestone: v0.2.0 — VRPB benchmark integrity (in progress)

Implemented in the current development tree:

- OAuth-authenticated, per-file acquisition of the Dryad source package;
- a download manifest containing source version information, file sizes, and SHA-256 digests;
- resume behavior that reuses a local file only after matching the source size and SHA-256;
- safe ZIP extraction that rejects path traversal and symbolic-link members;
- extraction only after all three source ZIPs pass verification against the download manifest;
- atomic publication of the extracted directory and a separate extraction manifest;
- a strict parser for the 33 classical Toth–Vigo VRPB CSV instances;
- an independent route validator for customer coverage, delivery/backhaul precedence, capacity, and the source objective convention;
- a BKS workbook reader and an audit script that reconciles 33 instances and validates 32 parseable published route sets.

The BKS workbook's `eil22_50` `BEST_Results` cell is malformed in the source workbook. LoopOps preserves that source limitation and its numeric BKS/Best fields; it does not invent or repair the route.

The PyVRP adapter and solver benchmark are not yet part of the completed milestone. A solver result will not be treated as independently feasible without the LoopOps validator.

## Requirements and installation

- Python 3.11 or newer
- Internet access for source data acquisition

Install development and data-audit dependencies:

```bash
python -m pip install -e ".[dev,data]"
```

Install the optional routing solver when the PyVRP adapter is ready:

```bash
python -m pip install -e ".[routing]"
```

## Reproducible data workflow

Run commands from the repository root.

### 1. Acquire the source files

```bash
python -m loopops acquire-dryad --output data/raw/dryad_6hdr7srbv_individual
```

The command authenticates with Dryad using `DRYAD_CLIENT_ID` and `DRYAD_CLIENT_SECRET` environment variables or interactive prompts. The secret is requested without echo. Credentials and access tokens are not written to disk.

The command downloads the latest submitted dataset version one file at a time. Existing files are reused only when their size and SHA-256 match the current Dryad file record. Raw data and acquisition manifests are excluded from Git.

### 2. Verify and extract the three ZIP archives

```bash
python -m loopops extract-dryad \
  --input data/raw/dryad_6hdr7srbv_individual \
  --output data/processed/dryad_6hdr7srbv
```

Extraction is a separate operation. It verifies all three ZIPs against `download_manifest.json`, extracts them into distinct `vrpb`, `evrpbtw`, and `real_case` directories, and writes `extraction_manifest.json`. The destination must not already exist; the command never overwrites an existing processed-data directory. Choose a new output path for a fresh extraction.

### 3. Audit the VRPB benchmark and BKS reference routes

```bash
python scripts/audit_vrpb_bks.py
```

The default audit root is `data/processed/dryad_6hdr7srbv/vrpb`. The audit checks source CSV/BKS reconciliation, the parseable BKS routes, the VRPB constraints implemented by the independent validator, and objective agreement with the workbook's `Best` column.

### 4. Inspect CSV files when needed

```bash
python -m loopops inspect-csvs --root data/processed/dryad_6hdr7srbv
```

This reports CSV paths, headers, row counts, and samples without modifying source files.

## Source VRPB contract

The classical source CSV encodes `type = -1` for the depot, `type = 0` for linehaul deliveries, and `type = 1` for backhaul pickups. The depot row carries `Q`, `k`, `L`, and `B`; these fields are blank on customer rows. Source CSV node IDs are preserved by the parser.

The workbook uses zero for its depot and zero-based customer IDs. The BKS adapter maps workbook IDs to source CSV IDs without modifying the source dataset.

The audited objective convention is Euclidean distance rounded half-up on each individual arc, then summed across all routes. Do not round only the total route length.

## Benchmark boundaries

- The classical Toth–Vigo instances validate a freight VRP-with-backhauls routing component; they are not reusable-packaging transaction data.
- The 60 EVRPBTW instances are a separate problem family with time windows and charging infrastructure. They must not be silently pooled with the classical instances.
- The real dispatch case is a separate case study. Its distance and travel-time matrices must be used as supplied and not conflated with coordinate-derived distances.
- No industrial performance or research-novelty claim is made from the current benchmark audit.
- Synthetic reusable-asset lifecycle scenarios belong in a separate directory and must record scenario ID, seed, parameter source, and generation rule.

See [`docs/data-provenance.md`](docs/data-provenance.md) before using or redistributing raw data. Raw third-party data is not included in repository releases.

## Run tests and static checks

```bash
python -m pytest -q
ruff check src tests scripts
mypy src
python scripts/audit_vrpb_bks.py
```

## VRPB solver adapter and benchmark

LoopOps includes a PyVRP 0.14 adapter for the 33-instance
short-haul vehicle routing problem with backhauls (VRPB) dataset.

The adapter maps linehaul demand to vehicle deliveries and backhaul
demand to pickups. It penalises invalid linehaul/backhaul transitions
and independently validates every returned solution using the
LoopOps VRPB validator.

Run the benchmark with:

```bash
python scripts/benchmark_pyvrp_vrpb.py --runtime 2 --seed 7
```

The benchmark report is written to:

`reports/benchmarks/pyvrp-vrpb-seed7-2s.csv`

Reference run: PyVRP 0.14.1, 2 seconds per instance, seed 7.
All 33 instances produced independently validated feasible solutions.
21 solutions matched the numeric BKS value; none were below BKS.
This is a time-limited heuristic benchmark, not a proof of optimality.

The `eil22_50` BKS route cell in the source workbook is malformed;
its numeric BKS value remains available for objective comparison.

## Benchmark repeatability and interpretation

The committed benchmark CSVs are two observed runs using PyVRP 0.14.1,
seed 7, and a 2-second wall-clock stopping limit per instance. Both runs
produced independently validated feasible solutions for all 33 instances
and matched the numeric BKS on 21 instances. Neither run produced a value
below the numeric BKS.

Because the solver stops on elapsed wall-clock time, a fixed seed does not
guarantee bit-for-bit identical results across runs or machines. Three
instances produced different incumbent distances between these runs.
Treat the CSV files as recorded experimental observations, not as a
claim of deterministic solver output or proof of optimality.
