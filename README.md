# LoopOps

**Reusable Packaging Operations & Decision Engineering Lab**

LoopOps is a Python package and command-line toolkit for modelling reusable-packaging operations. It combines benchmarked vehicle routing, package lifecycle event tracking, discrete-event simulation, append-only inventory accounting, and multi-replication operating-policy experiments.

The project is intended for reproducible engineering analysis and decision support. It is not a hosted service, an industrially validated digital twin, or a claim of a novel optimization algorithm.

## Capabilities

- **Data provenance:** verified per-file Dryad acquisition, SHA-256 manifests, guarded ZIP extraction, and reproducible source-data audits.
- **Routing:** strict parser and independent VRPB feasibility validator, BKS workbook reader, and an optional PyVRP 0.14 adapter.
- **Lifecycle:** explicit package state machine, append-only SQLite event ledger, and seeded discrete-event simulation of use, return, inspection, repair, cleaning, loss, and retirement.
- **Inventory:** transactional append-only stock ledger, atomic transfers, non-negative stock enforcement, idempotent source-event posting, and reorder-point recommendations.
- **Operations integration:** reconciliation of lifecycle package histories into available-asset stock and repair-material consumption.
- **Decision support:** transparent lifecycle cost breakdowns and multi-seed comparisons of station-capacity policies.

## Installation

Python 3.11 or newer is required. From the repository root:

```bash
python -m pip install -e ".[dev,data,routing]"
```

The `routing` extra installs PyVRP. The `data` extra installs workbook/CSV analysis dependencies. The core lifecycle, inventory, operations, and decision modules use the Python standard library.

## Command-line workflows

### Acquire, extract, and audit the reference data

```bash
python -m loopops acquire-dryad --output data/raw/dryad_6hdr7srbv_individual
python -m loopops extract-dryad \
  --input data/raw/dryad_6hdr7srbv_individual \
  --output data/processed/dryad_6hdr7srbv
python scripts/audit_vrpb_bks.py
```

Dryad credentials are read from `DRYAD_CLIENT_ID` and `DRYAD_CLIENT_SECRET` or prompted interactively. Credentials and access tokens are not persisted. Raw source files and processed extracts are excluded from Git.

### Run the VRPB solver benchmark

```bash
python scripts/benchmark_pyvrp_vrpb.py --runtime 2 --seed 7
```

The benchmark checks every PyVRP solution with the independent LoopOps validator. The committed CSVs are observed runs, not proof of optimality. A wall-clock stopping limit and fixed seed do not guarantee identical incumbents across machines or runs.

### Simulate package lifecycle

```bash
python -m loopops simulate-lifecycle \
  --packages 100 \
  --horizon-hours 720 \
  --seed 7 \
  --ledger data/runtime/lifecycle.sqlite3 \
  --output reports/generated/lifecycle-run.json
```

Package events are append-only during normal application operation: SQLite triggers reject ordinary UPDATE/DELETE statements. This is not WORM storage or tamper-proof evidence; a database owner can alter the schema/triggers or insert rows directly. Current package states are reconstructed from recorded events, and event timestamps cannot move backwards within one package history.

### Compare capacity scenarios

```bash
python -m loopops compare-scenarios \
  --packages 100 \
  --horizon-hours 720 \
  --replications 20 \
  --seed 7 \
  --cost-unit EUR \
  --inspection-cost 1.0 \
  --repair-cost 4.0 \
  --cleaning-cost 2.0 \
  --queue-wait-cost-per-hour 0.25 \
  --routing-cost-per-distance-unit 0.25 \
  --route-distance 40 \
  --output-prefix reports/generated/capacity-study
```

This produces an aggregate summary CSV, a replication-level CSV, and a JSON manifest containing the base configuration, scenario overrides, cost rates, seed schedule, and interval method. The default experiment compares the baseline against one additional server at inspection, repair, cleaning, and all stations. Cost rates default to zero. Supply `--cost-unit` and rate values in one common unit before interpreting cost results; the chosen unit is stored in the experiment manifest. The reported throughput interval uses a two-sided Student-t critical value and the sample standard deviation; for more than 30 degrees of freedom, the df=30 critical value is used as a conservative bound. At least two replications are required. The same seed is assigned to matching replication numbers across scenarios, but changed event paths may consume random draws differently, so this is not guaranteed common-random-number pairing. The interval remains descriptive and does not replace a power or model-adequacy analysis.

## Python API

```python
from loopops.lifecycle import LifecycleLedger, LifecycleSimulator, SimulationConfig
from loopops.inventory import InventoryLedger
from loopops.operations import reconcile_lifecycle_asset_stock
from loopops.decision import LifecycleCostRates, evaluate_lifecycle_cost

config = SimulationConfig(package_count=40, horizon_hours=168, seed=7, run_id="study-001")
with LifecycleLedger("data/runtime/lifecycle.sqlite3") as lifecycle:
    result = LifecycleSimulator(config, lifecycle).run()
    package_ids = [f"study-001-PKG-{index:06d}" for index in range(1, 41)]
    with InventoryLedger("data/runtime/inventory.sqlite3") as inventory:
        projection = reconcile_lifecycle_asset_stock(
            lifecycle, inventory, package_ids, location_id="main-depot"
        )

cost = evaluate_lifecycle_cost(result, LifecycleCostRates())
print(projection.matched, cost.total)
```

Repair-material reconciliation is explicit and requires a configured item balance and `RepairMaterialRule`; it records consumption after a lifecycle run and does not constrain the repair scheduler during that run. Replaying a rule with the same source event IDs but changed quantities or metadata is rejected rather than silently skipped.

## Architecture

```text
Data acquisition and provenance
              |
      Routing and VRPB audit
              |
     Lifecycle state machine
              |
    Discrete-event simulation
              |
      Inventory event ledger
              |
   Operations reconciliation
              |
   Cost and scenario analysis
```

See:

- [`docs/architecture.md`](docs/architecture.md)
- [`docs/operations-guide.md`](docs/operations-guide.md)
- [`docs/model-assumptions.md`](docs/model-assumptions.md)
- [`docs/release-checklist.md`](docs/release-checklist.md)
- [`docs/data-provenance.md`](docs/data-provenance.md)

## Quality checks

```bash
ruff check src tests scripts
mypy src/loopops
pytest -q
python scripts/audit_vrpb_bks.py
```

Continuous integration runs the static checks and test suite on Python 3.11, 3.12, 3.13, 3.14, and 3.15, then builds a wheel.

## Benchmark and model boundaries

The 33 classical Toth–Vigo instances evaluate a vehicle-routing-with-backhauls component. They are not reusable-packaging transaction data. The EVRPBTW benchmark and real dispatch case are separate datasets and are not pooled with the classical VRPB instances.

The `eil22_50` BKS route cell is malformed in the source workbook. Its numeric BKS and Best values are retained for objective comparison; LoopOps does not fabricate a route. The documented objective convention rounds Euclidean distance half-up per arc before summing.

Lifecycle and replenishment simulations rely on explicit synthetic assumptions. Their outputs are scenario evidence, not calibrated forecasts until operational data, service distributions, costs, and asset policies are validated against a real deployment.

## Licensing and third-party data

No software license has been selected for this repository. Public visibility does not itself grant permission to reuse or redistribute the code. Do not describe this repository as open source until an appropriate license is selected and added.

Raw Dryad files are not included. The source-data reuse terms have a documented discrepancy; consult `docs/data-provenance.md` and resolve item-level rights before redistributing source data or derived materials subject to those terms.
