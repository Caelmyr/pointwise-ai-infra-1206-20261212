"""Run-log records and exact temperature parsing."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from typing import Any, Iterable


MISSING = {"", "-", "na", "n/a", "null", "none", "未知", "缺测"}
SOURCES = {"primary", "retest"}
WIDE_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


class RunlogError(ValueError):
    """A run-log batch cannot be accepted coherently."""


def parse_temperature(raw: Any) -> Decimal:
    if raw is None or isinstance(raw, bool):
        raise RunlogError("axle temperature is required")
    text = str(raw).strip().translate(WIDE_DIGITS).replace("．", ".").lower()
    if text in MISSING:
        raise RunlogError("missing axle temperature")
    text = re.sub(r"\s*(?:°?c|℃|摄氏度)\s*$", "", text)
    text = text.replace(",", "")
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise RunlogError("axle temperature is not decimal") from exc
    if not value.is_finite():
        raise RunlogError("axle temperature must be finite")
    return value


@dataclass(frozen=True)
class Measurement:
    key: str
    train_id: str
    axle_id: str
    source: str
    value: Decimal
    sensor_revision: int
    evidence_revision: int = 1
    valid: bool = True
    reason: str = ""

    @property
    def target(self) -> str:
        return f"{self.train_id}/{self.axle_id}"

    @classmethod
    def parse(cls, row: dict[str, Any]) -> "Measurement":
        if not isinstance(row, dict):
            raise RunlogError("measurement must be an object")
        key = str(row.get("key", "")).strip()
        train_id = str(row.get("train_id", "")).strip()
        axle_id = str(row.get("axle_id", "")).strip()
        source = str(row.get("source", "")).strip().lower()
        if not key or not train_id or not axle_id:
            raise RunlogError("key, train_id, and axle_id are required")
        if source not in SOURCES:
            raise RunlogError(f"unsupported temperature source: {source}")
        try:
            revision = int(row["sensor_revision"])
            evidence = int(row.get("evidence_revision", 1))
        except (KeyError, TypeError, ValueError) as exc:
            raise RunlogError("sensor and evidence revisions must be integers") from exc
        if revision < 1 or evidence < 1:
            raise RunlogError("revision values must be positive")
        valid = row.get("valid", True) is not False
        reason = "" if valid else str(row.get("reason") or "masked")
        return cls(
            key,
            train_id,
            axle_id,
            source,
            parse_temperature(row.get("value")),
            revision,
            evidence,
            valid,
            reason,
        )

    def identity(self) -> tuple[str, int]:
        return self.key, self.evidence_revision

    def payload(self) -> dict[str, Any]:
        value = self.value.normalize()
        return {
            "key": self.key,
            "train_id": self.train_id,
            "axle_id": self.axle_id,
            "source": self.source,
            "value": format(value, "f"),
            "sensor_revision": self.sensor_revision,
            "evidence_revision": self.evidence_revision,
            "valid": self.valid,
            "reason": self.reason,
        }

    def canonical_text(self) -> str:
        return json.dumps(self.payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class IntakeBatch:
    measurements: tuple[Measurement, ...]
    inserted: tuple[Measurement, ...]
    replayed: tuple[Measurement, ...]
    rejected: tuple[dict[str, str], ...]

    @property
    def digest(self) -> str:
        return canonical_digest(self.measurements)

    def payload(self) -> dict[str, Any]:
        return {
            "inserted": len(self.inserted),
            "replayed": len(self.replayed),
            "rejected": list(self.rejected),
            "digest": self.digest,
        }


def canonical_digest(rows: Iterable[Measurement]) -> str:
    body = "\n".join(sorted(row.canonical_text() for row in rows))
    return sha256(body.encode("utf-8")).hexdigest()
