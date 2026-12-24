# Architecture

## Package boundaries

- `loopops.data`: source acquisition, extraction, provenance, and CSV inspection.
- `loopops.routing`: VRPB source parsing, feasibility validation, BKS mapping, and optional PyVRP integration.
- `loopops.lifecycle`: immutable package/event models, legal state transitions, SQLite event ledger, and discrete-event simulation.
- `loopops.inventory`: append-only quantity movements, projected balances, atomic transfers, and replenishment calculations.
- `loopops.operations`: projections between lifecycle events and inventory movements.
- `loopops.decision`: cost evaluation and replicated scenario comparison.

## State ownership

Lifecycle state is not stored as a mutable package row. The current state is reconstructed from the latest event for that package. Inventory on-hand is the sum of immutable quantity deltas for an item/location pair. These projections remain independently auditable.

## Persistence

Lifecycle and inventory ledgers use SQLite. File-backed databases use WAL mode and a busy timeout. Writes use `BEGIN IMMEDIATE`; the write and stock-balance check are in the same transaction. SQLite triggers reject event UPDATE and DELETE statements. Applications should back up database files using SQLite's backup API or a consistent filesystem snapshot, not by copying a live database without its WAL state.

## Simulation

The lifecycle engine is a discrete-event simulator. Events are ordered by simulated hour and insertion order. Each station uses an FCFS reservation scheduler with identical parallel servers. Simulation time is separate from wall-clock time; a fixed seed and fixed configuration produce the same lifecycle metrics within the same supported runtime semantics.

## Integration boundary

`reconcile_lifecycle_asset_stock` projects registration, checkout, and cleaning-completion events into warehouse stock movements. `consume_repair_materials` posts configured parts consumption after the simulation, with stock preflight and atomic batch posting. This accounting bridge does not feed spare-part shortages back into the repair scheduler. A future constrained-integrated simulator would need to make material availability an event-level precondition.
