"""Normalize a run-log without relying on arrival order."""
from collections.abc import Iterable, Mapping
from typing import Any

from .contracts import IntakeBatch, Measurement, RunlogError


def normalize_runlog(
    rows: Iterable[Mapping[str, Any] | Measurement],
    existing: Iterable[Measurement] = (),
) -> IntakeBatch:
    accepted: dict[tuple[str, int], Measurement] = {
        item.identity(): item for item in existing
    }
    inserted: dict[tuple[str, int], Measurement] = {}
    replayed: dict[tuple[str, int], Measurement] = {}
    rejected: list[dict[str, str]] = []

    for raw in rows:
        try:
            item = raw if isinstance(raw, Measurement) else Measurement.parse(dict(raw))
        except RunlogError as exc:
            rejected.append({"key": "-", "reason": str(exc)})
            continue
        identity = item.identity()
        prior = accepted.get(identity)
        if prior is None:
            accepted[identity] = item
            inserted[identity] = item
        elif prior.canonical_text() == item.canonical_text():
            replayed[identity] = item
        else:
            raise RunlogError(
                f"conflicting evidence for {item.key!r} revision {item.evidence_revision}"
            )

    rejected.sort(key=lambda row: (row["reason"], row["key"]))
    return IntakeBatch(
        measurements=tuple(sorted(accepted.values(), key=measurement_order)),
        inserted=tuple(sorted(inserted.values(), key=measurement_order)),
        replayed=tuple(sorted(replayed.values(), key=measurement_order)),
        rejected=tuple(rejected),
    )


def current_measurements(rows: Iterable[Measurement]) -> tuple[Measurement, ...]:
    latest: dict[str, Measurement] = {}
    for item in rows:
        prior = latest.get(item.key)
        if prior is None or item.evidence_revision > prior.evidence_revision:
            latest[item.key] = item
    return tuple(sorted(latest.values(), key=measurement_order))


def measurements_by_target(rows: Iterable[Measurement]) -> dict[str, tuple[Measurement, ...]]:
    grouped: dict[str, list[Measurement]] = {}
    for item in current_measurements(rows):
        grouped.setdefault(item.target, []).append(item)
    return {
        target: tuple(sorted(items, key=measurement_order))
        for target, items in sorted(grouped.items())
    }


def measurement_order(item: Measurement) -> tuple[str, str, str, str, int]:
    return (
        item.train_id,
        item.axle_id,
        item.source,
        item.key,
        item.evidence_revision,
    )
