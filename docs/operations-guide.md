# Operations guide

## Lifecycle simulation

The `simulate-lifecycle` command creates a package population, dispatches available units, samples time in use, and routes returns through inspection, optional repair, and cleaning. Loss and retirement probabilities are explicit configuration values.

The command writes lifecycle events to a SQLite file. Use a unique `--run-id` for each run when reusing a database. If omitted, the simulator generates a UUID run identifier.

## Inventory ledger

Use `InventoryLedger.receive`, `issue`, `adjust`, and `transfer` to record movements. Negative stock is rejected. Supply `source_event_id` when replayable integration or idempotency is required. Transfers write both sides in one database transaction.

The inventory ledger has no mutable balance table. `get_balance` projects the on-hand quantity from events. SQLite triggers reject ordinary UPDATE/DELETE statements, but this is application-level append-only behavior, not WORM or tamper-proof storage: a database owner can modify the schema/triggers or write rows directly. This prioritizes auditability and a simple consistency model over high-volume analytical query performance.

## Lifecycle and inventory reconciliation

After a lifecycle run, pass its package IDs to `reconcile_lifecycle_asset_stock`. Registration creates one available asset, checkout issues one, and completion of cleaning receives one. Retirement directly from AVAILABLE issues one; retirement after checkout does not issue a second time. `inventory_on_hand` reports the full item/location balance, while `scoped_inventory_on_hand` and `matched` refer only to movements tagged with one of the requested package IDs. Any package-level stock movement that should participate in this comparison must include its `package_id` in metadata.

For repair materials, seed the relevant spare-part item/location balance, define a `RepairMaterialRule`, and call `consume_repair_materials`. The method preflights the aggregate requirement and posts all issues atomically. It is a post-run accounting projection, not a simulation constraint.

## Replenishment

`ReplenishmentPolicy` uses a normal approximation: safety stock is the service factor times hourly demand standard deviation times the square root of lead time. The reorder point covers lead-time demand; the order-up-to level covers lead time plus review period. The standard deviation input must represent independent hourly demand increments.

## Scenario experiments

`compare-scenarios` compares a baseline with alternatives that add one server at each processing station. Every replication uses a derived integer seed and a unique run ID. Reports contain aggregate summaries, replication-level rows, and a JSON manifest with the base configuration, scenario overrides, cost rates, route distance, replication seeds, and interval method. Route cost is calculated as the supplied route distance times `routing_cost_per_distance_unit`; the scenario API and CLI expose both inputs. Throughput intervals use a Student-t critical value (with the df=30 value as a conservative bound above 30 degrees of freedom). Matching seed numbers across scenarios do not guarantee common-random-number pairing because event paths can consume random draws differently. Use more replications for decision-making; intervals are descriptive.
