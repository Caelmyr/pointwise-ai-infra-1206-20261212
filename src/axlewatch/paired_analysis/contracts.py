"""Diagnosis data shared by planning and work-order modules."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
from typing import Any


@dataclass(frozen=True)
class AnalysisPolicy:
    hot_threshold: Decimal
    drift_threshold: Decimal
    max_spread: Decimal
    minimum_samples: int = 2
    version: str = "axle-pair-v1"

    def __post_init__(self):
        if self.hot_threshold <= 0:
            raise ValueError("hot threshold must be positive")
        if self.drift_threshold <= 0 or self.max_spread < 0:
            raise ValueError("diagnosis thresholds are invalid")
        if self.minimum_samples < 1:
            raise ValueError("minimum sample count must be positive")

    def payload(self) -> dict[str, Any]:
        return {
            "hot_threshold": format(self.hot_threshold, "f"),
            "drift_threshold": format(self.drift_threshold, "f"),
            "max_spread": format(self.max_spread, "f"),
            "minimum_samples": self.minimum_samples,
            "version": self.version,
        }


@dataclass(frozen=True)
class AxleDiagnosis:
    target: str
    state: str
    primary_count: int
    retest_count: int
    primary_mean: Decimal | None
    retest_mean: Decimal | None
    residual: Decimal | None
    primary_span: Decimal | None
    retest_span: Decimal | None
    sensor_revision: int | None
    reason: str
    sample_keys: tuple[str, ...]

    def payload(self) -> dict[str, Any]:
        def number(value: Decimal | None) -> str | None:
            return None if value is None else format(value.normalize(), "f")

        return {
            "target": self.target,
            "state": self.state,
            "primary_count": self.primary_count,
            "retest_count": self.retest_count,
            "primary_mean": number(self.primary_mean),
            "retest_mean": number(self.retest_mean),
            "residual": number(self.residual),
            "primary_span": number(self.primary_span),
            "retest_span": number(self.retest_span),
            "sensor_revision": self.sensor_revision,
            "reason": self.reason,
            "sample_keys": list(self.sample_keys),
        }


@dataclass(frozen=True)
class DiagnosisReport:
    policy: AnalysisPolicy
    diagnoses: dict[str, AxleDiagnosis]
    isolated: tuple[dict[str, str], ...] = ()

    @property
    def targets(self) -> tuple[str, ...]:
        return tuple(sorted(self.diagnoses))

    @property
    def uncertain(self) -> tuple[str, ...]:
        return tuple(
            target for target in self.targets
            if self.diagnoses[target].state in {"insufficient-retest", "unstable-retest"}
        )

    @property
    def complete(self) -> bool:
        return bool(self.diagnoses) and not self.uncertain

    @property
    def actionable(self) -> tuple[str, ...]:
        return tuple(
            target for target in self.targets
            if self.diagnoses[target].state in {"sensor-drift", "bearing-hot"}
        )

    def payload(self) -> dict[str, Any]:
        return {
            "policy": self.policy.payload(),
            "diagnoses": {
                target: self.diagnoses[target].payload() for target in self.targets
            },
            "complete": self.complete,
            "uncertain": list(self.uncertain),
            "isolated": list(self.isolated),
        }

    def canonical_text(self) -> str:
        return json.dumps(
            self.payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )

    def digest(self) -> str:
        return sha256(self.canonical_text().encode("utf-8")).hexdigest()
