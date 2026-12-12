"""Operational CLI for railway axle-temperature safety."""
import argparse
import json
from math import ceil
import sys
import time
import tracemalloc

from .blind_chain import run_fault_replay
from .http_api import make_server
from .replay import replay_probe
from .workbench import DEFAULT_SENSORS, Workbench, demo_payload


TARGET_PROFILE = {
    "K27/ax1": (86, 78),
    "K41/ax2": (93, 93),
    "K58/ax3": (91, 81),
}


def emit(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def command_demo(database):
    with Workbench(database) as workbench:
        emit(demo_payload(workbench))


def command_bench(sample_count, runs):
    if sample_count < 12 or runs < 1:
        raise ValueError("bench requires at least 12 samples and one run")
    sample_count = min(sample_count, 6000)
    durations = []
    peak = 0
    checks = []
    targets = tuple(DEFAULT_SENSORS)
    for run in range(runs):
        rows = []
        for index in range(sample_count):
            target = targets[index % len(targets)]
            train_id, axle_id = target.split("/")
            source = "primary" if (index // len(targets)) % 2 == 0 else "retest"
            primary, retest = TARGET_PROFILE[target]
            rows.append({
                "key": f"bench-{run}-{index}",
                "train_id": train_id,
                "axle_id": axle_id,
                "source": source,
                "value": primary if source == "primary" else retest,
                "sensor_revision": 4,
            })
        tracemalloc.start()
        started = time.perf_counter()
        with Workbench(":memory:") as workbench:
            workbench.ingest(rows)
            result = workbench.issue()
            hot = next(
                (order for order in result["orders"] if order["kind"] == "axle-speed-limit"),
                None,
            )
            applied = workbench.dispatch(
                hot["order_id"],
                "K41",
                "ax2",
                4,
                result["plan"]["generation"],
            )["accepted"] if hot else False
        durations.append(time.perf_counter() - started)
        _, measured_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peak = max(peak, measured_peak)
        checks.append(applied)
    ordered = sorted(durations)
    p95 = ordered[max(0, ceil(len(ordered) * 0.95) - 1)]
    emit({
        "samples": sample_count,
        "runs": runs,
        "throughput_samples_per_second": round(
            sample_count / max(sum(durations), 1e-9), 2
        ),
        "p95_milliseconds": round(p95 * 1000, 3),
        "peak_memory_bytes": peak,
        "linear_baseline_ok": all(checks),
    })


def command_fault_replay(database):
    """Run the selected per-axle blind-zone chain with dispatch contrasts."""
    report = run_fault_replay(database)
    emit(report)
    return 0 if report.get("all_checks") else 1


def command_serve(database, host, port):
    with Workbench(database) as workbench:
        server = make_server(workbench, host, port)
        print(f"axlewatch listening on http://{host}:{port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


def parser():
    root = argparse.ArgumentParser(prog="axlewatch")
    root.add_argument("--db", default=":memory:", help="SQLite database path")
    sub = root.add_subparsers(dest="command", required=True)
    for name in ("demo", "run"):
        sub.add_parser(name, help="run the complete axle safety workflow")
    bench = sub.add_parser("bench", help="measure linear diagnosis and dispatch")
    bench.add_argument("--samples", type=int, default=2000)
    bench.add_argument("--runs", type=int, default=3)
    fuzz = sub.add_parser("fuzz", help="replay shuffled paired temperatures")
    fuzz.add_argument("--seed", type=int, default=11)
    fuzz.add_argument("--turns", type=int, default=16)
    fault = sub.add_parser(
        "fault-replay",
        help="run the per-axle blind-zone chain, dispatch contrasts, and SQLite read-back",
    )
    fault.add_argument(
        "--db",
        default=None,
        help="SQLite path (default: a fresh temporary database under /tmp)",
    )
    serve = sub.add_parser("serve", help="serve the JSON API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=24424)
    return root


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    if args.command in {"demo", "run"}:
        command_demo(args.db)
        return 0
    if args.command == "bench":
        command_bench(args.samples, args.runs)
        return 0
    if args.command == "fuzz":
        emit(replay_probe(args.seed, args.turns))
        return 0
    if args.command == "fault-replay":
        return command_fault_replay(args.db)
    if args.command == "serve":
        command_serve(args.db, args.host, args.port)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
