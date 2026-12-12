"""Immutable axle sensor configuration."""
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Iterable, Mapping


class CatalogError(ValueError):
    """The axle equipment catalog is incomplete or inconsistent."""


@dataclass(frozen=True, order=True)
class AxleSensor:
    train_id: str
    axle_id: str
    sensor_revision: int

    @property
    def target(self) -> str:
        return f"{self.train_id}/{self.axle_id}"

    def payload(self) -> dict[str, Any]:
        return {
            "train_id": self.train_id,
            "axle_id": self.axle_id,
            "sensor_revision": self.sensor_revision,
        }


class AxleCatalog:
    def __init__(self, sensors: Iterable[AxleSensor], revision: int = 1):
        self.revision = int(revision)
        if self.revision < 1:
            raise CatalogError("catalog revision must be positive")
        self._items: dict[str, AxleSensor] = {}
        for sensor in sensors:
            if not sensor.train_id.strip() or not sensor.axle_id.strip():
                raise CatalogError("train and axle identifiers are required")
            if sensor.sensor_revision < 1:
                raise CatalogError("sensor revision must be positive")
            if sensor.target in self._items:
                raise CatalogError(f"duplicate axle target: {sensor.target}")
            self._items[sensor.target] = sensor
        if not self._items:
            raise CatalogError("axle catalog cannot be empty")

    @classmethod
    def from_mapping(
        cls,
        values: Mapping[str, int],
        revision: int = 1,
    ) -> "AxleCatalog":
        sensors = []
        for target, sensor_revision in values.items():
            try:
                train_id, axle_id = str(target).split("/", 1)
            except ValueError as exc:
                raise CatalogError(f"invalid axle target: {target}") from exc
            sensors.append(AxleSensor(train_id, axle_id, int(sensor_revision)))
        return cls(sensors, revision=revision)

    @property
    def targets(self) -> tuple[str, ...]:
        return tuple(sorted(self._items))

    def sensor(self, target: str) -> AxleSensor | None:
        return self._items.get(target)

    def accepts(self, target: str, sensor_revision: int) -> bool:
        sensor = self.sensor(target)
        return sensor is not None and sensor.sensor_revision == sensor_revision

    def require_targets(self, targets: Iterable[str]) -> None:
        missing = sorted(set(targets) - set(self._items))
        if missing:
            raise CatalogError("missing axle targets: " + ", ".join(missing))

    def sensors(self) -> tuple[AxleSensor, ...]:
        return tuple(self._items[target] for target in self.targets)

    def digest(self) -> str:
        text = "|".join(
            f"{sensor.target}@{sensor.sensor_revision}" for sensor in self.sensors()
        )
        return sha256(text.encode("utf-8")).hexdigest()

    def payload(self) -> dict[str, Any]:
        return {
            "revision": self.revision,
            "digest": self.digest(),
            "sensors": [sensor.payload() for sensor in self.sensors()],
        }
