from pathlib import Path
import tempfile
import unittest

from axlewatch.http_api import handle_api
from axlewatch.replay import replay_probe
from axlewatch.workbench import Workbench, demo_payload


class TestWorkbench(unittest.TestCase):
    def test_demo_withholds_before_retest(self):
        with Workbench() as workbench:
            result = demo_payload(workbench)
            self.assertEqual(result["withheld"]["issued"], 0)
            self.assertEqual(result["withheld"]["blind"], ["K58/ax3"])

    def test_demo_issues_complete_workorders(self):
        with Workbench() as workbench:
            result = demo_payload(workbench)
            self.assertEqual(result["complete"]["issued"], 3)
            self.assertTrue(result["dispatch"]["accepted"])

    def test_reopen_preserves_order_and_claim(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "rail.db")
            with Workbench(path) as workbench:
                result = demo_payload(workbench)
                order_id = result["dispatch"]["order_id"]
            with Workbench(path) as reopened:
                self.assertIn(order_id, {row["order_id"] for row in reopened.orders()})
                self.assertEqual(len(reopened.store.claims()), 1)

    def test_http_health_and_routes(self):
        with Workbench() as workbench:
            status, health = handle_api(workbench, "GET", "/healthz")
            _, routes = handle_api(workbench, "GET", "/routes")
            self.assertEqual(status, 200)
            self.assertEqual(health["service"], "axlewatch")
            self.assertGreaterEqual(len(routes["routes"]), 5)

    def test_http_masked_reading_does_not_enter_diagnosis(self):
        with Workbench() as workbench:
            status, payload = handle_api(
                workbench,
                "POST",
                "/v1/readings",
                {"readings": [{
                    "key": "m", "train_id": "K27", "axle_id": "ax1",
                    "source": "primary", "value": "99", "sensor_revision": 4,
                    "valid": False,
                }]},
            )
            self.assertEqual(status, 200)
            self.assertEqual(payload["diagnosis"]["uncertain"], ["K27/ax1", "K41/ax2", "K58/ax3"])

    def test_replay_probe_passes(self):
        result = replay_probe(seed=11, turns=16)
        self.assertTrue(result["all_checks"])
