from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from axlewatch.runlog_ingest import Measurement
from axlewatch.workorder_store import (
    ClaimError,
    WorkOrder,
    WorkOrderStore,
    workorder_identity,
)


def plan_payload(evidence="d1"):
    return {
        "mode": "complete",
        "active": True,
        "actions": [],
        "blind": [],
        "diagnosis_digest": evidence,
        "policy_version": "v1",
        "rule_version": 1,
        "section_limit": None,
    }


def order_for(store):
    plan = store.insert_plan("section-a", plan_payload())
    identity = workorder_identity(plan.plan_id, "K41/ax2", "axle-speed-limit", 60, 4)
    return store.insert_order(WorkOrder(
        identity, plan.plan_id, "section-a", "K41/ax2", "axle-speed-limit",
        60, 4, "open", 0,
    ))


class TestWorkOrderStore(unittest.TestCase):
    def test_measurements_survive_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "orders.db")
            with WorkOrderStore(path) as store:
                store.save_measurements([
                    Measurement("a", "K41", "ax2", "primary", Decimal("93"), 4)
                ])
            with WorkOrderStore(path) as reopened:
                self.assertEqual(len(reopened.measurements()), 1)

    def test_conflicting_measurement_is_rejected(self):
        with WorkOrderStore() as store:
            store.save_measurements([
                Measurement("a", "K41", "ax2", "primary", Decimal("93"), 4)
            ])
            with self.assertRaises(ClaimError):
                store.save_measurements([
                    Measurement("a", "K41", "ax2", "primary", Decimal("94"), 4)
                ])

    def test_same_plan_is_idempotent(self):
        with WorkOrderStore() as store:
            first = store.insert_plan("section-a", plan_payload())
            second = store.insert_plan("section-a", plan_payload())
            self.assertEqual(first.plan_id, second.plan_id)
            self.assertEqual(first.generation, second.generation)

    def test_plan_payload_reads_back(self):
        with WorkOrderStore() as store:
            stored = store.insert_plan("section-a", plan_payload())
            reopened = store.plan(stored.plan_id)
            self.assertEqual(reopened.section_id, "section-a")
            self.assertEqual(reopened.view()["plan_id"], stored.plan_id)

    def test_order_can_be_consumed_once(self):
        with WorkOrderStore() as store:
            order = order_for(store)
            receipt = store.consume(order.order_id, "K41", "ax2")
            self.assertEqual(receipt.train_id, "K41")
            with self.assertRaises(ClaimError):
                store.consume(order.order_id, "K41", "ax2")

    def test_claim_receipt_is_persisted(self):
        with WorkOrderStore() as store:
            order = order_for(store)
            store.consume(order.order_id, "K41", "ax2")
            self.assertEqual(len(store.claims()), 1)

    def test_snapshot_contains_plan_and_order(self):
        with WorkOrderStore() as store:
            order_for(store)
            snapshot = store.snapshot()
            self.assertEqual(len(snapshot["plans"]), 1)
            self.assertEqual(len(snapshot["orders"]), 1)
