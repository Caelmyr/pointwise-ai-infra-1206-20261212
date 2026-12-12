"""Tests for the hardened dispatch version/scope/generation gate."""
import tempfile
import unittest
from pathlib import Path

from axlewatch.blind_chain import (
    early_readings,
    order_for_target,
    supplement_readings,
)
from axlewatch.signal_dispatch import (
    DispatchRequest,
    dispatch_workorder,
    evaluate_dispatch,
)
from axlewatch.workbench import Workbench
from axlewatch.workorder_store import WorkOrderStore


class TestDispatchGateMatrix(unittest.TestCase):
    def setUp(self):
        self.wb = Workbench(":memory:")
        self.wb.ingest(early_readings())
        self.first = self.wb.issue(strategy="per-axle")
        self.g1 = self.first["plan"]["generation"]
        self.o27 = order_for_target(self.first, "K27/ax1", "calibration")
        self.o41 = order_for_target(self.first, "K41/ax2", "axle-speed-limit")
        self.o58 = order_for_target(self.first, "K58/ax3", "inspection-stop")

    def tearDown(self):
        self.wb.close()

    def dispatch(self, order, train="K41", axle="ax2", revision=4, generation=None):
        generation = self.g1 if generation is None else generation
        request = DispatchRequest(
            order["order_id"], train, axle, revision, generation
        )
        return dispatch_workorder(self.wb.store, request)

    def test_valid_current_order_is_applied_with_receipt(self):
        result = self.dispatch(self.o41, train="K41", axle="ax2")
        self.assertTrue(result.accepted)
        self.assertEqual(result.reason, "work-order-applied")
        self.assertEqual(result.receipt.train_id, "K41")
        self.assertEqual(result.receipt.plan_generation, self.g1)

    def test_unknown_order_rejected(self):
        result = dispatch_workorder(
            self.wb.store,
            DispatchRequest("missing-order", "K41", "ax2", 4, self.g1),
        )
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "unknown-order")

    def test_wrong_axle_rejected(self):
        result = self.dispatch(self.o41, train="K58", axle="ax3")
        self.assertEqual(result.reason, "wrong-axle-scope")
        # A rejected attempt must not consume the order.
        self.assertEqual(self.wb.store.order(self.o41["order_id"]).status, "open")

    def test_stale_sensor_revision_rejected(self):
        result = self.dispatch(self.o27, train="K27", axle="ax1", revision=3)
        self.assertEqual(result.reason, "stale-sensor-revision")
        self.assertEqual(self.wb.store.order(self.o27["order_id"]).status, "open")

    def test_request_generation_mismatch_rejected(self):
        result = self.dispatch(self.o58, train="K58", axle="ax3", generation=self.g1 + 1)
        self.assertEqual(result.reason, "plan-generation-mismatch")

    def test_repeat_execution_rejected(self):
        request = DispatchRequest(self.o41["order_id"], "K41", "ax2", 4, self.g1)
        first = dispatch_workorder(self.wb.store, request)
        second = dispatch_workorder(self.wb.store, request)
        self.assertTrue(first.accepted)
        self.assertEqual(second.reason, "order-already-consumed")
        self.assertEqual(len(self.wb.store.claims()), 1)

    def test_superseded_open_plan_order_is_refused_after_new_generation(self):
        self.wb.ingest(supplement_readings())
        second = self.wb.issue(strategy="per-axle")
        g2 = second["plan"]["generation"]
        self.assertGreater(g2, self.g1)
        # The g1 K58 stop was never consumed; it is open but its plan is old.
        result = self.dispatch(self.o58, train="K58", axle="ax3")
        self.assertEqual(result.reason, "plan-superseded")
        self.assertEqual(self.wb.store.order(self.o58["order_id"]).status, "open")

        # The matching g2 calibration order is the executable one.
        o58_new = order_for_target(second, "K58/ax3", "calibration")
        current = dispatch_workorder(
            self.wb.store,
            DispatchRequest(o58_new["order_id"], "K58", "ax3", 4, g2),
        )
        self.assertTrue(current.accepted)

    def test_current_order_with_old_request_generation_rejected(self):
        self.wb.ingest(supplement_readings())
        second = self.wb.issue(strategy="per-axle")
        g2 = second["plan"]["generation"]
        o41_new = order_for_target(second, "K41/ax2", "axle-speed-limit")
        result = dispatch_workorder(
            self.wb.store,
            DispatchRequest(o41_new["order_id"], "K41", "ax2", 4, self.g1),
        )
        self.assertEqual(result.reason, "plan-generation-mismatch")
        self.assertEqual(self.wb.store.order(o41_new["order_id"]).status, "open")

    def test_signal_state_only_lists_current_open_orders(self):
        self.wb.ingest(supplement_readings())
        second = self.wb.issue(strategy="per-axle")
        state = self.wb.signal_state()
        self.assertEqual(state["current_generation"], second["plan"]["generation"])
        enforceable_ids = {o["order_id"] for o in state["enforceable_orders"]}
        expected = {o["order_id"] for o in second["orders"]}
        self.assertEqual(enforceable_ids, expected)
        # g1 orders are history and not enforceable.
        self.assertNotIn(self.o58["order_id"], enforceable_ids)
        self.assertEqual(state["effective_speed_limits"]["K41/ax2"], 60)

    def test_dispatch_preview_uses_same_gate(self):
        verdict = evaluate_dispatch(
            self.wb.store,
            DispatchRequest(self.o41["order_id"], "K58", "ax3", 4, self.g1),
        )
        self.assertFalse(verdict.accepted)
        self.assertEqual(verdict.reason, "wrong-axle-scope")


class TestWithheldPlanOrderNotExecutable(unittest.TestCase):
    def test_order_bound_to_withheld_plan_is_rejected(self):
        with WorkOrderStore() as store:
            payload = {
                "mode": "withheld",
                "active": False,
                "actions": [],
                "blind": ["K58/ax3"],
                "diagnosis_digest": "d-withheld",
                "policy_version": "axle-pair-v1",
                "rule_version": 1,
                "section_limit": None,
                "strategy": "complete",
            }
            plan = store.insert_plan("section-a", payload)
            from axlewatch.workorder_store import WorkOrder, workorder_identity

            oid = workorder_identity(
                plan.plan_id, "K58/ax3", "inspection-stop", None, 4
            )
            store.insert_order(WorkOrder(
                oid, plan.plan_id, "section-a", "K58/ax3",
                "inspection-stop", None, 4, "open", 0,
            ))
            result = dispatch_workorder(
                store, DispatchRequest(oid, "K58", "ax3", 4, plan.generation)
            )
            self.assertEqual(result.reason, "plan-not-executable")


class TestGateAcrossReopen(unittest.TestCase):
    def test_gate_history_survives_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "chain.db")
            with Workbench(path) as wb:
                wb.ingest(early_readings())
                first = wb.issue(strategy="per-axle")
                g1 = first["plan"]["generation"]
                stop = order_for_target(first, "K58/ax3", "inspection-stop")
                accepted = wb.dispatch(
                    stop["order_id"], "K58", "ax3", 4, g1
                )
                self.assertTrue(accepted["accepted"])
            with Workbench(path) as reopened:
                # The consumed old order still reads back with its receipt.
                order = reopened.store.order(stop["order_id"])
                self.assertEqual(order.status, "consumed")
                claims = reopened.store.claims()
                self.assertEqual(len(claims), 1)
                self.assertEqual(claims[0].plan_generation, g1)
                # A repeat after reopen is still explicitly rejected.
                result = reopened.dispatch(
                    stop["order_id"], "K58", "ax3", 4, g1
                )
                self.assertEqual(result["reason"], "order-already-consumed")


if __name__ == "__main__":
    unittest.main()
