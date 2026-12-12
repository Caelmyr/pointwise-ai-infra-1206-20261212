"""Persist a plan and the work orders it actually authorizes."""
from axlewatch.response_policy import ResponsePlan
from axlewatch.sensor_catalog import AxleCatalog, CatalogError
from axlewatch.workorder_store import (
    StoredPlan,
    WorkOrder,
    WorkOrderStore,
    workorder_identity,
)

from .contracts import IssueError, IssueResult


def issue_response(
    store: WorkOrderStore,
    section_id: str,
    plan: ResponsePlan,
    catalog: AxleCatalog,
) -> IssueResult:
    if not section_id.strip():
        raise IssueError("section id is required")
    targets = {action.target for action in plan.actions}
    try:
        catalog.require_targets(targets)
    except CatalogError as exc:
        raise IssueError(str(exc)) from exc
    stored_plan = store.insert_plan(section_id, plan.payload())
    if not stored_plan.active or stored_plan.mode == "withheld":
        return IssueResult(0, stored_plan, ())

    issued = []
    for action in plan.actions:
        sensor = catalog.sensor(action.target)
        if sensor is None:
            raise IssueError(f"action target is not registered: {action.target}")
        order_id = workorder_identity(
            stored_plan.plan_id,
            action.target,
            action.kind,
            action.speed_limit,
            sensor.sensor_revision,
        )
        draft = WorkOrder(
            order_id=order_id,
            plan_id=stored_plan.plan_id,
            section_id=section_id,
            target=action.target,
            kind=action.kind,
            speed_limit=action.speed_limit,
            sensor_revision=sensor.sensor_revision,
            status="open",
            sequence=0,
        )
        issued.append(store.insert_order(draft))
    return IssueResult(len(issued), stored_plan, tuple(issued))


def orders_for_plan(store: WorkOrderStore, plan_id: str) -> tuple[WorkOrder, ...]:
    store.plan(plan_id)
    return store.orders(plan_id)


def order_index(orders: tuple[WorkOrder, ...]) -> dict[str, WorkOrder]:
    return {order.target: order for order in orders}


def issue_summary(result: IssueResult) -> dict[str, object]:
    kinds: dict[str, int] = {}
    for order in result.orders:
        kinds[order.kind] = kinds.get(order.kind, 0) + 1
    return {
        "issued": result.issued,
        "plan_id": result.plan.plan_id,
        "generation": result.plan.generation,
        "kinds": dict(sorted(kinds.items())),
        "targets": [order.target for order in result.orders],
    }


def available_orders(store: WorkOrderStore, plan_id: str) -> tuple[WorkOrder, ...]:
    return tuple(order for order in store.orders(plan_id) if order.status == "open")


def orders_by_kind(orders: tuple[WorkOrder, ...]) -> dict[str, tuple[WorkOrder, ...]]:
    grouped: dict[str, list[WorkOrder]] = {}
    for order in orders:
        grouped.setdefault(order.kind, []).append(order)
    return {
        kind: tuple(items) for kind, items in sorted(grouped.items())
    }


def validate_issue_catalog(
    orders: tuple[WorkOrder, ...],
    catalog: AxleCatalog,
) -> tuple[str, ...]:
    problems = []
    for order in orders:
        if catalog.sensor(order.target) is None:
            problems.append(f"unregistered-target:{order.target}")
        elif not catalog.accepts(order.target, order.sensor_revision):
            problems.append(f"stale-sensor:{order.target}")
    return tuple(problems)


def plan_targets(result: IssueResult) -> tuple[str, ...]:
    return tuple(order.target for order in result.orders)


def open_order_count(store: WorkOrderStore, plan_id: str) -> int:
    return sum(1 for order in store.orders(plan_id) if order.status == "open")


def claimable_targets(store: WorkOrderStore, plan_id: str) -> tuple[str, ...]:
    return tuple(order.target for order in available_orders(store, plan_id))


def orders_for_target(
    store: WorkOrderStore,
    target: str,
) -> tuple[WorkOrder, ...]:
    return tuple(order for order in store.orders() if order.target == target)
