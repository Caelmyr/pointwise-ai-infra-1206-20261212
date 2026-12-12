"""Application service joining diagnosis, planning, and dispatch."""
from decimal import Decimal
from typing import Any, Iterable

from .paired_analysis import AnalysisPolicy, DiagnosisReport, analyze_pairs
from .response_policy import (
    STRATEGY_COMPLETE,
    STRATEGY_PER_AXLE,
    ResponsePlan,
    effective_speed_limits,
    plan_complete_response,
    plan_per_axle_response,
)
from .runlog_ingest import Measurement, normalize_runlog
from .sensor_catalog import AxleCatalog
from .signal_dispatch import DispatchRequest, dispatch_workorder
from .workorder_issue import issue_response
from .workorder_store import WorkOrderStore


DEFAULT_SENSORS = {"K27/ax1": 4, "K41/ax2": 4, "K58/ax3": 4}

RESPONSE_STRATEGIES = (STRATEGY_COMPLETE, STRATEGY_PER_AXLE)


class Workbench:
    def __init__(self, database: str = ":memory:"):
        self.store = WorkOrderStore(database)
        self.ensure_configuration()

    def close(self):
        self.store.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def ensure_configuration(self):
        if self.store.setting("deployment") is None:
            self.configure(
                section_id="Donghuan-line-7",
                sensors=DEFAULT_SENSORS,
                hot_threshold="85",
                drift_threshold="5",
                max_spread="1",
                rule_version=1,
            )

    def configure(
        self,
        section_id: str,
        sensors: dict[str, int],
        hot_threshold: Decimal | str,
        drift_threshold: Decimal | str,
        max_spread: Decimal | str,
        rule_version: int,
    ) -> dict[str, Any]:
        catalog = AxleCatalog.from_mapping(sensors)
        policy = AnalysisPolicy(
            Decimal(str(hot_threshold)),
            Decimal(str(drift_threshold)),
            Decimal(str(max_spread)),
        )
        self.store.set_setting(
            "deployment",
            {
                "section_id": section_id,
                "sensors": {target: sensors[target] for target in catalog.targets},
                "catalog_revision": catalog.revision,
                "policy": policy.payload(),
            },
        )
        self.store.set_setting("rule_version", int(rule_version))
        return self.configuration()

    def configuration(self) -> dict[str, Any]:
        deployment = self.store.setting("deployment", {})
        return {
            **deployment,
            "rule_version": int(self.store.setting("rule_version", 1)),
        }

    def catalog(self) -> AxleCatalog:
        config = self.configuration()
        return AxleCatalog.from_mapping(
            config["sensors"],
            revision=int(config.get("catalog_revision", 1)),
        )

    def policy(self) -> AnalysisPolicy:
        raw = self.configuration()["policy"]
        return AnalysisPolicy(
            Decimal(raw["hot_threshold"]),
            Decimal(raw["drift_threshold"]),
            Decimal(raw["max_spread"]),
            int(raw["minimum_samples"]),
            raw["version"],
        )

    def ingest(self, rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
        batch = normalize_runlog(rows, self.store.measurements())
        persisted = self.store.save_measurements(batch.inserted)
        return {
            **batch.payload(),
            "persisted": persisted,
            "diagnosis": self.diagnose().payload(),
        }

    def diagnose(self) -> DiagnosisReport:
        return analyze_pairs(self.store.measurements(), self.catalog(), self.policy())

    def plan(self) -> ResponsePlan:
        return plan_complete_response(
            self.diagnose(),
            int(self.configuration()["rule_version"]),
        )

    def plan_for_strategy(self, strategy: str = STRATEGY_COMPLETE) -> ResponsePlan:
        """Build the current plan for a named response strategy.

        ``complete`` is the legacy all-targets-required plan. ``per-axle`` is
        the selected blind-zone strategy: every diagnosed target receives its
        own bounded action, including an inspection-stop for a blind axle.
        """
        diagnosis = self.diagnose()
        rule_version = int(self.configuration()["rule_version"])
        if strategy == STRATEGY_COMPLETE:
            return plan_complete_response(diagnosis, rule_version)
        if strategy == STRATEGY_PER_AXLE:
            return plan_per_axle_response(diagnosis, rule_version)
        raise ValueError(
            f"unsupported response strategy: {strategy!r}; "
            f"expected one of {','.join(RESPONSE_STRATEGIES)}"
        )

    def issue(self, strategy: str = STRATEGY_COMPLETE) -> dict[str, Any]:
        diagnosis = self.diagnose()
        plan = self.plan_for_strategy(strategy)
        result = issue_response(
            self.store,
            self.configuration()["section_id"],
            plan,
            self.catalog(),
        )
        current = self.store.current_executable_plan(
            self.configuration()["section_id"]
        )
        return {
            **result.payload(),
            "strategy": strategy,
            "diagnosis": diagnosis.payload(),
            "plan_active": plan.active,
            "blind": list(plan.blind),
            "current_generation": current.generation if current is not None else None,
            "effective_speed_limits": effective_speed_limits(plan),
        }

    def dispatch(
        self,
        order_id: str,
        train_id: str,
        axle_id: str,
        installed_sensor_revision: int,
        plan_generation: int,
    ) -> dict[str, Any]:
        request = DispatchRequest(
            order_id,
            train_id,
            axle_id,
            int(installed_sensor_revision),
            int(plan_generation),
        )
        return dispatch_workorder(self.store, request).payload()

    def orders(self, plan_id: str | None = None) -> list[dict[str, Any]]:
        return [order.payload() for order in self.store.orders(plan_id)]

    def plans(self) -> list[dict[str, Any]]:
        return [plan.view() for plan in self.store.plans()]

    def signal_state(self) -> dict[str, Any]:
        """The single source of truth for what automatic signals may do now.

        Only orders bound to the newest executable plan of the section and
        still ``open`` are enforceable. Orders of superseded plans and consumed
        orders remain in history but are not returned as enforceable.
        """
        section_id = self.configuration()["section_id"]
        current = self.store.current_executable_plan(section_id)
        if current is None:
            return {
                "section_id": section_id,
                "current_plan_id": None,
                "current_generation": None,
                "strategy": None,
                "mode": None,
                "effective_speed_limits": {},
                "enforceable_orders": [],
                "claims": [claim.payload() for claim in self.store.claims()],
            }
        current_orders = self.store.orders(current.plan_id)
        enforceable = [
            order.payload() for order in current_orders if order.status == "open"
        ]
        return {
            "section_id": section_id,
            "current_plan_id": current.plan_id,
            "current_generation": current.generation,
            "strategy": current.payload.get("strategy", STRATEGY_COMPLETE),
            "mode": current.mode,
            "effective_speed_limits": _effective_limits_from_payload(current.payload),
            "enforceable_orders": enforceable,
            "current_orders": [order.payload() for order in current_orders],
            "claims": [claim.payload() for claim in self.store.claims()],
        }

    def status(self) -> dict[str, Any]:
        return {
            "configuration": self.configuration(),
            "diagnosis": self.diagnose().payload(),
            "plans": self.plans(),
            "orders": self.orders(),
            "claims": [claim.payload() for claim in self.store.claims()],
            "signals": self.signal_state(),
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "status": self.status(),
            "store": self.store.snapshot(),
        }


def demo_payload(workbench: Workbench) -> dict[str, Any]:
    early = [
        _row("k27p1", "K27", "ax1", "primary", "86"),
        _row("k27p2", "K27", "ax1", "primary", "87"),
        _row("k27r1", "K27", "ax1", "retest", "78"),
        _row("k27r2", "K27", "ax1", "retest", "78"),
        _row("k41p1", "K41", "ax2", "primary", "93"),
        _row("k41p2", "K41", "ax2", "primary", "94"),
        _row("k41r1", "K41", "ax2", "retest", "93"),
        _row("k41r2", "K41", "ax2", "retest", "94"),
        _row("k58p1", "K58", "ax3", "primary", "91"),
        _row("k58p2", "K58", "ax3", "primary", "92"),
        _row("k27p1", "K27", "ax1", "primary", "86"),
        {
            **_row("k58-mask", "K58", "ax3", "retest", "99"),
            "valid": False,
            "reason": "masked",
        },
    ]
    supplement = [
        _row("k58r1", "K58", "ax3", "retest", "81", 2),
        _row("k58r2", "K58", "ax3", "retest", "81", 2),
    ]
    early_batch = workbench.ingest(early)
    withheld = workbench.issue()
    supplement_batch = workbench.ingest(supplement)
    complete = workbench.issue()
    hot_order = next(
        (order for order in complete["orders"] if order["kind"] == "axle-speed-limit"),
        None,
    )
    applied = None
    if hot_order is not None:
        applied = workbench.dispatch(
            hot_order["order_id"],
            "K41",
            "ax2",
            4,
            complete["plan"]["generation"],
        )
    return {
        "early": early_batch,
        "withheld": withheld,
        "supplement": supplement_batch,
        "complete": complete,
        "dispatch": applied,
    }


def _row(
    key: str,
    train_id: str,
    axle_id: str,
    source: str,
    value: str,
    evidence_revision: int = 1,
) -> dict[str, Any]:
    return {
        "key": key,
        "train_id": train_id,
        "axle_id": axle_id,
        "source": source,
        "value": value,
        "sensor_revision": 4,
        "evidence_revision": evidence_revision,
    }


def _effective_limits_from_payload(plan_payload: dict[str, Any]) -> dict[str, int]:
    """Compute strictest per-target speed from a persisted plan payload."""
    limits: dict[str, int] = {}
    for action in plan_payload.get("actions", ()):  # type: ignore[union-attr]
        limit = action.get("speed_limit")
        if limit is None:
            continue
        target = action["target"]
        limit = int(limit)
        if target not in limits or limit < limits[target]:
            limits[target] = limit
    return limits


def measurement_payload(rows: Iterable[Measurement]) -> list[dict[str, Any]]:
    return [row.payload() for row in rows]
