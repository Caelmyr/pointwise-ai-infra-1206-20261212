"""Apply a work order to the requested train and axle.

The automatic signal path is a strict gate. A request may reach the signal
actuator only when *all* of the following hold:

1. the work order exists;
2. its train/axle scope equals the request target exactly;
3. the field sensor revision equals the revision bound on the order;
4. the order's plan exists, is active and executable (never ``withheld``);
5. the request's plan generation equals the order's bound plan generation;
6. that plan is the newest executable plan for the section (a later evidence
   generation has superseded older plans, whose orders stay readable history
   but can no longer drive automatic signals);
7. the order has not already been consumed.

Every failure returns an explicit, stable reason code instead of raising.
"""
from dataclasses import dataclass

from axlewatch.workorder_store import ClaimError, StoredPlan, WorkOrder, WorkOrderStore

from .contracts import DispatchRequest, DispatchResult


REASON_UNKNOWN_ORDER = "unknown-order"
REASON_WRONG_AXLE_SCOPE = "wrong-axle-scope"
REASON_STALE_SENSOR_REVISION = "stale-sensor-revision"
REASON_ORDER_ALREADY_CONSUMED = "order-already-consumed"
REASON_PLAN_NOT_FOUND = "plan-not-found"
REASON_PLAN_NOT_EXECUTABLE = "plan-not-executable"
REASON_PLAN_GENERATION_MISMATCH = "plan-generation-mismatch"
REASON_PLAN_SUPERSEDED = "plan-superseded"
REASON_WORK_ORDER_APPLIED = "work-order-applied"


@dataclass(frozen=True)
class DispatchVerdict:
    accepted: bool
    reason: str
    order: WorkOrder | None = None
    plan: StoredPlan | None = None


def evaluate_dispatch(
    store: WorkOrderStore,
    request: DispatchRequest,
) -> DispatchVerdict:
    """Validate a dispatch request against every version and scope obligation."""
    try:
        order = store.order(request.order_id)
    except ClaimError:
        return DispatchVerdict(False, REASON_UNKNOWN_ORDER)

    expected_target = request_target_from_request(request)
    if order.target != expected_target:
        return DispatchVerdict(False, REASON_WRONG_AXLE_SCOPE, order)

    if order.sensor_revision != request.installed_sensor_revision:
        return DispatchVerdict(False, REASON_STALE_SENSOR_REVISION, order)

    try:
        plan = store.plan(order.plan_id)
    except ClaimError:
        return DispatchVerdict(False, REASON_PLAN_NOT_FOUND, order)

    if not plan.active or plan.mode == "withheld":
        return DispatchVerdict(False, REASON_PLAN_NOT_EXECUTABLE, order, plan)

    if plan.generation != request.plan_generation:
        return DispatchVerdict(
            False, REASON_PLAN_GENERATION_MISMATCH, order, plan
        )

    current = store.current_executable_plan(order.section_id)
    if current is None or current.plan_id != plan.plan_id:
        return DispatchVerdict(False, REASON_PLAN_SUPERSEDED, order, plan)

    if order.status != "open":
        return DispatchVerdict(False, REASON_ORDER_ALREADY_CONSUMED, order, plan)

    return DispatchVerdict(True, REASON_WORK_ORDER_APPLIED, order, plan)


def dispatch_workorder(
    store: WorkOrderStore,
    request: DispatchRequest,
) -> DispatchResult:
    """Execute the gated current-plan path and record a persistent receipt."""
    verdict = evaluate_dispatch(store, request)
    if not verdict.accepted:
        return DispatchResult(False, verdict.reason, request.order_id)
    try:
        receipt = store.consume(
            request.order_id,
            request.train_id,
            request.axle_id,
        )
    except ClaimError as exc:
        # A concurrent duplicate can lose the race inside the consume
        # transaction; normalise it to the stable repeat-execution reason.
        if "already consumed" in str(exc):
            return DispatchResult(
                False, REASON_ORDER_ALREADY_CONSUMED, request.order_id
            )
        return DispatchResult(False, str(exc), request.order_id)
    return DispatchResult(
        True, REASON_WORK_ORDER_APPLIED, request.order_id, receipt
    )


def dispatch_preview(
    store: WorkOrderStore,
    request: DispatchRequest,
) -> dict[str, object]:
    verdict = evaluate_dispatch(store, request)
    order = verdict.order
    return {
        "valid": verdict.accepted,
        "reason": "preview-ready" if verdict.accepted else verdict.reason,
        "target": order.target if order is not None else None,
        "kind": order.kind if order is not None else None,
        "speed_limit": order.speed_limit if order is not None else None,
        "order_status": order.status if order is not None else None,
    }


def rejection_message(reason: str) -> str:
    messages = {
        REASON_UNKNOWN_ORDER: "No work order exists for this dispatch request.",
        REASON_WRONG_AXLE_SCOPE: "The request targets a different train or axle than the order.",
        REASON_STALE_SENSOR_REVISION: "The field sensor revision does not match the revision bound to the work order.",
        REASON_ORDER_ALREADY_CONSUMED: "The work order has already reached signal control.",
        REASON_PLAN_NOT_FOUND: "The plan bound to this work order cannot be read.",
        REASON_PLAN_NOT_EXECUTABLE: "The bound plan is withheld or inactive and cannot drive signals.",
        REASON_PLAN_GENERATION_MISMATCH: "The request plan generation does not match the generation bound to the order.",
        REASON_PLAN_SUPERSEDED: "The bound plan was replaced by a newer plan and is historical only.",
        REASON_WORK_ORDER_APPLIED: "The restriction is active at the requested axle.",
    }
    return messages.get(reason, "The work order is not available for dispatch.")


def request_target(request: DispatchRequest) -> str:
    return request_target_from_request(request)


def request_target_from_request(request: DispatchRequest) -> str:
    return f"{request.train_id}/{request.axle_id}"


def dispatch_counts(results) -> dict[str, object]:
    accepted = sum(1 for result in results if result.accepted)
    reasons: dict[str, int] = {}
    for result in results:
        reasons[result.reason] = reasons.get(result.reason, 0) + 1
    return {
        "total": len(results),
        "accepted": accepted,
        "rejected": len(results) - accepted,
        "reasons": dict(sorted(reasons.items())),
    }


def restriction_label(store: WorkOrderStore, order_id: str) -> str:
    order = store.order(order_id)
    if order.speed_limit is None:
        return f"{order.kind}:{order.target}"
    return f"{order.kind}:{order.target}:{order.speed_limit}km/h"


def valid_speed_limit(value: int | None) -> bool:
    return value is None or 20 <= int(value) <= 160


def receipt_order_ids(results) -> tuple[str, ...]:
    return tuple(result.order_id for result in results if result.accepted)


def describe_result(result) -> dict[str, object]:
    return {
        "accepted": result.accepted,
        "reason": result.reason,
        "order_id": result.order_id,
        "message": rejection_message(result.reason),
    }
