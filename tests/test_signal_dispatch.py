from dataclasses import dataclass
import unittest

from axlewatch.signal_dispatch import DispatchRequest, dispatch_workorder
from axlewatch.workorder_store import ClaimError, WorkOrder, WorkOrderStore, workorder_identity


def plan_payload():
    return {
        "mode": "complete",
        "active": True,
        "actions": [],
        "blind": [],
        "diagnosis_digest": "dispatch-diagnosis",
        "policy_version": "v1",
        "rule_version": 1,
        "section_limit": None,
    }


def open_order(store):
    plan = store.insert_plan("section-a", plan_payload())
    oid = workorder_identity(plan.plan_id, "K41/ax2", "axle-speed-limit", 60, 4)
    store.insert_order(WorkOrder(
        oid, plan.plan_id, "section-a", "K41/ax2", "axle-speed-limit",
        60, 4, "open", 0,
    ))
    return plan, oid


class TestSignalDispatch(unittest.TestCase):
    def test_matching_order_is_applied(self):
        with WorkOrderStore() as store:
            plan, oid = open_order(store)
            result = dispatch_workorder(
                store, DispatchRequest(oid, "K41", "ax2", 4, plan.generation)
            )
            self.assertTrue(result.accepted)

    def test_wrong_axle_is_rejected(self):
        with WorkOrderStore() as store:
            plan, oid = open_order(store)
            result = dispatch_workorder(
                store, DispatchRequest(oid, "K58", "ax3", 4, plan.generation)
            )
            self.assertEqual(result.reason, "wrong-axle-scope")

    def test_unknown_order_is_rejected(self):
        with WorkOrderStore() as store:
            result = dispatch_workorder(
                store, DispatchRequest("missing", "K41", "ax2", 4, 1)
            )
            self.assertEqual(result.reason, "unknown-order")

    def test_consumed_order_cannot_repeat(self):
        with WorkOrderStore() as store:
            plan, oid = open_order(store)
            request = DispatchRequest(oid, "K41", "ax2", 4, plan.generation)
            dispatch_workorder(store, request)
            result = dispatch_workorder(store, request)
            self.assertEqual(result.reason, "order-already-consumed")

    def test_receipt_records_deployment_fields(self):
        with WorkOrderStore() as store:
            plan, oid = open_order(store)
            result = dispatch_workorder(
                store, DispatchRequest(oid, "K41", "ax2", 4, plan.generation)
            )
            self.assertEqual(result.receipt.installed_sensor_revision, 4)
            self.assertEqual(result.receipt.plan_generation, plan.generation)
