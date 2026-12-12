"""Persistence contracts for railway safety orders."""
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Mapping


class ClaimError(ValueError):
    """A work order cannot be consumed by the traffic controller."""


@dataclass(frozen=True)
class StoredPlan:
    plan_id: str
    section_id: str
    mode: str
    active: bool
    diagnosis_digest: str
    rule_version: int
    generation: int
    payload: dict[str, Any]

    def view(self) -> dict[str, Any]:
        return {
            **self.payload,
            "plan_id": self.plan_id,
            "section_id": self.section_id,
            "generation": self.generation,
        }


@dataclass(frozen=True)
class WorkOrder:
    order_id: str
    plan_id: str
    section_id: str
    target: str
    kind: str
    speed_limit: int | None
    sensor_revision: int
    status: str
    sequence: int

    def payload(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "plan_id": self.plan_id,
            "section_id": self.section_id,
            "target": self.target,
            "kind": self.kind,
            "speed_limit": self.speed_limit,
            "sensor_revision": self.sensor_revision,
            "status": self.status,
            "sequence": self.sequence,
        }


@dataclass(frozen=True)
class ClaimReceipt:
    receipt_id: str
    order_id: str
    plan_id: str
    train_id: str
    axle_id: str
    installed_sensor_revision: int
    plan_generation: int

    def payload(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "order_id": self.order_id,
            "plan_id": self.plan_id,
            "train_id": self.train_id,
            "axle_id": self.axle_id,
            "installed_sensor_revision": self.installed_sensor_revision,
            "plan_generation": self.plan_generation,
        }


def plan_identity(section_id: str, diagnosis_digest: str, payload: Mapping[str, Any]) -> str:
    material = json.dumps(
        {
            "section_id": section_id,
            "diagnosis_digest": diagnosis_digest,
            "payload": payload,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def workorder_identity(
    plan_id: str,
    target: str,
    kind: str,
    speed_limit: int | None,
    sensor_revision: int,
) -> str:
    material = "\0".join((
        plan_id,
        target,
        kind,
        str(speed_limit),
        str(sensor_revision),
    ))
    return sha256(material.encode("utf-8")).hexdigest()
