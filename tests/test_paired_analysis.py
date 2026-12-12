from decimal import Decimal
import unittest

from axlewatch.paired_analysis import AnalysisPolicy, analyze_pairs, shift_measurements
from axlewatch.runlog_ingest import Measurement
from axlewatch.sensor_catalog import AxleCatalog


CATALOG = AxleCatalog.from_mapping({"K27/ax1": 4, "K41/ax2": 4, "K58/ax3": 4})
POLICY = AnalysisPolicy(Decimal("85"), Decimal("5"), Decimal("1"))


def reading(key, target, source, value, revision=4, valid=True):
    train_id, axle_id = target.split("/")
    return Measurement(
        key, train_id, axle_id, source, Decimal(value), revision, 1, valid
    )


def rows(k58_retest=True):
    values = [
        reading("p1", "K27/ax1", "primary", "86"),
        reading("p2", "K27/ax1", "primary", "87"),
        reading("r1", "K27/ax1", "retest", "78"),
        reading("r2", "K27/ax1", "retest", "78"),
        reading("p3", "K41/ax2", "primary", "93"),
        reading("p4", "K41/ax2", "primary", "94"),
        reading("r3", "K41/ax2", "retest", "93"),
        reading("r4", "K41/ax2", "retest", "94"),
        reading("p5", "K58/ax3", "primary", "91"),
        reading("p6", "K58/ax3", "primary", "92"),
    ]
    if k58_retest:
        values.extend([
            reading("r5", "K58/ax3", "retest", "81"),
            reading("r6", "K58/ax3", "retest", "81"),
        ])
    return values


class TestPairedAnalysis(unittest.TestCase):
    def test_primary_high_retest_low_is_sensor_drift(self):
        report = analyze_pairs(rows(), CATALOG, POLICY)
        self.assertEqual(report.diagnoses["K27/ax1"].state, "sensor-drift")
        self.assertEqual(report.diagnoses["K27/ax1"].residual, Decimal("8.5"))

    def test_agreeing_high_pair_is_bearing_hot(self):
        report = analyze_pairs(rows(), CATALOG, POLICY)
        self.assertEqual(report.diagnoses["K41/ax2"].state, "bearing-hot")

    def test_missing_retest_is_uncertain(self):
        report = analyze_pairs(rows(False), CATALOG, POLICY)
        self.assertFalse(report.complete)
        self.assertEqual(report.uncertain, ("K58/ax3",))

    def test_large_primary_span_is_unstable(self):
        data = rows()
        data[0] = reading("p1", "K27/ax1", "primary", "80")
        report = analyze_pairs(data, CATALOG, POLICY)
        self.assertEqual(report.diagnoses["K27/ax1"].state, "unstable-retest")

    def test_common_shift_keeps_paired_residual(self):
        base = analyze_pairs(rows(), CATALOG, POLICY)
        moved = analyze_pairs(shift_measurements(rows(), Decimal("8")), CATALOG, POLICY)
        self.assertEqual(
            base.diagnoses["K27/ax1"].residual,
            moved.diagnoses["K27/ax1"].residual,
        )

    def test_common_shift_can_change_absolute_safety_state(self):
        moved = analyze_pairs(shift_measurements(rows(), Decimal("8")), CATALOG, POLICY)
        self.assertEqual(moved.diagnoses["K27/ax1"].state, "bearing-hot")

    def test_stale_sensor_revision_is_isolated(self):
        data = rows()
        data[0] = reading("p1", "K27/ax1", "primary", "86", revision=3)
        report = analyze_pairs(data, CATALOG, POLICY)
        self.assertIn("stale-sensor-revision", {item["reason"] for item in report.isolated})

    def test_unregistered_axle_is_isolated(self):
        data = rows() + [reading("x", "K99/ax9", "primary", "70")]
        report = analyze_pairs(data, CATALOG, POLICY)
        self.assertIn("unregistered-axle", {item["reason"] for item in report.isolated})

    def test_complete_report_digest_is_stable(self):
        left = analyze_pairs(rows(), CATALOG, POLICY)
        right = analyze_pairs(tuple(reversed(rows())), CATALOG, POLICY)
        self.assertEqual(left.digest(), right.digest())
