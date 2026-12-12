"""Standard-library HTTP adapter for the axle safety workbench."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from typing import Any
from urllib.parse import parse_qs, urlparse

from .workbench import Workbench


ROUTES = [
    {"method": "GET", "path": "/healthz"},
    {"method": "GET", "path": "/routes"},
    {"method": "GET", "path": "/v1/status"},
    {"method": "GET", "path": "/v1/diagnosis"},
    {"method": "GET", "path": "/v1/orders"},
    {"method": "GET", "path": "/v1/signals"},
    {"method": "POST", "path": "/v1/config"},
    {"method": "POST", "path": "/v1/readings"},
    {"method": "POST", "path": "/v1/plans/issue"},
    {"method": "POST", "path": "/v1/dispatch"},
]


def handle_api(
    workbench: Workbench,
    method: str,
    target: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    parsed = urlparse(target)
    path = parsed.path.rstrip("/") or "/"
    body = payload or {}
    try:
        if method == "GET" and path == "/healthz":
            return 200, {"status": "ok", "service": "axlewatch"}
        if method == "GET" and path == "/routes":
            return 200, {"routes": ROUTES}
        if method == "GET" and path == "/v1/status":
            return 200, workbench.status()
        if method == "GET" and path == "/v1/diagnosis":
            return 200, workbench.diagnose().payload()
        if method == "GET" and path == "/v1/orders":
            query = parse_qs(parsed.query)
            return 200, {"items": workbench.orders(query.get("plan_id", [None])[0])}
        if method == "GET" and path == "/v1/signals":
            return 200, workbench.signal_state()
        if method == "POST" and path == "/v1/config":
            return 200, workbench.configure(
                section_id=str(body["section_id"]),
                sensors={
                    str(target): int(revision)
                    for target, revision in dict(body["sensors"]).items()
                },
                hot_threshold=body.get("hot_threshold", "85"),
                drift_threshold=body.get("drift_threshold", "5"),
                max_spread=body.get("max_spread", "1"),
                rule_version=int(body.get("rule_version", 1)),
            )
        if method == "POST" and path == "/v1/readings":
            rows = body.get("readings", body)
            if not isinstance(rows, list):
                raise ValueError("readings must be a list")
            return 200, workbench.ingest(rows)
        if method == "POST" and path == "/v1/plans/issue":
            strategy = str(body.get("strategy", "complete"))
            return 200, workbench.issue(strategy=strategy)
        if method == "POST" and path == "/v1/dispatch":
            return 200, workbench.dispatch(
                str(body["order_id"]),
                str(body["train_id"]),
                str(body["axle_id"]),
                int(body["installed_sensor_revision"]),
                int(body.get("plan_generation", 0)),
            )
        return 404, {"error": "route-not-found", "path": path}
    except KeyError as exc:
        return 400, {"error": "missing-field", "field": str(exc)}
    except (ValueError, TypeError) as exc:
        return 400, {"error": "invalid-request", "detail": str(exc)}


def make_server(workbench: Workbench, host: str = "127.0.0.1", port: int = 24424):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def _handle(self, method):
            body = {}
            if method == "POST":
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
            status, payload = handle_api(workbench, method, self.path, body)
            encoded = json.dumps(
                payload, ensure_ascii=False, sort_keys=True
            ).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_args):
            return

    return ThreadingHTTPServer((host, int(port)), Handler)
