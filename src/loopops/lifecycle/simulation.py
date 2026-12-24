"""Seeded discrete-event simulation for reusable-package lifecycle operations."""

from __future__ import annotations

import heapq
import math
import random
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from statistics import fmean
from types import MappingProxyType
from uuid import uuid4

from loopops.lifecycle.ledger import LifecycleLedger
from loopops.lifecycle.models import PackageState
from loopops.lifecycle.state_machine import LifecycleAction


class LifecycleSimulationError(RuntimeError):
    """Raised when a lifecycle simulation cannot be completed safely."""


class StationName(StrEnum):
    """Processing stations used by the reverse-logistics simulation."""

    INSPECTION = "inspection"
    REPAIR = "repair"
    CLEANING = "cleaning"


@dataclass(frozen=True, slots=True)
class SimulationConfig:
    """Inputs for one deterministic-seed lifecycle simulation run.

    Durations and the horizon are expressed in simulated hours. The simulation
    uses a fixed UTC epoch by default so event timestamps are reproducible too.
    A caller may set ``run_id`` when it needs a stable identifier; otherwise a
    unique identifier is generated for ledger package IDs.
    """

    package_count: int = 40
    horizon_hours: float = 168.0
    seed: int = 7
    dispatch_interval_hours: float = 1.0
    dispatch_batch_size: int = 4
    use_duration_hours: tuple[float, float] = (12.0, 36.0)
    inspection_service_hours: tuple[float, float] = (0.25, 0.75)
    repair_service_hours: tuple[float, float] = (2.0, 6.0)
    cleaning_service_hours: tuple[float, float] = (0.5, 1.5)
    inspection_servers: int = 2
    repair_servers: int = 1
    cleaning_servers: int = 3
    lost_probability: float = 0.01
    repair_probability: float = 0.12
    retirement_probability: float = 0.02
    start_at: datetime = field(default_factory=lambda: datetime(2026, 1, 1, tzinfo=UTC))
    run_id: str | None = None
    actor: str = "lifecycle_simulator"

    def __post_init__(self) -> None:
        _positive_int(self.package_count, "package_count")
        _positive_int(self.dispatch_batch_size, "dispatch_batch_size")
        _positive_int(self.inspection_servers, "inspection_servers")
        _positive_int(self.repair_servers, "repair_servers")
        _positive_int(self.cleaning_servers, "cleaning_servers")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ValueError("seed must be an integer")
        _positive_finite(self.horizon_hours, "horizon_hours")
        _positive_finite(self.dispatch_interval_hours, "dispatch_interval_hours")
        _validate_duration_range(self.use_duration_hours, "use_duration_hours")
        _validate_duration_range(
            self.inspection_service_hours, "inspection_service_hours"
        )
        _validate_duration_range(self.repair_service_hours, "repair_service_hours")
        _validate_duration_range(self.cleaning_service_hours, "cleaning_service_hours")
        for name, value in (
            ("lost_probability", self.lost_probability),
            ("repair_probability", self.repair_probability),
            ("retirement_probability", self.retirement_probability),
        ):
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.repair_probability + self.retirement_probability > 1:
            raise ValueError(
                "repair_probability + retirement_probability must not exceed 1"
            )
        if self.start_at.tzinfo is None or self.start_at.utcoffset() is None:
            raise ValueError("start_at must be timezone-aware")
        object.__setattr__(self, "start_at", self.start_at.astimezone(UTC))
        if not isinstance(self.actor, str) or not self.actor.strip():
            raise ValueError("actor must be a non-empty string")
        if self.actor != self.actor.strip():
            raise ValueError("actor must not contain surrounding whitespace")
        if self.run_id is not None:
            if not isinstance(self.run_id, str) or not self.run_id.strip():
                raise ValueError("run_id must be None or a non-empty string")
            if self.run_id != self.run_id.strip():
                raise ValueError("run_id must not contain surrounding whitespace")


def _positive_int(value: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")


def _positive_finite(value: float, name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number")


def _validate_duration_range(value: tuple[float, float], name: str) -> None:
    if not isinstance(value, tuple) or len(value) != 2:
        raise ValueError(f"{name} must be a (minimum, maximum) tuple")
    minimum, maximum = value
    if not math.isfinite(minimum) or not math.isfinite(maximum):
        raise ValueError(f"{name} values must be finite")
    if minimum < 0 or maximum < minimum:
        raise ValueError(f"{name} must satisfy 0 <= minimum <= maximum")


@dataclass(frozen=True, slots=True)
class StationMetrics:
    """Workload and queue measurements for one station over the horizon."""

    station: StationName
    capacity: int
    jobs_arrived: int
    jobs_started: int
    jobs_completed: int
    running_at_horizon: int
    queued_at_horizon: int
    total_queue_wait_hours: float
    mean_queue_wait_hours: float
    max_queue_wait_hours: float
    busy_hours: float
    utilization_pct: float


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """Immutable summary of a completed simulation run."""

    run_id: str
    seed: int
    horizon_hours: float
    package_count: int
    checkout_count: int
    completed_cycles: int
    lost_packages: int
    retired_packages: int
    event_count: int
    mean_cycle_time_hours: float
    state_counts: Mapping[PackageState, int]
    station_metrics: Mapping[StationName, StationMetrics]

    @property
    def in_process_packages(self) -> int:
        """Packages currently returned or undergoing reverse processing."""
        return sum(
            self.state_counts[state]
            for state in (
                PackageState.RETURNED,
                PackageState.INSPECTION,
                PackageState.REPAIR,
                PackageState.CLEANING,
            )
        )

    @property
    def throughput_per_100_hours(self) -> float:
        """Completed package cycles per 100 simulated hours."""
        return self.completed_cycles / self.horizon_hours * 100


@dataclass(frozen=True, slots=True)
class _ServiceReservation:
    server_id: int
    arrival_hour: float
    start_hour: float
    finish_hour: float
    duration_hours: float

    @property
    def wait_hours(self) -> float:
        return self.start_hour - self.arrival_hour


@dataclass(frozen=True, slots=True)
class _StationJob:
    arrival_hour: float
    start_hour: float
    finish_hour: float


class _StationScheduler:
    """FCFS identical-server scheduler with a reservation heap."""

    def __init__(
        self,
        name: StationName,
        capacity: int,
        duration_range: tuple[float, float],
    ) -> None:
        self.name = name
        self.capacity = capacity
        self.duration_range = duration_range
        self._servers = [(0.0, server_id) for server_id in range(capacity)]
        heapq.heapify(self._servers)
        self.jobs: list[_StationJob] = []

    def reserve(self, arrival_hour: float, rng: random.Random) -> _ServiceReservation:
        available_hour, server_id = heapq.heappop(self._servers)
        start_hour = max(arrival_hour, available_hour)
        duration = rng.uniform(*self.duration_range)
        finish_hour = start_hour + duration
        heapq.heappush(self._servers, (finish_hour, server_id))
        self.jobs.append(
            _StationJob(
                arrival_hour=arrival_hour,
                start_hour=start_hour,
                finish_hour=finish_hour,
            )
        )
        return _ServiceReservation(
            server_id=server_id,
            arrival_hour=arrival_hour,
            start_hour=start_hour,
            finish_hour=finish_hour,
            duration_hours=duration,
        )

    def metrics(self, horizon_hours: float) -> StationMetrics:
        waits = [
            max(0.0, min(job.start_hour, horizon_hours) - job.arrival_hour)
            for job in self.jobs
        ]
        busy_hours = sum(
            max(0.0, min(job.finish_hour, horizon_hours) - job.start_hour)
            for job in self.jobs
            if job.start_hour < horizon_hours
        )
        started = sum(job.start_hour <= horizon_hours for job in self.jobs)
        completed = sum(job.finish_hour <= horizon_hours for job in self.jobs)
        running = sum(
            job.start_hour <= horizon_hours < job.finish_hour for job in self.jobs
        )
        queued = sum(job.start_hour > horizon_hours for job in self.jobs)
        total_wait = sum(waits)
        mean_wait = fmean(waits) if waits else 0.0
        utilization = busy_hours / (self.capacity * horizon_hours) * 100
        return StationMetrics(
            station=self.name,
            capacity=self.capacity,
            jobs_arrived=len(self.jobs),
            jobs_started=started,
            jobs_completed=completed,
            running_at_horizon=running,
            queued_at_horizon=queued,
            total_queue_wait_hours=total_wait,
            mean_queue_wait_hours=mean_wait,
            max_queue_wait_hours=max(waits, default=0.0),
            busy_hours=busy_hours,
            utilization_pct=utilization,
        )


class LifecycleSimulator:
    """Run a discrete-event lifecycle simulation against a supplied ledger.

    Dispatches are generated at a fixed interval. Packages spend a sampled
    duration in use, may be lost, and otherwise visit inspection followed by
    repair (probabilistically) and cleaning. Each station uses FCFS scheduling
    with identical parallel servers. All lifecycle state changes are written
    to the supplied append-only ledger.
    """

    def __init__(self, config: SimulationConfig, ledger: LifecycleLedger) -> None:
        self.config = config
        self.ledger = ledger
        self._ran = False

    def run(self) -> SimulationResult:
        """Execute the run through the configured horizon and return metrics."""
        if self._ran:
            raise LifecycleSimulationError(
                "a LifecycleSimulator instance can run only once"
            )
        self._ran = True

        config = self.config
        rng = random.Random(config.seed)
        run_id = config.run_id or uuid4().hex
        package_ids = [
            f"{run_id}-PKG-{index:06d}" for index in range(1, config.package_count + 1)
        ]
        available = set(package_ids)
        checkout_started: dict[str, float] = {}
        checkout_counts: Counter[str] = Counter()
        cycle_times: list[float] = []
        checkout_count = 0
        completed_cycles = 0

        stations = {
            StationName.INSPECTION: _StationScheduler(
                StationName.INSPECTION,
                config.inspection_servers,
                config.inspection_service_hours,
            ),
            StationName.REPAIR: _StationScheduler(
                StationName.REPAIR,
                config.repair_servers,
                config.repair_service_hours,
            ),
            StationName.CLEANING: _StationScheduler(
                StationName.CLEANING,
                config.cleaning_servers,
                config.cleaning_service_hours,
            ),
        }

        # Heap entries are (simulated hour, insertion order, event kind, package ID).
        event_queue: list[tuple[float, int, str, str | None]] = []
        next_order = 0

        def schedule(hour: float, kind: str, package_id: str | None = None) -> None:
            nonlocal next_order
            next_order += 1
            heapq.heappush(event_queue, (hour, next_order, kind, package_id))

        def at_hour(hour: float) -> datetime:
            return config.start_at + timedelta(hours=hour)

        def reservation_metadata(
            reservation: _ServiceReservation,
            station: StationName,
        ) -> dict[str, object]:
            return {
                "run_id": run_id,
                "station": station.value,
                "server_id": reservation.server_id,
                "queue_arrival_hour": reservation.arrival_hour,
                "service_start_hour": reservation.start_hour,
                "service_end_hour": reservation.finish_hour,
                "queue_wait_hours": reservation.wait_hours,
                "service_duration_hours": reservation.duration_hours,
            }

        def enqueue_station(
            package_id: str,
            station: StationName,
            arrival_hour: float,
            action: LifecycleAction,
            completion_kind: str,
        ) -> None:
            reservation = stations[station].reserve(arrival_hour, rng)
            self.ledger.transition(
                package_id,
                action,
                actor=config.actor,
                occurred_at=at_hour(arrival_hour),
                metadata=reservation_metadata(reservation, station),
            )
            schedule(reservation.finish_hour, completion_kind, package_id)

        for index, registered_package_id in enumerate(package_ids, start=1):
            self.ledger.register_package(
                registered_package_id,
                actor=config.actor,
                occurred_at=at_hour(0),
                metadata={
                    "run_id": run_id,
                    "seed": config.seed,
                    "package_index": index,
                },
            )

        schedule(0.0, "dispatch")

        while event_queue:
            now, _, kind, package_id = heapq.heappop(event_queue)
            if now > config.horizon_hours:
                break

            if kind == "dispatch":
                selected = sorted(available)[: config.dispatch_batch_size]
                for selected_id in selected:
                    available.remove(selected_id)
                    checkout_count += 1
                    checkout_counts[selected_id] += 1
                    checkout_started[selected_id] = now
                    use_duration = rng.uniform(*config.use_duration_hours)
                    self.ledger.transition(
                        selected_id,
                        LifecycleAction.CHECK_OUT,
                        actor=config.actor,
                        occurred_at=at_hour(now),
                        metadata={
                            "run_id": run_id,
                            "cycle_number": checkout_counts[selected_id],
                            "dispatch_hour": now,
                            "planned_use_duration_hours": use_duration,
                        },
                    )
                    schedule(now + use_duration, "return", selected_id)

                next_dispatch = now + config.dispatch_interval_hours
                if next_dispatch <= config.horizon_hours:
                    schedule(next_dispatch, "dispatch")
                continue

            if package_id is None:
                raise LifecycleSimulationError(f"event {kind!r} has no package ID")

            if kind == "return":
                if rng.random() < config.lost_probability:
                    self.ledger.transition(
                        package_id,
                        LifecycleAction.REPORT_LOST,
                        actor=config.actor,
                        occurred_at=at_hour(now),
                        metadata={"run_id": run_id, "loss_hour": now},
                    )
                    checkout_started.pop(package_id, None)
                    continue

                self.ledger.transition(
                    package_id,
                    LifecycleAction.RETURN,
                    actor=config.actor,
                    occurred_at=at_hour(now),
                    metadata={"run_id": run_id, "return_hour": now},
                )
                enqueue_station(
                    package_id,
                    StationName.INSPECTION,
                    now,
                    LifecycleAction.START_INSPECTION,
                    "inspection_complete",
                )
                continue

            if kind == "inspection_complete":
                outcome = rng.random()
                if outcome < config.retirement_probability:
                    self.ledger.transition(
                        package_id,
                        LifecycleAction.RETIRE,
                        actor=config.actor,
                        occurred_at=at_hour(now),
                        metadata={"run_id": run_id, "retirement_hour": now},
                    )
                    checkout_started.pop(package_id, None)
                elif outcome < (
                    config.retirement_probability + config.repair_probability
                ):
                    enqueue_station(
                        package_id,
                        StationName.REPAIR,
                        now,
                        LifecycleAction.SEND_TO_REPAIR,
                        "repair_complete",
                    )
                else:
                    enqueue_station(
                        package_id,
                        StationName.CLEANING,
                        now,
                        LifecycleAction.SEND_TO_CLEANING,
                        "cleaning_complete",
                    )
                continue

            if kind == "repair_complete":
                enqueue_station(
                    package_id,
                    StationName.CLEANING,
                    now,
                    LifecycleAction.SEND_TO_CLEANING,
                    "cleaning_complete",
                )
                continue

            if kind == "cleaning_complete":
                self.ledger.transition(
                    package_id,
                    LifecycleAction.COMPLETE_CLEANING,
                    actor=config.actor,
                    occurred_at=at_hour(now),
                    metadata={"run_id": run_id, "available_hour": now},
                )
                available.add(package_id)
                completed_cycles += 1
                started_at = checkout_started.pop(package_id, None)
                if started_at is not None:
                    cycle_times.append(now - started_at)
                continue

            raise LifecycleSimulationError(f"unknown scheduled event kind: {kind}")

        snapshots = [self.ledger.get_snapshot(package_id) for package_id in package_ids]
        state_counts = Counter(snapshot.state for snapshot in snapshots)
        for state in PackageState:
            state_counts.setdefault(state, 0)
        event_count = sum(snapshot.event_count for snapshot in snapshots)
        station_metrics = {
            name: station.metrics(config.horizon_hours)
            for name, station in stations.items()
        }
        return SimulationResult(
            run_id=run_id,
            seed=config.seed,
            horizon_hours=config.horizon_hours,
            package_count=config.package_count,
            checkout_count=checkout_count,
            completed_cycles=completed_cycles,
            lost_packages=state_counts[PackageState.LOST],
            retired_packages=state_counts[PackageState.RETIRED],
            event_count=event_count,
            mean_cycle_time_hours=fmean(cycle_times) if cycle_times else 0.0,
            state_counts=MappingProxyType(dict(state_counts)),
            station_metrics=MappingProxyType(station_metrics),
        )
