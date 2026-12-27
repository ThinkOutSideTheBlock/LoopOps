"""Project lifecycle events into warehouse stock and refurbishment consumption."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from loopops.inventory.ledger import InsufficientStockError, InventoryLedger
from loopops.inventory.models import InventoryMovement, MovementType
from loopops.lifecycle.ledger import LifecycleLedger
from loopops.lifecycle.models import LifecycleEvent, PackageState


@dataclass(frozen=True, slots=True)
class AssetStockReconciliation:
    package_count: int
    lifecycle_event_count: int
    inventory_movements_created: int
    projected_available_packages: int
    inventory_on_hand: int
    matched: bool
    scoped_inventory_on_hand: int = 0


@dataclass(frozen=True, slots=True)
class RepairMaterialRule:
    item_id: str
    location_id: str
    quantity_per_repair: int
    actor: str = "lifecycle_inventory_bridge"

    def __post_init__(self) -> None:
        for name, value in (
            ("item_id", self.item_id),
            ("location_id", self.location_id),
            ("actor", self.actor),
        ):
            if (
                not isinstance(value, str)
                or not value.strip()
                or value != value.strip()
            ):
                raise ValueError(f"{name} must be a non-empty trimmed string")
        if (
            isinstance(self.quantity_per_repair, bool)
            or not isinstance(self.quantity_per_repair, int)
            or self.quantity_per_repair < 1
        ):
            raise ValueError("quantity_per_repair must be a positive integer")


@dataclass(frozen=True, slots=True)
class RepairMaterialConsumption:
    repair_jobs: int
    movements_created: int
    quantity_consumed: int
    item_id: str
    location_id: str
    remaining_on_hand: int


def _events_for_packages(
    lifecycle_ledger: LifecycleLedger,
    package_ids: Sequence[str],
) -> tuple[LifecycleEvent, ...]:
    if not package_ids:
        raise ValueError("package_ids must not be empty")
    if len(set(package_ids)) != len(package_ids):
        raise ValueError("package_ids must not contain duplicates")
    events: list[LifecycleEvent] = []
    for package_id in package_ids:
        events.extend(lifecycle_ledger.list_events(package_id))
    return tuple(
        sorted(
            events,
            key=lambda event: (event.occurred_at, event.sequence, event.package_id),
        )
    )


def reconcile_lifecycle_asset_stock(
    lifecycle_ledger: LifecycleLedger,
    inventory_ledger: InventoryLedger,
    package_ids: Sequence[str],
    *,
    location_id: str,
    item_id: str = "reusable_package",
    actor: str = "lifecycle_inventory_bridge",
) -> AssetStockReconciliation:
    """Rebuild available package stock from package lifecycle history.

    Registration adds one unit, checkout removes one, and completion of
    cleaning returns one. Retirement directly from AVAILABLE removes one unit;
    retirement from any later state adds no second issue because checkout already
    removed the asset. Source event IDs make replay idempotent.
    ``inventory_on_hand`` is the full item/location balance; the comparison uses
    ``scoped_inventory_on_hand`` for the requested package cohort. Package-level
    movements must carry their ``package_id`` in metadata to belong to that cohort.
    """
    if not package_ids:
        raise ValueError("package_ids must not be empty")
    events = _events_for_packages(lifecycle_ledger, package_ids)
    movements: list[InventoryMovement] = []
    for event in events:
        if event.event_type == "package_registered":
            movement_type = MovementType.RECEIPT
            quantity_delta = 1
        elif event.event_type == "checked_out":
            movement_type = MovementType.ISSUE
            quantity_delta = -1
        elif event.event_type == "cleaning_completed":
            movement_type = MovementType.RECEIPT
            quantity_delta = 1
        elif (
            event.event_type == "retired"
            and event.from_state is PackageState.AVAILABLE
        ):
            movement_type = MovementType.ISSUE
            quantity_delta = -1
        else:
            continue
        movements.append(
            InventoryMovement(
                item_id=item_id,
                location_id=location_id,
                quantity_delta=quantity_delta,
                movement_type=movement_type,
                actor=actor,
                occurred_at=event.occurred_at,
                reference_id=event.event_id,
                source_event_id=event.event_id,
                metadata={
                    "package_id": event.package_id,
                    "lifecycle_event_type": event.event_type,
                    "lifecycle_sequence": event.sequence,
                },
            )
        )

    created = sum(
        inventory_ledger.get_event_by_source_id(movement.source_event_id) is None
        for movement in movements
        if movement.source_event_id is not None
    )
    inventory_ledger.post_movements(movements)
    projected_available = sum(
        lifecycle_ledger.get_snapshot(package_id).state is PackageState.AVAILABLE
        for package_id in package_ids
    )
    balance = inventory_ledger.get_balance(item_id, location_id)
    package_scope = set(package_ids)
    scoped_balance = sum(
        event.quantity_delta
        for event in inventory_ledger.list_events(item_id, location_id)
        if event.metadata.get("package_id") in package_scope
    )
    return AssetStockReconciliation(
        package_count=len(package_ids),
        lifecycle_event_count=len(events),
        inventory_movements_created=created,
        projected_available_packages=projected_available,
        inventory_on_hand=balance.on_hand,
        scoped_inventory_on_hand=scoped_balance,
        matched=projected_available == scoped_balance,
    )


def consume_repair_materials(
    lifecycle_ledger: LifecycleLedger,
    inventory_ledger: InventoryLedger,
    package_ids: Sequence[str],
    rule: RepairMaterialRule,
) -> RepairMaterialConsumption:
    """Post spare-part issues for repair events, idempotently and with preflight.

    The inventory check occurs before any new issue is posted. This function
    records material consumption after a lifecycle run; it does not constrain
    the repair scheduler during that run.
    """
    events = _events_for_packages(lifecycle_ledger, package_ids)
    repair_events = [event for event in events if event.event_type == "sent_to_repair"]
    pending: list[LifecycleEvent] = []
    movements: list[InventoryMovement] = []
    for event in repair_events:
        source_id = f"{event.event_id}:repair:{rule.item_id}"
        if inventory_ledger.get_event_by_source_id(source_id) is None:
            pending.append(event)
        movements.append(
            InventoryMovement(
                item_id=rule.item_id,
                location_id=rule.location_id,
                quantity_delta=-rule.quantity_per_repair,
                movement_type=MovementType.ISSUE,
                actor=rule.actor,
                occurred_at=event.occurred_at,
                reference_id=event.event_id,
                source_event_id=source_id,
                metadata={
                    "package_id": event.package_id,
                    "lifecycle_event_id": event.event_id,
                    "lifecycle_event_type": event.event_type,
                },
            )
        )

    required = len(pending) * rule.quantity_per_repair
    current = inventory_ledger.get_balance(rule.item_id, rule.location_id).on_hand
    if current < required:
        raise InsufficientStockError(
            f"repair jobs require {required} units of {rule.item_id!r}; "
            f"on hand is {current}"
        )

    inventory_ledger.post_movements(movements)

    remaining = inventory_ledger.get_balance(rule.item_id, rule.location_id).on_hand
    return RepairMaterialConsumption(
        repair_jobs=len(repair_events),
        movements_created=len(pending),
        quantity_consumed=required,
        item_id=rule.item_id,
        location_id=rule.location_id,
        remaining_on_hand=remaining,
    )
