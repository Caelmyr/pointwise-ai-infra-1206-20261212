import unittest

from axlewatch.runlog_ingest import (
    Measurement,
    RunlogError,
    current_measurements,
    normalize_runlog,
    parse_temperature,
)


def row(key, source="primary", value="86", evidence=1, **extra):
    return {
        "key": key,
        "train_id": "K27",
        "axle_id": "ax1",
        "source": source,
        "value": value,
        "sensor_revision": 4,
        "evidence_revision": evidence,
        **extra,
    }


class TestRunlogIngest(unittest.TestCase):
    def test_fullwidth_temperature_and_unit(self):
        self.assertEqual(parse_temperature("８６．５ ℃"), parse_temperature("86.5"))

    def test_missing_temperature_is_not_zero(self):
        with self.assertRaises(RunlogError):
            parse_temperature("未知")

    def test_source_is_restricted(self):
        with self.assertRaises(RunlogError):
            Measurement.parse({**row("x"), "source": "driver"})

    def test_masked_reading_remains_visible(self):
        batch = normalize_runlog([row("m", valid=False)])
        self.assertFalse(batch.measurements[0].valid)
        self.assertEqual(batch.measurements[0].reason, "masked")

    def test_exact_replay_is_idempotent(self):
        first = normalize_runlog([row("a", value="86")])
        second = normalize_runlog([row("a", value="86.0")], first.measurements)
        self.assertEqual(first.digest, second.digest)
        self.assertEqual(len(second.replayed), 1)

    def test_same_revision_conflict_is_rejected(self):
        with self.assertRaises(RunlogError):
            normalize_runlog([row("a", value="86"), row("a", value="87")])

    def test_new_evidence_revision_replaces_old(self):
        rows = [
            Measurement("a", "K27", "ax1", "retest", parse_temperature("89"), 4, 1),
            Measurement("a", "K27", "ax1", "retest", parse_temperature("81"), 4, 2),
        ]
        selected = current_measurements(rows)
        self.assertEqual(str(selected[0].value), "81")
