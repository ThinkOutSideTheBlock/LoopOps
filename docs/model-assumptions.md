# Model assumptions and interpretation

## Lifecycle

A package starts `AVAILABLE`. It may be checked out, returned, inspected, sent to repair or cleaning, and returned to availability after cleaning. `LOST` and `RETIRED` are terminal states. The state machine rejects transitions not listed in its transition table.

## Station queues

Inspection, repair, and cleaning are FCFS queues with identical parallel servers. Service times are sampled independently from configured uniform ranges. This is a deliberately transparent baseline model; calibrate distributions and priority rules against operational observations before using results as forecasts.

Queue waits are reported only through the simulation horizon. A job that has not started by the horizon contributes its accrued wait, not future projected waiting time. Busy time is clipped at the same horizon. Utilization is busy server-hours divided by available server-hours over the horizon.

## Loss, repair, and retirement

Loss probability is applied when a package return event is processed. Retirement and repair probabilities are applied after inspection; their sum must not exceed one. The remaining probability routes the package to cleaning.

## Inventory

Lifecycle event metadata and inventory event metadata are recursively frozen after construction. SQLite UPDATE/DELETE triggers provide ordinary application-level append-only protection, not WORM/tamper-proof guarantees against a database owner.


Inventory movement quantities are integer units. Each item/location balance is the sum of its event deltas and cannot become negative. Transfers are a pair of source/destination movements committed atomically. Source-event IDs are unique idempotency keys. Lifecycle event timestamps are required to be non-decreasing within each package; the event sequence remains the authoritative order. SQLite UPDATE/DELETE triggers provide ordinary application-level append-only protection, not WORM/tamper-proof guarantees against a database owner.

## Replenishment

The reorder calculation assumes demand increments with independent variance over time. It uses a normal approximation and a user-supplied service factor; no empirical service-level validation is implied.

## Cost evaluation

Every cost rate is supplied explicitly by the caller. All rates in one evaluation must use the same user-defined currency or cost unit. Scenario experiments persist the unit label in their JSON manifest; the label does not perform currency conversion. The model does not infer a currency, taxes, financing rates, depreciation schedules, or labor burden. Server-hour costs apply to configured capacity over the whole simulation horizon; queue-wait costs apply to accrued waiting time. Routing cost uses a caller-supplied distance and rate. Scenario comparisons default all rates to zero; cost comparisons are not meaningful until the caller supplies them.

Mean cycle time is calculated over cycles completed within the simulation horizon. Packages that remain in use, in a queue, or in service at the horizon are counted in their current states but do not contribute a completed-cycle time.

## Evidence boundaries

A feasible route is independently checked by LoopOps, but heuristic solver output is not proof of optimality. The recorded VRPB benchmark is a routing component benchmark, not an end-to-end reusable-packaging field trial. Synthetic lifecycle results are not forecasts until model inputs are calibrated and validated.

Scenario cost per completed cycle is aggregated as total cost across all replications divided by total completed cycles. It is not the unweighted average of per-replication ratios; replications with zero completed cycles therefore remain represented in total cost and cycle counts. Throughput intervals use Student-t critical values; replication counts above 31 use the df=30 critical value as a conservative bound. Matching seed numbers across scenarios do not guarantee common random numbers because altered event paths may consume draws differently.
