"""Executable blind-zone response chain for the selected per-axle strategy.

This module scripts the exact business sample from the task and drives the
same :class:`~axlewatch.workbench.Workbench` service that the CLI and HTTP
adapter use, so the evidence is a real signal chain rather than two reports:

1. Early sample: K27/ax1 drift, K41/ax2 real hot axle, K58/ax3 blind (plus a
   complete resend of k27p1 and one invalid retest slot).
2. Generation 1 per-axle plan: K27 calibration, K41 60 km/h axle limit,
   K58 inspection-and-stop. Dispatch contrast matrix proves scope, sensor
   revision, generation and one-time-consumption gates.
3. Supplement K58/ax3=81,81 (two stable readings): all three targets reach a
   conclusion; K27 and K58 need calibration, K41 stays at 60 km/h.
4. Generation 2 plan supersedes generation 1. Old orders stay readable but are
   refused by the dispatch gate; the new generation orders are dispatched.
5. Reopen the SQLite file and read plans, orders and receipts back.

The alternative section-conservative strategy is deliberately not selected in
this delivery; the policy function remains available in
:mod:`axlewatch.response_policy` for completeness.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
from typing import Any

from .response_policy import STRATEGY_PER_AXLE
from .workbench import Workbench


SELECTED_STRATEGY = STRATEGY_PER_AXLE
STRATEGY_LABEL = "per-axle-targeted"

# ---------------------------------------------------------------------------
# Canonical sample (identical business sample to docs/examples and the demo)
# ---------------------------------------------------------------------------


def sample_row(
    key: str,
    train_id: str,
    axle_id: str,
    source: str,
    value: str,
    evidence_revision: int = 1,
    *,
    valid: bool = True,
    reason: str = "",
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "key": key,
        "train_id": train_id,
        "axle_id": axle_id,
        "source": source,
        "value": value,
        "sensor_revision": 4,
        "evidence_revision": evidence_revision,
    }
    if not valid:
        row["valid"] = False
        row["reason"] = reason or "masked"
    return row


def early_readings() -> list[dict[str, Any]]:
    """Initial observation set: drift, hot, blind + resend + invalid slot."""
    return [
        sample_row("k27p1", "K27", "ax1", "primary", "86"),
        sample_row("k27p2", "K27", "ax1", "primary", "87"),
        sample_row("k27r1", "K27", "ax1", "retest", "78"),
        sample_row("k27r2", "K27", "ax1", "retest", "78"),
        sample_row("k41p1", "K41", "ax2", "primary", "93"),
        sample_row("k41p2", "K41", "ax2", "primary", "94"),
        sample_row("k41r1", "K41", "ax2", "retest", "93"),
        sample_row("k41r2", "K41", "ax2", "retest", "94"),
        sample_row("k58p1", "K58", "ax3", "primary", "91"),
        sample_row("k58p2", "K58", "ax3", "primary", "92"),
        # Complete identical resend of one primary reading: counted once.
        sample_row("k27p1", "K27", "ax1", "primary", "86"),
        # Invalid retest slot: retained with its reason, excluded from pairing.
        sample_row(
            "k58-mask", "K58", "ax3", "retest", "99",
            valid=False, reason="masked",
        ),
    ]


def supplement_readings() -> list[dict[str, Any]]:
    """Independent stable K58 retest arriving as evidence revision 2."""
    return [
        sample_row("k58r1", "K58", "ax3", "retest", "81", evidence_revision=2),
        sample_row("k58r2", "K58", "ax3", "retest", "81", evidence_revision=2),
    ]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def order_for_target(
    issue_result: dict[str, Any],
    target: str,
    kind: str | None = None,
) -> dict[str, Any]:
    matches = [
        order
        for order in issue_result["orders"]
        if order["target"] == target and (kind is None or order["kind"] == kind)
    ]
    if len(matches) != 1:
        raise AssertionError(
            f"expected exactly one order for {target!r} kind={kind!r}, "
            f"found {[o['order_id'] for o in matches]}"
        )
    return matches[0]


def state_map(diagnosis_payload: dict[str, Any]) -> dict[str, str]:
    return {
        target: item["state"]
        for target, item in diagnosis_payload["diagnoses"].items()
    }


def _attempt(
    wb: Workbench,
    *,
    case: str,
    order: dict[str, Any] | str,
    train_id: str,
    axle_id: str,
    sensor_revision: int,
    generation: int,
    expected_reason: str,
) -> dict[str, Any]:
    order_id = order["order_id"] if isinstance(order, dict) else order
    result = wb.dispatch(order_id, train_id, axle_id, sensor_revision, generation)
    ok = result["reason"] == expected_reason
    return {
        "case": case,
        "request": {
            "order_id": order_id,
            "train_id": train_id,
            "axle_id": axle_id,
            "installed_sensor_revision": sensor_revision,
            "plan_generation": generation,
        },
        "expected_reason": expected_reason,
        "actual": result,
        "ok": ok,
    }


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: Any = None) -> bool:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    return bool(ok)


# ---------------------------------------------------------------------------
# Ordering / batching invariance probe
# ---------------------------------------------------------------------------


def ordering_invariance_probe() -> dict[str, Any]:
    """Same diagnosis under single-row, reverse, split-batch and resend arrival."""
    all_rows = early_readings() + supplement_readings()
    patterns: dict[str, list[list[dict[str, Any]]] | str] = {
        "single-batch": [all_rows],
        "single-row-arrival": [[row] for row in all_rows],
        "reverse-batch": [list(reversed(all_rows))],
        "early-batch-then-supplement-singletons": [
            early_readings(),
            [supplement_readings()[0]],
            [supplement_readings()[1]],
        ],
        "shuffled-chunks": _shuffled_chunks(all_rows, seed=20261212, chunk=4),
        "full-resend": [all_rows, [dict(row) for row in all_rows]],
    }
    baseline: dict[str, Any] | None = None
    results: dict[str, Any] = {}
    all_equal = True
    for name, batches in patterns.items():
        with Workbench(":memory:") as wb:
            for batch in batches:
                wb.ingest(batch)
            payload = wb.diagnose().payload()
        if baseline is None:
            baseline = payload
            equal = True
        else:
            equal = payload == baseline
        all_equal = all_equal and equal
        results[name] = {
            "equal_to_single_batch": equal,
            "states": state_map(payload),
            "complete": payload["complete"],
            "uncertain": payload["uncertain"],
        }
    return {"patterns": results, "all_equal": all_equal}


def _shuffled_chunks(rows: list[dict[str, Any]], seed: int, chunk: int) -> list[list[dict[str, Any]]]:
    import random

    rng = random.Random(seed)
    shuffled = list(rows)
    rng.shuffle(shuffled)
    return [shuffled[i : i + chunk] for i in range(0, len(shuffled), chunk)]


def open_superseded_probe() -> dict[str, Any]:
    """An old-plan order that is still open must still be refused after supersession."""
    checks: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    with Workbench(":memory:") as wb:
        wb.ingest(early_readings())
        first = wb.issue(strategy=SELECTED_STRATEGY)
        g1 = first["plan"]["generation"]
        stop_old = order_for_target(first, "K58/ax3", "inspection-stop")
        wb.ingest(supplement_readings())
        second = wb.issue(strategy=SELECTED_STRATEGY)
        g2 = second["plan"]["generation"]
        stop_new = order_for_target(second, "K58/ax3", "calibration")
        hot_new = order_for_target(second, "K41/ax2", "axle-speed-limit")

        cases.append(_attempt(
            wb, case="open-old-plan-stop-after-supersession",
            order=stop_old, train_id="K58", axle_id="ax3",
            sensor_revision=4, generation=g1,
            expected_reason="plan-superseded",
        ))
        cases.append(_attempt(
            wb, case="current-new-calibration-accepted",
            order=stop_new, train_id="K58", axle_id="ax3",
            sensor_revision=4, generation=g2,
            expected_reason="work-order-applied",
        ))
        cases.append(_attempt(
            wb, case="current-order-with-old-request-generation",
            order=hot_new, train_id="K41", axle_id="ax2",
            sensor_revision=4, generation=g1,
            expected_reason="plan-generation-mismatch",
        ))
        cases.append(_attempt(
            wb, case="old-stop-still-open-and-still-superseded",
            order=stop_old, train_id="K58", axle_id="ax3",
            sensor_revision=4, generation=g1,
            expected_reason="plan-superseded",
        ))
    for case in cases:
        _check(checks, f"contrast:{case['case']}", case["ok"], case["actual"]["reason"])
    _check(checks, "generations-advanced", g2 > g1, {"g1": g1, "g2": g2})
    return {
        "generation_one": g1,
        "generation_two": g2,
        "cases": cases,
        "checks": checks,
        "all_checks": all(item["ok"] for item in checks),
    }


# ---------------------------------------------------------------------------
# Main persistent chain
# ---------------------------------------------------------------------------


def run_per_axle_scenario(wb: Workbench) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    section_id = wb.configuration()["section_id"]
    rule_version = int(wb.configuration()["rule_version"])
    report: dict[str, Any] = {
        "selected_strategy": SELECTED_STRATEGY,
        "strategy_label": STRATEGY_LABEL,
        "strategy_rule_version": "per-axle-v1",
        "section_id": section_id,
        "rule_version": rule_version,
        "timeline": [],
    }

    # ---- Phase 0: early sample with a local K58 blind zone --------------
    early = wb.ingest(early_readings())
    early_intake = {
        key: early[key] for key in ("inserted", "replayed", "rejected", "digest")
    }
    states0 = state_map(early["diagnosis"])
    isolated0 = early["diagnosis"]["isolated"]
    report["early_intake"] = early_intake
    report["phase_zero"] = {
        "states": states0,
        "complete": early["diagnosis"]["complete"],
        "uncertain": early["diagnosis"]["uncertain"],
        "isolated": isolated0,
    }
    _check(checks, "early-resend-counted-once", early_intake["replayed"] == 1, early_intake)
    _check(checks, "early-inserted-unique", early_intake["inserted"] == 11, early_intake)
    _check(checks, "k27-drift-at-blind-phase", states0.get("K27/ax1") == "sensor-drift", states0)
    _check(checks, "k41-hot-at-blind-phase", states0.get("K41/ax2") == "bearing-hot", states0)
    _check(checks, "k58-blind-at-blind-phase", states0.get("K58/ax3") == "insufficient-retest", states0)
    _check(checks, "masked-slot-isolated", any(item["key"] == "k58-mask" for item in isolated0), isolated0)

    # ---- Generation 1: blind-zone per-axle plan --------------------------
    first = wb.issue(strategy=SELECTED_STRATEGY)
    g1 = int(first["plan"]["generation"])
    o27_1 = order_for_target(first, "K27/ax1", "calibration")
    o41_1 = order_for_target(first, "K41/ax2", "axle-speed-limit")
    o58_1 = order_for_target(first, "K58/ax3", "inspection-stop")
    report["generation_one"] = {"plan": first["plan"], "orders": first["orders"]}
    _check(checks, "g1-active-blind-mode", first["plan"]["mode"] == "per-axle-blind" and first["plan"]["active"])
    _check(checks, "g1-bind-section-rule-digest",
           first["plan"]["section_id"] == section_id
           and first["plan"]["rule_version"] == rule_version
           and bool(first["plan"]["diagnosis_digest"]))
    _check(checks, "g1-three-targeted-orders", first["issued"] == 3,
           [o["kind"] for o in first["orders"]])
    _check(checks, "g1-k41-is-60-only-for-ax2", o41_1["speed_limit"] == 60 and o41_1["target"] == "K41/ax2")
    _check(checks, "g1-k58-is-inspection-stop", o58_1["kind"] == "inspection-stop" and o58_1["speed_limit"] is None)
    _check(checks, "g1-orders-bind-revision-4",
           all(o["sensor_revision"] == 4 for o in first["orders"]))

    # ---- Dispatch contrast matrix against generation 1 -------------------
    g1_cases: list[dict[str, Any]] = []
    g1_cases.append(_attempt(
        wb, case="unknown-order", order="order-id-that-does-not-exist",
        train_id="K41", axle_id="ax2", sensor_revision=4, generation=g1,
        expected_reason="unknown-order",
    ))
    g1_cases.append(_attempt(
        wb, case="wrong-axle-scope", order=o41_1,
        train_id="K58", axle_id="ax3", sensor_revision=4, generation=g1,
        expected_reason="wrong-axle-scope",
    ))
    g1_cases.append(_attempt(
        wb, case="stale-sensor-revision", order=o27_1,
        train_id="K27", axle_id="ax1", sensor_revision=3, generation=g1,
        expected_reason="stale-sensor-revision",
    ))
    g1_cases.append(_attempt(
        wb, case="request-generation-points-elsewhere", order=o58_1,
        train_id="K58", axle_id="ax3", sensor_revision=4, generation=g1 + 1,
        expected_reason="plan-generation-mismatch",
    ))
    g1_cases.append(_attempt(
        wb, case="apply-k27-calibration-g1", order=o27_1,
        train_id="K27", axle_id="ax1", sensor_revision=4, generation=g1,
        expected_reason="work-order-applied",
    ))
    g1_cases.append(_attempt(
        wb, case="apply-k41-60-limit-g1", order=o41_1,
        train_id="K41", axle_id="ax2", sensor_revision=4, generation=g1,
        expected_reason="work-order-applied",
    ))
    g1_cases.append(_attempt(
        wb, case="apply-k58-inspection-stop-g1", order=o58_1,
        train_id="K58", axle_id="ax3", sensor_revision=4, generation=g1,
        expected_reason="work-order-applied",
    ))
    g1_cases.append(_attempt(
        wb, case="repeat-k41-g1", order=o41_1,
        train_id="K41", axle_id="ax2", sensor_revision=4, generation=g1,
        expected_reason="order-already-consumed",
    ))
    report["dispatch_contrast_generation_one"] = g1_cases
    for case in g1_cases:
        _check(checks, f"g1:{case['case']}", case["ok"], case["actual"]["reason"])

    # ---- Supplement: K58 retest arrives ---------------------------------
    supplement = wb.ingest(supplement_readings())
    resend = wb.ingest(supplement_readings())
    states1 = state_map(supplement["diagnosis"])
    report["supplement_intake"] = {
        "first": {k: supplement[k] for k in ("inserted", "replayed", "digest")},
        "full_resend": {k: resend[k] for k in ("inserted", "replayed", "digest")},
    }
    report["phase_after_supplement"] = {
        "states": states1,
        "complete": supplement["diagnosis"]["complete"],
        "uncertain": supplement["diagnosis"]["uncertain"],
    }
    _check(checks, "supplement-inserted-two", supplement["inserted"] == 2)
    _check(checks, "supplement-full-resend-idempotent",
           resend["inserted"] == 0 and resend["replayed"] == 2)
    _check(checks, "k27-still-drift", states1.get("K27/ax1") == "sensor-drift", states1)
    _check(checks, "k41-still-hot-60", states1.get("K41/ax2") == "bearing-hot", states1)
    _check(checks, "k58-resolved-as-drift-needs-calibration",
           states1.get("K58/ax3") == "sensor-drift", states1)
    _check(checks, "all-targets-diagnosed", supplement["diagnosis"]["complete"] is True)

    # ---- Ordering invariance (single / reverse / split / resend) ----------
    invariance = ordering_invariance_probe()
    report["ordering_invariance"] = invariance
    _check(checks, "ordering-batching-invariance", invariance["all_equal"])

    # ---- Generation 2: new evidence -> new scheme generation -------------
    second = wb.issue(strategy=SELECTED_STRATEGY)
    g2 = int(second["plan"]["generation"])
    o27_2 = order_for_target(second, "K27/ax1", "calibration")
    o41_2 = order_for_target(second, "K41/ax2", "axle-speed-limit")
    o58_2 = order_for_target(second, "K58/ax3", "calibration")
    report["generation_two"] = {"plan": second["plan"], "orders": second["orders"]}
    _check(checks, "g2-new-generation", g2 > g1, {"g1": g1, "g2": g2})
    _check(checks, "g2-mode-per-axle-no-blind",
           second["plan"]["mode"] == "per-axle" and second["plan"]["blind"] == [])
    _check(checks, "g2-k27-calibration", o27_2["kind"] == "calibration")
    _check(checks, "g2-k41-60-retained", o41_2["kind"] == "axle-speed-limit" and o41_2["speed_limit"] == 60)
    _check(checks, "g2-k58-calibration-replaces-stop", o58_2["kind"] == "calibration")
    _check(checks, "g2-distinct-order-ids-from-g1",
           {o27_2["order_id"], o41_2["order_id"], o58_2["order_id"]}.isdisjoint(
               {o27_1["order_id"], o41_1["order_id"], o58_1["order_id"]}))
    _check(checks, "signal-state-current-is-g2",
           wb.signal_state()["current_generation"] == g2)

    # ---- Post-supersession contrast against the live chain ----------------
    g2_cases: list[dict[str, Any]] = []
    g2_cases.append(_attempt(
        wb, case="old-g1-k58-stop-after-new-plan", order=o58_1,
        train_id="K58", axle_id="ax3", sensor_revision=4, generation=g1,
        expected_reason="plan-superseded",
    ))
    g2_cases.append(_attempt(
        wb, case="old-g1-k41-limit-after-new-plan", order=o41_1,
        train_id="K41", axle_id="ax2", sensor_revision=4, generation=g1,
        expected_reason="plan-superseded",
    ))
    g2_cases.append(_attempt(
        wb, case="g2-k58-stale-field-revision", order=o58_2,
        train_id="K58", axle_id="ax3", sensor_revision=7, generation=g2,
        expected_reason="stale-sensor-revision",
    ))
    g2_cases.append(_attempt(
        wb, case="g2-k27-wrong-axle", order=o27_2,
        train_id="K58", axle_id="ax3", sensor_revision=4, generation=g2,
        expected_reason="wrong-axle-scope",
    ))
    g2_cases.append(_attempt(
        wb, case="g2-k41-request-with-old-generation", order=o41_2,
        train_id="K41", axle_id="ax2", sensor_revision=4, generation=g1,
        expected_reason="plan-generation-mismatch",
    ))
    g2_cases.append(_attempt(
        wb, case="apply-g2-k27-calibration", order=o27_2,
        train_id="K27", axle_id="ax1", sensor_revision=4, generation=g2,
        expected_reason="work-order-applied",
    ))
    g2_cases.append(_attempt(
        wb, case="apply-g2-k41-60", order=o41_2,
        train_id="K41", axle_id="ax2", sensor_revision=4, generation=g2,
        expected_reason="work-order-applied",
    ))
    g2_cases.append(_attempt(
        wb, case="apply-g2-k58-calibration", order=o58_2,
        train_id="K58", axle_id="ax3", sensor_revision=4, generation=g2,
        expected_reason="work-order-applied",
    ))
    g2_cases.append(_attempt(
        wb, case="repeat-g2-k58", order=o58_2,
        train_id="K58", axle_id="ax3", sensor_revision=4, generation=g2,
        expected_reason="order-already-consumed",
    ))
    report["dispatch_contrast_generation_two"] = g2_cases
    for case in g2_cases:
        _check(checks, f"g2:{case['case']}", case["ok"], case["actual"]["reason"])

    # ---- Open (never consumed) superseded-order contrast ------------------
    open_probe = open_superseded_probe()
    report["open_superseded_probe"] = {
        key: value for key, value in open_probe.items() if key != "checks"
    }
    checks.extend(open_probe["checks"])

    accepted = [
        case for group in (g1_cases, g2_cases)
        for case in group
        if case["actual"]["accepted"]
    ]
    report["accepted_dispatches"] = [
        {
            "case": case["case"],
            "order_id": case["request"]["order_id"],
            "request": case["request"],
            "receipt": case["actual"]["receipt"],
        }
        for case in accepted
    ]
    report["checks"] = checks
    report["all_checks"] = all(item["ok"] for item in checks)
    return report


# ---------------------------------------------------------------------------
# SQLite reopen read-back
# ---------------------------------------------------------------------------


def verify_reopen(db_path: str, report: dict[str, Any]) -> dict[str, Any]:
    """Reopen the persisted database and prove history reads back unchanged."""
    with Workbench(db_path) as reopened:
        plans = reopened.plans()
        orders = reopened.orders()
        claims = [claim.payload() for claim in reopened.store.claims()]
        measurements = reopened.store.measurements()
        claims_by_order = {claim["order_id"]: claim for claim in claims}

        expected_accepted = {
            item["order_id"]: item["request"] for item in report["accepted_dispatches"]
        }
        receipt_checks = []
        for order_id, request in expected_accepted.items():
            claim = claims_by_order.get(order_id)
            ok = (
                claim is not None
                and claim["train_id"] == request["train_id"]
                and claim["axle_id"] == request["axle_id"]
                and claim["installed_sensor_revision"] == request["installed_sensor_revision"]
                and claim["plan_generation"] == request["plan_generation"]
            )
            receipt_checks.append({"order_id": order_id, "ok": ok})

        g1_order_ids = {o["order_id"] for o in report["generation_one"]["orders"]}
        g2_order_ids = {o["order_id"] for o in report["generation_two"]["orders"]}
        order_by_id = {o["order_id"]: o for o in orders}
        old_history_intact = all(
            order_id in order_by_id and order_by_id[order_id]["status"] == "consumed"
            for order_id in g1_order_ids | g2_order_ids
        )
        generations = [plan["generation"] for plan in plans]
        readback = {
            "db_path": db_path,
            "plan_count": len(plans),
            "generations": generations,
            "plan_modes": [
                {"generation": p["generation"], "mode": p["mode"],
                 "strategy": p.get("strategy"), "active": p["active"]}
                for p in plans
            ],
            "order_count": len(orders),
            "order_statuses": [
                {"order_id": o["order_id"], "target": o["target"],
                 "kind": o["kind"], "status": o["status"],
                 "plan_generation": next(
                     (p["generation"] for p in plans if p["plan_id"] == o["plan_id"]),
                     None,
                 )}
                for o in orders
            ],
            "claim_count": len(claims),
            "measurement_count": len(measurements),
            "receipt_checks": receipt_checks,
            "old_and_new_orders_readable_consumed": old_history_intact,
        }
        readback["ok"] = (
            len(plans) == 2
            and generations == sorted(generations)
            and len(orders) == 6
            and len(claims) == len(expected_accepted) == 6
            and len(measurements) == 13
            and all(item["ok"] for item in receipt_checks)
            and old_history_intact
        )
        return readback


def run_fault_replay(db_path: str | None = None) -> dict[str, Any]:
    """Run the full chain; default to a fresh temporary SQLite file.

    The replay always verifies cross-connection read-back, so ``:memory:`` is
    treated like an absent path and replaced by a fresh temporary file (an
    in-memory database cannot be reopened by a second connection).
    """
    temporary = False
    if db_path is None or db_path == ":memory:":
        folder = tempfile.mkdtemp(prefix="axlewatch-chain-")
        db_path = str(Path(folder) / "blind-chain.db")
        temporary = True
    with Workbench(db_path) as workbench:
        report = run_per_axle_scenario(workbench)
    report["db_path"] = db_path
    report["temporary_database"] = temporary
    report["readback"] = verify_reopen(db_path, report)
    report["all_checks"] = bool(report["all_checks"]) and bool(report["readback"]["ok"])
    return report
