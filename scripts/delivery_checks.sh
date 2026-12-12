#!/usr/bin/env bash
# Reproducible delivery verification for the Axlewatch per-axle blind-zone chain.
# Runs: full unit/regression suite, fault-replay chain with SQLite read-back,
# fuzz replay invariant probe, and a real-socket HTTP chain smoke test.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/src"
mkdir -p docs/evidence

PORT="${AXLEWATCH_CHECK_PORT:-24439}"
CHAIN_DB="$(mktemp -d)/fault-replay.db"
HTTP_DB="$(mktemp -d)/http-chain.db"

echo "== 1/4 unit + regression tests =="
python3 -m unittest discover -s tests -p "test_*.py" -v 2>&1 | tee docs/evidence/test-results.txt

echo "== 2/4 fault-replay (per-axle chain + dispatch matrix + reopen) =="
python3 -m axlewatch fault-replay --db "$CHAIN_DB" > docs/evidence/fault-replay.json
python3 - <<'PY'
import json
report = json.load(open("docs/evidence/fault-replay.json", encoding="utf-8"))
assert report["all_checks"], "fault-replay reported failed checks"
failed = [c for c in report["checks"] if not c["ok"]]
assert not failed, failed
print(f"fault-replay OK: {len(report['checks'])} checks, "
      f"readback ok={report['readback']['ok']}, db={report['db_path']}")
PY

echo "== 3/4 fuzz ordering/shift probe =="
python3 -m axlewatch fuzz --seed 11 --turns 16 | tee docs/evidence/fuzz.json
python3 - <<'PY'
import json
probe = json.load(open("docs/evidence/fuzz.json", encoding="utf-8"))
assert probe["all_checks"], probe
print("fuzz OK:", probe["states"])
PY

echo "== 4/4 HTTP chain smoke over real sockets =="
python3 -m axlewatch --db "$HTTP_DB" serve --host 127.0.0.1 --port "$PORT" \
    >/tmp/axlewatch-delivery-server.log 2>&1 &
SERVER_PID=$!
cleanup() { kill "$SERVER_PID" 2>/dev/null || true; }
trap cleanup EXIT
python3 - "$PORT" <<'PY'
import sys
import time
import urllib.request

port = sys.argv[1]
for _ in range(100):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1).read()
        break
    except Exception:
        time.sleep(0.1)
else:
    raise SystemExit("axlewatch server did not become healthy")
PY
python3 scripts/http_chain_smoke.py "http://127.0.0.1:${PORT}" | tee docs/evidence/http-smoke.txt
cleanup
trap - EXIT

echo
echo "ALL DELIVERY CHECKS PASSED"
