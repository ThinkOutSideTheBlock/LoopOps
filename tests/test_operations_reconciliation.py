from __future__ import annotations

import pytest

from loopops.inventory import InventoryLedger
from loopops.lifecycle.ledger import LifecycleLedger
from loopops.lifecycle.models import PackageState
from loopops.lifecycle.simulation import LifecycleSimulator, SimulationConfig
from loopops.operations import (
    RepairMaterialRule,
    consume_repair_materials,
    reconcile_lifecycle_asset_stock,
)


def _repair_run(ledger: LifecycleLedger) -> tuple[str, ...]:
    config = SimulationConfig(
        package_count=4,
        horizon_hours=10.0,
        seed=17,
        dispatch_interval_hours=10.0,
        dispatch_batch_size=4,
        use_duration_hours=(1.0, 1.0),
        inspection_service_hours=(0.1, 0.1),
        repair_service_hours=(0.1, 0.1),
        cleaning_service_hours=(0.1, 0.1),
        lost_probability=0.0,
        repair_probability=1.0,
        retirement_probability=0.0,
        run_id="integration-test",
    )
    LifecycleSimulator(config, ledger).run()
    return tuple(f"integration-test-PKG-{index:06d}" for index in range(1, 5))


def test_lifecycle_asset_projection_is_reconciled_and_idempotent() -> None:
    with LifecycleLedger() as lifecycle, InventoryLedger() as inventory:
        package_ids = _repair_run(lifecycle)
        first = reconcile_lifecycle_asset_stock(
            lifecycle,
            inventory,
            package_ids,
            location_id="main-depot",
        )
        second = reconcile_lifecycle_asset_stock(
            lifecycle,
            inventory,
            package_ids,
            location_id="main-depot",
        )

        available = sum(
            lifecycle.get_state(package_id) is PackageState.AVAILABLE
            for package_id in package_ids
        )
        assert first.matched is True
        assert first.projected_available_packages == available
        assert first.inventory_on_hand == available
        assert first.inventory_movements_created > 0
        assert second.inventory_movements_created == 0
        assert second.inventory_on_hand == available


def test_repair_material_consumption_is_atomic_and_idempotent() -> None:
    with LifecycleLedger() as lifecycle, InventoryLedger() as inventory:
        package_ids = _repair_run(lifecycle)
        repairs = sum(
            event.event_type == "sent_to_repair"
            for package_id in package_ids
            for event in lifecycle.list_events(package_id)
        )
        inventory.receive("repair-kit", "repair-shop", repairs * 2, actor="buyer")
        rule = RepairMaterialRule("repair-kit", "repair-shop", 2)
        first = consume_repair_materials(lifecycle, inventory, package_ids, rule)
        second = consume_repair_materials(lifecycle, inventory, package_ids, rule)

        assert first.repair_jobs == repairs
        assert first.movements_created == repairs
        assert first.quantity_consumed == repairs * 2
        assert first.remaining_on_hand == 0
        assert second.movements_created == 0
        assert second.remaining_on_hand == 0


def test_repair_material_shortage_does_not_post_partial_issues() -> None:
    with LifecycleLedger() as lifecycle, InventoryLedger() as inventory:
        package_ids = _repair_run(lifecycle)
        inventory.receive("repair-kit", "repair-shop", 1, actor="buyer")
        before = len(inventory.list_events("repair-kit", "repair-shop"))
        with pytest.raises(RuntimeError, match="repair jobs require"):
            consume_repair_materials(
                lifecycle,
                inventory,
                package_ids,
                RepairMaterialRule("repair-kit", "repair-shop", 2),
            )
        after = len(inventory.list_events("repair-kit", "repair-shop"))
        assert after == before
        assert inventory.get_balance("repair-kit", "repair-shop").on_hand == 1
