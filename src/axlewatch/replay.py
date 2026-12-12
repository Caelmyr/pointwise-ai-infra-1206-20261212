"""Replay probes for paired axle-temperature diagnosis."""
from decimal import Decimal
import random

from .paired_analysis import AnalysisPolicy, analyze_pairs, shift_measurements
from .runlog_ingest import Measurement
from .sensor_catalog import AxleCatalog
from .workbench import DEFAULT_SENSORS


def measurement_fixture(seed: int = 11) -> tuple[Measurement, ...]:
    rng = random.Random(seed)
    rows = []
    for target, primary_base, retest_base in (
        ("K27/ax1", 86, 78),
        ("K41/ax2", 93, 93),
        ("K58/ax3", 91, 81),
    ):
        train_id, axle_id = target.split("/")
        for source, base in (("primary", primary_base), ("retest", retest_base)):
            for index in range(2):
                jitter = Decimal(str(rng.choice((-0.5, 0.5))))
                rows.append(Measurement(
                    f"{target}-{source}-{index}",
                    train_id,
                    axle_id,
                    source,
                    Decimal(base) + jitter,
                    4,
                ))
    return tuple(rows)


def replay_probe(seed: int = 11, turns: int = 16) -> dict[str, object]:
    catalog = AxleCatalog.from_mapping(DEFAULT_SENSORS)
    policy = AnalysisPolicy(Decimal("85"), Decimal("5"), Decimal("1"))
    rows = measurement_fixture(seed)
    base = analyze_pairs(rows, catalog, policy)
    rng = random.Random(seed + turns)
    shuffled = list(rows)
    for index in range(len(shuffled) - 1, 0, -1):
        swap = rng.randrange(index + 1)
        shuffled[index], shuffled[swap] = shuffled[swap], shuffled[index]
    reordered = analyze_pairs((*shuffled, *rows), catalog, policy)
    shifted = analyze_pairs(shift_measurements(rows, Decimal("10")), catalog, policy)
    residual_equal = all(
        base.diagnoses[target].residual == shifted.diagnoses[target].residual
        for target in base.targets
    )
    return {
        "seed": seed,
        "record_count": len(rows),
        "reorder_equal": base.payload() == reordered.payload(),
        "residual_shift_equal": residual_equal,
        "states": {
            target: base.diagnoses[target].state for target in base.targets
        },
        "all_checks": (
            base.payload() == reordered.payload()
            and residual_equal
            and base.complete
        ),
    }
