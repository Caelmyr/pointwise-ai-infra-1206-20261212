"""Work-order plans derived from axle diagnoses."""
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any


@dataclass(frozen=True)
class PlanAction:
    target: str
    kind: str
    speed_limit: int | None
    reason: str

    def payload(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "kind": self.kind,
            "speed_limit": self.speed_limit,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ResponsePlan:
    mode: str
    active: bool
    actions: tuple[PlanAction, ...]
    blind: tuple[str, ...]
    diagnosis_digest: str
    policy_version: str
    rule_version: int
    section_limit: int | None = None
    strategy: str = "complete"

    def payload(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "active": self.active,
            "actions": [action.payload() for action in self.actions],
            "blind": list(self.blind),
            "diagnosis_digest": self.diagnosis_digest,
            "policy_version": self.policy_version,
            "rule_version": self.rule_version,
            "section_limit": self.section_limit,
            "strategy": self.strategy,
        }

    def digest(self) -> str:
        text = json.dumps(
            self.payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return sha256(text.encode("utf-8")).hexdigest()
