"""Compare primary and independent retest temperatures per axle."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
from typing import Iterable

from axlewatch.runlog_ingest import Measurement, current_measurements
from axlewatch.sensor_catalog import AxleCatalog

from .contracts import AnalysisPolicy, AxleDiagnosis, DiagnosisReport


def analyze_pairs(
    measurements: Iterable[Measurement],
    catalog: AxleCatalog,
    policy: AnalysisPolicy,
) -> DiagnosisReport:
    current = current_measurements(measurements)
    grouped: dict[str, dict[str, list[Measurement]]] = defaultdict(
        lambda: {"primary": [], "retest": []}
    )
    isolated: list[dict[str, str]] = []
    known_targets = set(catalog.targets)

    for item in current:
        if item.target not in known_targets:
            isolated.append({"key": item.key, "reason": "unregistered-axle"})
            continue
        if not item.valid:
            isolated.append({"key": item.key, "reason": item.reason or "masked"})
            continue
        if not catalog.accepts(item.target, item.sensor_revision):
            isolated.append({"key": item.key, "reason": "stale-sensor-revision"})
            continue
        grouped[item.target][item.source].append(item)

    diagnoses: dict[str, AxleDiagnosis] = {}
    for target in catalog.targets:
        primary = sorted(grouped[target]["primary"], key=lambda row: row.key)
        retest = sorted(grouped[target]["retest"], key=lambda row: row.key)
        sample_keys = tuple(row.key for row in (*primary, *retest))
        revisions = {
            row.sensor_revision for row in (*primary, *retest)
        }
        revision = next(iter(revisions)) if len(revisions) == 1 else None
        if len(primary) < policy.minimum_samples or len(retest) < policy.minimum_samples:
            diagnoses[target] = _unknown(
                target,
                "insufficient-retest",
                primary,
                retest,
                revision,
                sample_keys,
            )
            continue
        p_span = _spread(primary)
        r_span = _spread(retest)
        if p_span > policy.max_spread or r_span > policy.max_spread:
            diagnoses[target] = _partial(
                target,
                "unstable-retest",
                primary,
                retest,
                p_span,
                r_span,
                revision,
                sample_keys,
            )
            continue
        p_mean = _mean(primary)
        r_mean = _mean(retest)
        residual = p_mean - r_mean
        if r_mean > policy.hot_threshold:
            state = "bearing-hot"
            reason = "retest-above-hot-threshold"
        elif abs(residual) >= policy.drift_threshold:
            state = "sensor-drift"
            reason = "paired-residual-exceeds-threshold"
        else:
            state = "normal"
            reason = "paired-temperature-normal"
        diagnoses[target] = AxleDiagnosis(
            target,
            state,
            len(primary),
            len(retest),
            p_mean,
            r_mean,
            residual,
            p_span,
            r_span,
            revision,
            reason,
            sample_keys,
        )
    isolated.sort(key=lambda row: (row["reason"], row["key"]))
    return DiagnosisReport(policy, diagnoses, tuple(isolated))


def shift_measurements(
    measurements: Iterable[Measurement],
    amount: Decimal,
) -> tuple[Measurement, ...]:
    return tuple(
        Measurement(
            item.key,
            item.train_id,
            item.axle_id,
            item.source,
            item.value + amount,
            item.sensor_revision,
            item.evidence_revision,
            item.valid,
            item.reason,
        )
        for item in measurements
    )


def report_fingerprint(report: DiagnosisReport) -> str:
    states = "|".join(
        f"{target}:{report.diagnoses[target].state}" for target in report.targets
    )
    return sha256(states.encode("utf-8")).hexdigest()


def _spread(rows: list[Measurement]) -> Decimal:
    values = [row.value for row in rows]
    return max(values) - min(values)


def _mean(rows: list[Measurement]) -> Decimal:
    return sum((row.value for row in rows), Decimal(0)) / Decimal(len(rows))


def _unknown(
    target: str,
    state: str,
    primary: list[Measurement],
    retest: list[Measurement],
    revision: int | None,
    keys: tuple[str, ...],
) -> AxleDiagnosis:
    return AxleDiagnosis(
        target,
        state,
        len(primary),
        len(retest),
        None,
        None,
        None,
        _spread(primary) if primary else None,
        _spread(retest) if retest else None,
        revision,
        "requires-complete-retest-pair",
        keys,
    )


def _partial(
    target: str,
    state: str,
    primary: list[Measurement],
    retest: list[Measurement],
    p_span: Decimal,
    r_span: Decimal,
    revision: int | None,
    keys: tuple[str, ...],
) -> AxleDiagnosis:
    return AxleDiagnosis(
        target,
        state,
        len(primary),
        len(retest),
        _mean(primary),
        _mean(retest),
        _mean(primary) - _mean(retest),
        p_span,
        r_span,
        revision,
        "paired-spread-exceeds-threshold",
        keys,
    )
