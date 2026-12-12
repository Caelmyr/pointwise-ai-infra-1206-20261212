#!/usr/bin/env python3
"""Drive the per-axle blind-zone chain over the real HTTP API.

Usage:
    PYTHONPATH=src python3 -m axlewatch --db ./smoke.db serve --port 24424 &
    python3 scripts/http_chain_smoke.py http://127.0.0.1:24424

The script uses only the Python standard library and the same canonical
sample builders as ``axlewatch.blind_chain`` (the CLI fault-replay uses the
same Workbench service in-process). It prints the dispatch contrast table and
exits non-zero if any safety expectation fails.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from axlewatch.blind_chain import early_readings, supplement_readings  # noqa: E402


def call(base: str, method: str, path: str, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = Request(
        base.rstrip("/") + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def dispatch(base, order, train, axle, revision, generation):
    status, payload = call(base, "POST", "/v1/dispatch", {
        "order_id": order["order_id"],
        "train_id": train,
        "axle_id": axle,
        "installed_sensor_revision": revision,
        "plan_generation": generation,
    })
    return status, payload


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else os.environ.get(
        "AXLEWATCH_BASE_URL", "http://127.0.0.1:24424"
    )
    failures: list[str] = []
    table: list[tuple[str, str, str, bool]] = []

    def expect(name: str, actual: str, expected: str) -> None:
        ok = actual == expected
        table.append((name, expected, actual, ok))
        if not ok:
            failures.append(f"{name}: expected {expected}, got {actual}")

    status, health = call(base, "GET", "/healthz")
    if status != 200 or health.get("status") != "ok":
        print(f"server not healthy at {base}: {status} {health}")
        return 2

    status, early = call(base, "POST", "/v1/readings", {"readings": early_readings()})
    assert status == 200, early
    expect("phase0 blind", ",".join(early["diagnosis"]["uncertain"]), "K58/ax3")

    status, p1 = call(base, "POST", "/v1/plans/issue", {"strategy": "per-axle"})
    assert status == 200, p1
    g1 = p1["plan"]["generation"]
    o1 = {o["target"]: o for o in p1["orders"]}
    expect("g1 issued", str(p1["issued"]), "3")
    expect("g1 mode", p1["plan"]["mode"], "per-axle-blind")

    _, rejected = dispatch(base, o1["K41/ax2"], "K58", "ax3", 4, g1)
    expect("http wrong axle", rejected["reason"], "wrong-axle-scope")
    _, rejected = dispatch(base, o1["K27/ax1"], "K27", "ax1", 3, g1)
    expect("http stale revision", rejected["reason"], "stale-sensor-revision")
    _, applied = dispatch(base, o1["K58/ax3"], "K58", "ax3", 4, g1)
    expect("http K58 stop applied", applied["reason"], "work-order-applied")
    _, repeat = dispatch(base, o1["K58/ax3"], "K58", "ax3", 4, g1)
    expect("http repeat", repeat["reason"], "order-already-consumed")

    status, _ = call(base, "POST", "/v1/readings", {"readings": supplement_readings()})
    assert status == 200
    status, p2 = call(base, "POST", "/v1/plans/issue", {"strategy": "per-axle"})
    assert status == 200, p2
    g2 = p2["plan"]["generation"]
    o2 = {o["target"]: o for o in p2["orders"]}
    expect("g2 mode", p2["plan"]["mode"], "per-axle")
    expect("g2 K58 order kind", o2["K58/ax3"]["kind"], "calibration")
    expect("g2 K41 limit", str(o2["K41/ax2"]["speed_limit"]), "60")

    _, stale = dispatch(base, o1["K58/ax3"], "K58", "ax3", 4, g1)
    expect("http old generation superseded", stale["reason"], "plan-superseded")
    _, mismatch = dispatch(base, o2["K41/ax2"], "K41", "ax2", 4, g1)
    expect("http generation mismatch", mismatch["reason"], "plan-generation-mismatch")

    # Immediately after issuing g2, all three g2 orders are open and enforceable.
    status, signals = call(base, "GET", "/v1/signals")
    assert status == 200
    expect("signals current generation", str(signals["current_generation"]), str(g2))
    expect(
        "signals enforceable targets",
        ",".join(sorted(o["target"] for o in signals["enforceable_orders"])),
        "K27/ax1,K41/ax2,K58/ax3",
    )
    expect("signals K41 effective limit", str(signals["effective_speed_limits"]["K41/ax2"]), "60")

    for target, train, axle in (
        ("K27/ax1", "K27", "ax1"),
        ("K41/ax2", "K41", "ax2"),
        ("K58/ax3", "K58", "ax3"),
    ):
        _, applied = dispatch(base, o2[target], train, axle, 4, g2)
        expect(f"http apply g2 {target}", applied["reason"], "work-order-applied")

    # Once every current order is consumed, nothing open remains enforceable;
    # the receipts (including the g1 K58 stop) remain readable.
    status, signals_after = call(base, "GET", "/v1/signals")
    assert status == 200
    expect("signals empty after all applied",
           str(len(signals_after["enforceable_orders"])), "0")
    expect("signals receipts persisted", str(len(signals_after["claims"])), "4")

    width = max(len(name) for name, _, _, _ in table)
    print(f"HTTP chain smoke against {base}")
    for name, expected, actual, ok in table:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:<{width}} expected={expected:<32} actual={actual}")
    if failures:
        print("\nHTTP CHAIN SMOKE FAILED:")
        for item in failures:
            print(" -", item)
        return 1
    print(f"\nAll {len(table)} HTTP chain checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
