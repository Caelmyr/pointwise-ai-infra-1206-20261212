"""Results from issuing a safety plan."""
from dataclasses import dataclass
from typing import Any

from axlewatch.workorder_store import StoredPlan, WorkOrder


class IssueError(ValueError):
    """A work-order plan is inconsistent with the equipment catalog."""


@dataclass(frozen=True)
class IssueResult:
    issued: int
    plan: StoredPlan
    orders: tuple[WorkOrder, ...]

    def payload(self) -> dict[str, Any]:
        return {
            "issued": self.issued,
            "plan": self.plan.view(),
            "orders": [order.payload() for order in self.orders],
        }
