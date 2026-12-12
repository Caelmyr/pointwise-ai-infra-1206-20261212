"""Requests and receipts for automatic railway restrictions."""
from dataclasses import dataclass
from typing import Any

from axlewatch.workorder_store import ClaimReceipt


@dataclass(frozen=True)
class DispatchRequest:
    order_id: str
    train_id: str
    axle_id: str
    installed_sensor_revision: int
    plan_generation: int

    def __post_init__(self):
        if not self.order_id.strip() or not self.train_id.strip() or not self.axle_id.strip():
            raise ValueError("order, train, and axle identifiers are required")
        if self.installed_sensor_revision < 1 or self.plan_generation < 0:
            raise ValueError("sensor revision and plan generation are invalid")

    @classmethod
    def parse(cls, payload: dict[str, Any]) -> "DispatchRequest":
        return cls(
            str(payload["order_id"]),
            str(payload["train_id"]),
            str(payload["axle_id"]),
            int(payload["installed_sensor_revision"]),
            int(payload.get("plan_generation", 0)),
        )


@dataclass(frozen=True)
class DispatchResult:
    accepted: bool
    reason: str
    order_id: str
    receipt: ClaimReceipt | None = None

    def payload(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "reason": self.reason,
            "order_id": self.order_id,
            "receipt": None if self.receipt is None else self.receipt.payload(),
        }
