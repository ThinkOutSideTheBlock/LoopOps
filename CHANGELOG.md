# Changelog

## 1.0.1

- Fixed available-stock reconciliation for direct retirement and made cohort-level matching explicit.
- Enforced non-decreasing lifecycle event timestamps and recursively immutable JSON metadata.
- Validated repair-material idempotency conflicts instead of silently skipping them.
- Passed explicit route distance into scenario costing and corrected small-sample throughput intervals.
- Hardened ZIP extraction against symlink destinations, duplicate/path-collision entries, special files, and decompression limits.
- Fixed benchmark error rows retaining a stale FEASIBLE status and corrected the benchmark/documentation scope.
- Clarified that SQLite append-only triggers are not tamper-proof/WORM storage and documented the random-stream comparison limitation.

## 1.0.0

- Added a seeded package lifecycle simulation with station queues, parallel servers, horizon-aware queue metrics, and utilization reporting.
- Added a transactional append-only inventory ledger with atomic batch posting and transfers, idempotent source-event handling, schema versioning, and non-negative stock enforcement.
- Added reorder-point and order-up-to calculations with explicit lead-time and demand-variability assumptions.
- Added lifecycle-to-stock reconciliation and repair-material consumption posting.
- Added lifecycle operating-cost breakdowns and multi-replication station-capacity experiments with configurable cost rates, a persisted cost-unit label, replication-level reports, and a configuration manifest.
- Added `simulate-lifecycle` and `compare-scenarios` CLI commands.
- Added Python 3.11–3.13 CI, architecture/model documentation, and package citation metadata.

## 0.2.0

- Added verified Dryad acquisition and safe extraction.
- Added VRPB parsing, independent feasibility validation, BKS reconciliation, and a PyVRP adapter.
- Added recorded 33-instance benchmark observations.
