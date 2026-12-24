# Operations guide

## Lifecycle simulation

The `simulate-lifecycle` command creates a package population, dispatches available units, samples time in use, and routes returns through inspection, optional repair, and cleaning. Loss and retirement probabilities are explicit configuration values.

The command writes lifecycle events to a SQLite file. Use a unique `--run-id` for each run when reusing a database. If omitted, the simulator generates a UUID run identifier.

## Inventory ledger

Use `InventoryLedger.receive`, `issue`, `adjust`, and `transfer` to record movements. Negative stock is rejected. Supply `source_event_id` when replayable integration or idempotency is required. Transfers write both sides in one database transaction.

The inventory ledger has no mutable balance table. `get_balance` projects the on-hand quantity from events. This prioritizes auditability and a simple consistency model over high-volume analytical query performance.

## Lifecycle and inventory reconciliation

After a lifecycle run, pass its package IDs to `reconcile_lifecycle_asset_stock`. Registration creates one available asset, checkout issues one, and completion of cleaning receives one. Lost and retired units are already outside the available-asset balance and do not create an additional movement.

For repair materials, seed the relevant spare-part item/location balance, define a `RepairMaterialRule`, and call `consume_repair_materials`. The method preflights the aggregate requirement and posts all issues atomically. It is a post-run accounting projection, not a simulation constraint.

## Replenishment

`ReplenishmentPolicy` uses a normal approximation: safety stock is the service factor times hourly demand standard deviation times the square root of lead time. The reorder point covers lead-time demand; the order-up-to level covers lead time plus review period. The standard deviation input must represent independent hourly demand increments.

## Scenario experiments

`compare-scenarios` compares a baseline with alternatives that add one server at each processing station. Every replication uses a derived integer seed and a unique run ID. Reports contain aggregate summaries, replication-level rows, and a JSON manifest with the base configuration, scenario overrides, cost rates, replication seeds, and interval method. Use more replications for decision-making; the included normal-approximation interval is descriptive.
