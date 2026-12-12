"""Apply a work order to the requested train and axle."""
from axlewatch.workorder_store import ClaimError, WorkOrderStore

from .contracts import DispatchRequest, DispatchResult


def dispatch_workorder(
    store: WorkOrderStore,
    request: DispatchRequest,
) -> DispatchResult:
    """Execute the current complete-plan path.

    Target identity and one-time consumption are enforced here. Deployment
    compatibility fields are carried by the request and stored order but the
    current baseline does not compare them before signal action.
    """
    try:
        order = store.order(request.order_id)
    except ClaimError:
        return DispatchResult(False, "unknown-order", request.order_id)
    expected = f"{request.train_id}/{request.axle_id}"
    if order.target != expected:
        return DispatchResult(False, "wrong-axle-scope", request.order_id)
    if order.status != "open":
        return DispatchResult(False, "order-already-consumed", request.order_id)
    try:
        receipt = store.consume(
            request.order_id,
            request.train_id,
            request.axle_id,
        )
    except ClaimError as exc:
        return DispatchResult(False, str(exc), request.order_id)
    return DispatchResult(True, "work-order-applied", request.order_id, receipt)


def dispatch_preview(
    store: WorkOrderStore,
    request: DispatchRequest,
) -> dict[str, object]:
    try:
        order = store.order(request.order_id)
    except ClaimError:
        return {"valid": False, "reason": "unknown-order"}
    target = f"{request.train_id}/{request.axle_id}"
    valid = order.status == "open" and order.target == target
    return {
        "valid": valid,
        "reason": "preview-ready" if valid else "scope-or-status-mismatch",
        "target": order.target,
        "kind": order.kind,
        "speed_limit": order.speed_limit,
    }


def rejection_message(reason: str) -> str:
    messages = {
        "unknown-order": "No work order exists for this dispatch request.",
        "wrong-axle-scope": "The request targets a different train or axle.",
        "order-already-consumed": "The work order has already reached signal control.",
        "work-order-applied": "The restriction is active at the requested axle.",
    }
    return messages.get(reason, "The work order is not available for dispatch.")


def request_target(request: DispatchRequest) -> str:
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
