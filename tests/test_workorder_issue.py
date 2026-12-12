from decimal import Decimal
import unittest

from axlewatch.paired_analysis import AnalysisPolicy, analyze_pairs
from axlewatch.response_policy import plan_complete_response
from axlewatch.runlog_ingest import Measurement
from axlewatch.sensor_catalog import AxleCatalog
from axlewatch.workorder_issue import IssueError, issue_response, orders_for_plan
from axlewatch.workorder_store import WorkOrderStore


CATALOG = AxleCatalog.from_mapping({"K27/ax1": 4, "K41/ax2": 4, "K58/ax3": 4})


def measurement(key, target, source, value):
    train, axle = target.split("/")
    return Measurement(key, train, axle, source, Decimal(value), 4)


def complete_plan(active=True):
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
    if active:
        data.extend([
            measurement("r5", "K58/ax3", "retest", "81"),
            measurement("r6", "K58/ax3", "retest", "81"),
        ])
    report = analyze_pairs(
        data, CATALOG, AnalysisPolicy(Decimal("85"), Decimal("5"), Decimal("1"))
    )
    return plan_complete_response(report, 1)


class TestWorkorderIssue(unittest.TestCase):
    def test_complete_plan_issues_three_orders(self):
        with WorkOrderStore() as store:
            result = issue_response(store, "section-a", complete_plan(), CATALOG)
            self.assertEqual(result.issued, 3)
            self.assertEqual(len(result.orders), 3)

    def test_withheld_plan_issues_no_orders(self):
        with WorkOrderStore() as store:
            result = issue_response(store, "section-a", complete_plan(False), CATALOG)
            self.assertEqual(result.issued, 0)
            self.assertEqual(result.orders, ())

    def test_orders_bind_current_sensor_revision(self):
        with WorkOrderStore() as store:
            result = issue_response(store, "section-a", complete_plan(), CATALOG)
            self.assertTrue(all(order.sensor_revision == 4 for order in result.orders))

    def test_reissuing_same_plan_is_idempotent(self):
        with WorkOrderStore() as store:
            first = issue_response(store, "section-a", complete_plan(), CATALOG)
            second = issue_response(store, "section-a", complete_plan(), CATALOG)
            self.assertEqual(first.plan.plan_id, second.plan.plan_id)
            self.assertEqual(len(store.orders()), 3)

    def test_unknown_action_target_is_rejected(self):
        plan = complete_plan()
        unknown = type(plan)(
            plan.mode,
            plan.active,
            (type(plan.actions[0])("K99/ax9", "calibration", None, "missing"),),
            plan.blind,
            plan.diagnosis_digest,
            plan.policy_version,
            plan.rule_version,
        )
        with WorkOrderStore() as store:
            with self.assertRaises(IssueError):
                issue_response(store, "section-a", unknown, CATALOG)

    def test_orders_for_plan_requires_known_plan(self):
        with WorkOrderStore() as store:
            with self.assertRaises(Exception):
                orders_for_plan(store, "missing")
