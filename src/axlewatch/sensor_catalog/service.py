"""Catalog validation and signal-equipment views."""
from collections.abc import Mapping

from .contracts import AxleCatalog, AxleSensor, CatalogError


def sensor_map(catalog: AxleCatalog) -> dict[str, int]:
    return {
        sensor.target: sensor.sensor_revision for sensor in catalog.sensors()
    }


def catalog_summary(catalog: AxleCatalog) -> dict[str, object]:
    counts: dict[str, int] = {}
    for sensor in catalog.sensors():
        counts[sensor.train_id] = counts.get(sensor.train_id, 0) + 1
    return {
        "catalog_revision": catalog.revision,
        "target_count": len(catalog.targets),
        "train_count": len(counts),
        "targets": list(catalog.targets),
        "digest": catalog.digest(),
    }


def validate_sensor_revisions(
    catalog: AxleCatalog,
    observed: Mapping[str, int],
) -> tuple[str, ...]:
    problems = []
    for target in catalog.targets:
        if target not in observed:
            problems.append(f"missing-sensor:{target}")
        elif not catalog.accepts(target, int(observed[target])):
            problems.append(f"stale-sensor:{target}")
    return tuple(problems)


def catalog_payload(catalog: AxleCatalog) -> dict[str, object]:
    return {
        **catalog.payload(),
        "summary": catalog_summary(catalog),
        "complete": bool(catalog.targets),
    }


def targets_for_revision(
    catalog: AxleCatalog,
    sensor_revision: int,
) -> tuple[str, ...]:
    return tuple(
        sensor.target
        for sensor in catalog.sensors()
        if sensor.sensor_revision == sensor_revision
    )


def build_catalog(values: Mapping[str, int], revision: int = 1) -> AxleCatalog:
    if not values:
        raise CatalogError("at least one axle sensor is required")
    return AxleCatalog.from_mapping(values, revision=revision)


def target_parts(target: str) -> tuple[str, str]:
    try:
        train_id, axle_id = target.split("/", 1)
    except ValueError as exc:
        raise CatalogError("axle target must contain one slash") from exc
    if not train_id or not axle_id:
        raise CatalogError("axle target is incomplete")
    return train_id, axle_id


def sensors_for_train(catalog: AxleCatalog, train_id: str) -> tuple[AxleSensor, ...]:
    return tuple(
        sensor for sensor in catalog.sensors() if sensor.train_id == train_id
    )
