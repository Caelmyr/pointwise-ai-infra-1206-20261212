from decimal import Decimal
import unittest

from axlewatch.paired_analysis import AnalysisPolicy, analyze_pairs
from axlewatch.response_policy import plan_complete_response
from axlewatch.runlog_ingest import Measurement
from axlewatch.sensor_catalog import AxleCatalog


CATALOG = AxleCatalog.from_mapping({"K27/ax1": 4, "K41/ax2": 4, "K58/ax3": 4})
POLICY = AnalysisPolicy(Decimal("85"), Decimal("5"), Decimal("1"))


def measurement(key, target, source, value):
    train, axle = target.split("/")
    return Measurement(key, train, axle, source, Decimal(value), 4)


def report(complete=True):
    data = [
        measurement("p1", "K27/ax1", "primary", "86"),
        measurement("p2", "K27/ax1", "primary", "87"),
        measurement("r1", "K27/ax1", "retest", "78"),
        measurement("r2", "K27/ax1", "retest", "78"),
        measurement("p3", "K41/ax2", "primary", "93"),
        measurement("p4", "K41/ax2", "primary", "94"),
        measurement("r3", "K41/ax2", "retest", "93"),
        measurement("r4", "K41/ax2", "retest", "94"),
        measurement("p5", "K58/ax3", "primary", "91"),
        measurement("p6", "K58/ax3", "primary", "92"),
    ]
    if complete:
        data.extend([
            measurement("r5", "K58/ax3", "retest", "81"),
            measurement("r6", "K58/ax3", "retest", "81"),
        ])
    return analyze_pairs(data, CATALOG, POLICY)


class TestResponsePolicy(unittest.TestCase):
    def test_complete_report_is_active(self):
        plan = plan_complete_response(report(True), 2)
        self.assertTrue(plan.active)
        self.assertEqual(plan.mode, "complete")

    def test_incomplete_report_is_withheld(self):
        plan = plan_complete_response(report(False), 2)
        self.assertFalse(plan.active)
        self.assertEqual(plan.blind, ("K58/ax3",))

    def test_hot_axle_requests_sixty(self):
        plan = plan_complete_response(report(True), 1)
        hot = next(action for action in plan.actions if action.target == "K41/ax2")
        self.assertEqual((hot.kind, hot.speed_limit), ("axle-speed-limit", 60))

    def test_drift_axle_requests_calibration(self):
        plan = plan_complete_response(report(True), 1)
        drift = next(action for action in plan.actions if action.target == "K27/ax1")
        self.assertEqual(drift.kind, "calibration")

    def test_withheld_plan_has_no_actions(self):
        plan = plan_complete_response(report(False), 1)
        self.assertEqual(plan.actions, ())

    def test_rule_version_is_bound(self):
        plan = plan_complete_response(report(True), 8)
        self.assertEqual(plan.rule_version, 8)
