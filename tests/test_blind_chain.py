"""Tests for the fault-replay chain scenario and its HTTP surface."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from axlewatch.__main__ import main as cli_main
from axlewatch.blind_chain import (
    early_readings,
    run_fault_replay,
    run_per_axle_scenario,
    verify_reopen,
)
from axlewatch.http_api import handle_api
from axlewatch.workbench import Workbench


class TestPerAxleScenario(unittest.TestCase):
    def test_in_memory_scenario_all_checks_pass(self):
        with Workbench(":memory:") as wb:
            report = run_per_axle_scenario(wb)
        self.assertTrue(report["all_checks"], [
            c for c in report["checks"] if not c["ok"]
        ])
        reasons_g1 = {
            c["case"]: c["actual"]["reason"]
            for c in report["dispatch_contrast_generation_one"]
        }
        self.assertEqual(
            reasons_g1["wrong-axle-scope"], "wrong-axle-scope"
        )
        self.assertEqual(
            reasons_g1["stale-sensor-revision"], "stale-sensor-revision"
        )
        self.assertEqual(
            reasons_g1["request-generation-points-elsewhere"],
            "plan-generation-mismatch",
        )
        self.assertEqual(
            reasons_g1["apply-k58-inspection-stop-g1"], "work-order-applied"
        )
        reasons_g2 = {
            c["case"]: c["actual"]["reason"]
            for c in report["dispatch_contrast_generation_two"]
        }
        self.assertEqual(
            reasons_g2["old-g1-k58-stop-after-new-plan"], "plan-superseded"
        )
        self.assertEqual(
            reasons_g2["g2-k41-request-with-old-generation"],
            "plan-generation-mismatch",
        )
        # Six successful automatic dispositions in the main chain.
        self.assertEqual(len(report["accepted_dispatches"]), 6)
        self.assertTrue(report["ordering_invariance"]["all_equal"])

    def test_fault_replay_persists_and_verifies_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "blind-chain.db")
            report = run_fault_replay(path)
            self.assertTrue(report["all_checks"])
            self.assertFalse(report["temporary_database"])
            readback = report["readback"]
            self.assertTrue(readback["ok"])
            self.assertEqual(readback["plan_count"], 2)
            self.assertEqual(readback["order_count"], 6)
            self.assertEqual(readback["claim_count"], 6)
            self.assertEqual(readback["measurement_count"], 13)
            # Independent reopen (not the helper) reads the same history.
            with Workbench(path) as reopened:
                self.assertEqual(len(reopened.plans()), 2)
                self.assertEqual(len(reopened.orders()), 6)
                self.assertEqual(len(reopened.store.claims()), 6)
                old_stop = next(
                    order for order in reopened.orders()
                    if order["kind"] == "inspection-stop"
                )
                self.assertEqual(old_stop["status"], "consumed")
                self.assertEqual(old_stop["target"], "K58/ax3")

    def test_cli_fault_replay_exits_zero_with_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "cli-chain.db")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                exit_code = cli_main(["fault-replay", "--db", path])
            self.assertEqual(exit_code, 0)
            payload = json.loads(buffer.getvalue())
            self.assertTrue(payload["all_checks"])
            self.assertEqual(payload["db_path"], path)


class TestHttpPerAxleChain(unittest.TestCase):
    def post(self, wb, path, body):
        return handle_api(wb, "POST", path, body)

    def test_http_drives_same_per_axle_chain_and_gate(self):
        with Workbench(":memory:") as wb:
            status, readings = self.post(wb, "/v1/readings", {"readings": early_readings()})
            self.assertEqual(status, 200)
            self.assertEqual(readings["diagnosis"]["uncertain"], ["K58/ax3"])

            status, issued = self.post(
                wb, "/v1/plans/issue", {"strategy": "per-axle"}
            )
            self.assertEqual(status, 200)
            self.assertEqual(issued["issued"], 3)
            self.assertEqual(issued["plan"]["mode"], "per-axle-blind")
            g1 = issued["plan"]["generation"]
            by_target = {o["target"]: o for o in issued["orders"]}
            stop = by_target["K58/ax3"]
            hot = by_target["K41/ax2"]

            # Wrong axle through HTTP is a business rejection (HTTP 200).
            status, rejected = self.post(wb, "/v1/dispatch", {
                "order_id": hot["order_id"],
                "train_id": "K58", "axle_id": "ax3",
                "installed_sensor_revision": 4, "plan_generation": g1,
            })
            self.assertEqual(status, 200)
            self.assertFalse(rejected["accepted"])
            self.assertEqual(rejected["reason"], "wrong-axle-scope")

            # Stale sensor revision through HTTP.
            status, rejected = self.post(wb, "/v1/dispatch", {
                "order_id": by_target["K27/ax1"]["order_id"],
                "train_id": "K27", "axle_id": "ax1",
                "installed_sensor_revision": 2, "plan_generation": g1,
            })
            self.assertEqual(rejected["reason"], "stale-sensor-revision")

            # The blind K58 stop is genuinely executable.
            status, applied = self.post(wb, "/v1/dispatch", {
                "order_id": stop["order_id"],
                "train_id": "K58", "axle_id": "ax3",
                "installed_sensor_revision": 4, "plan_generation": g1,
            })
            self.assertTrue(applied["accepted"], applied)
            self.assertEqual(applied["reason"], "work-order-applied")

            # Supplement and re-issue -> generation 2.
            supplement = [
                {"key": "k58r1", "train_id": "K58", "axle_id": "ax3",
                 "source": "retest", "value": "81", "sensor_revision": 4,
                 "evidence_revision": 2},
                {"key": "k58r2", "train_id": "K58", "axle_id": "ax3",
                 "source": "retest", "value": "81", "sensor_revision": 4,
                 "evidence_revision": 2},
            ]
            status, _ = self.post(wb, "/v1/readings", {"readings": supplement})
            self.assertEqual(status, 200)
            status, second = self.post(
                wb, "/v1/plans/issue", {"strategy": "per-axle"}
            )
            self.assertEqual(status, 200)
            self.assertEqual(second["plan"]["mode"], "per-axle")
            g2 = second["plan"]["generation"]
            self.assertGreater(g2, g1)
            new_by_target = {o["target"]: o for o in second["orders"]}
            self.assertEqual(new_by_target["K58/ax3"]["kind"], "calibration")

            # Old g1 stop cannot act on the new scheme.
            status, stale = self.post(wb, "/v1/dispatch", {
                "order_id": stop["order_id"],
                "train_id": "K58", "axle_id": "ax3",
                "installed_sensor_revision": 4, "plan_generation": g1,
            })
            self.assertEqual(stale["reason"], "plan-superseded")

            # Signal state exposes only generation-2 open orders.
            status, signals = handle_api(wb, "GET", "/v1/signals")
            self.assertEqual(status, 200)
            self.assertEqual(signals["current_generation"], g2)
            self.assertEqual(
                {o["target"] for o in signals["enforceable_orders"]},
                {"K27/ax1", "K41/ax2", "K58/ax3"},
            )
            self.assertEqual(signals["effective_speed_limits"]["K41/ax2"], 60)

            # Unknown strategy is a 400 request error.
            status, error = self.post(
                wb, "/v1/plans/issue", {"strategy": "telepathy"}
            )
            self.assertEqual(status, 400)
            self.assertEqual(error["error"], "invalid-request")

    def test_legacy_complete_strategy_remains_default(self):
        with Workbench(":memory:") as wb:
            status, issued = self.post(
                wb, "/v1/plans/issue", {}
            )
            self.assertEqual(status, 200)
            self.assertEqual(issued["strategy"], "complete")
            self.assertEqual(issued["issued"], 0)
            self.assertEqual(issued["plan"]["mode"], "withheld")


if __name__ == "__main__":
    unittest.main()
