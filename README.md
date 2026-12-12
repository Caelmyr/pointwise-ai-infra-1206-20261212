# Axlewatch

Railway axle-temperature monitoring and speed/stop work-order workbench. It
ingests onboard primary probes and station portable retest readings for the
same axle, deduplicates by evidence identity and revision, keeps invalid-slot
reasons, and pairs only current sensor revisions. Complete two-source evidence
separates probe drift, a real hot bearing, and a retest blind zone; the chosen
**per-axle targeted response strategy** turns those conclusions into
calibration orders, a strict 60 km/h axle limit for `K41/ax2`, and an
inspection-stop order for the blind `K58/ax3`. Dispatch is gated by order
existence/activity, exact train/axle scope, bound sensor revision, plan
generation currency, and one-time consumption; every plan, order, and receipt
is persisted in SQLite and reads back after restart.

## Local Python

Python 3.11 and the standard library are sufficient. Run from this directory.

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
PYTHONPATH=src python3 -m axlewatch demo          # legacy complete chain
PYTHONPATH=src python3 -m axlewatch fault-replay  # selected per-axle blind chain + contrasts
PYTHONPATH=src python3 -m axlewatch fuzz --seed 11 --turns 16
PYTHONPATH=src python3 -m axlewatch bench --samples 2000 --runs 3
```

`python3 run.py <command>` also works without setting `PYTHONPATH` (the launcher
adds `src/` itself).

### Delivery verification (one command)

```bash
bash scripts/delivery_checks.sh
```

Runs all 79 unit/regression tests, the 48-check `fault-replay` chain with
SQLite reopen verification, the fuzz probe, and a 20-check real-socket HTTP
chain smoke. Logs and JSON evidence land in `docs/evidence/`.

## The selected strategy: per-axle handling

The canonical sample is `K27/ax1` primary `86,87` / retest `78,78` (probe
drift), `K41/ax2` primary `93,94` / retest `93,94` (real hot axle), and
`K58/ax3` primary `91,92` with no usable retest (blind), plus one identical
`K27` resend and one invalid `K58` retest slot.

1. **Blind phase, plan generation 1 (`per-axle-blind`)**
   - `K27/ax1` → `calibration` work order (sensor revision 4).
   - `K41/ax2` → `axle-speed-limit` **60 km/h only for that axle**.
   - `K58/ax3` → `inspection-stop` (检查拦停); the axle is held and is never
     auto-released. Other verified targets keep running under their own orders.
2. **Supplement `K58/ax3 = 81,81`** → `K58` pairs with residual `10.5` and
   retest mean `81 ≤ 85`, so it is sensor drift and needs calibration. All
   three targets now have conclusions: `K27` and `K58` calibration, `K41`
   stays at 60.
3. **New scheme generation 2 (`per-axle`)** issues new content-addressed
   orders. Generation-1 orders — including the old `K58` inspection-stop —
   remain in SQLite history with their receipts but the dispatch gate rejects
   them with `plan-superseded`; an already executed old order additionally
   reports `order-already-consumed` on repeat. Generation-2 orders dispatch
   normally and produce receipts.

The full comparison matrix (wrong axle, stale sensor revision, wrong/old
generation, unknown order, repeat) and the reopen read-back are produced by
`fault-replay`; see [the operations runbook](docs/OPERATIONS.md) and
[the input/state contract](docs/SPEC.md). A section-conservative 80 km/h
alternative is implemented as a tested policy rule table but is not the
activated delivery chain.

## Operations / HTTP

```bash
PYTHONPATH=src python3 -m axlewatch --db ./rail.db serve --port 24424
curl -fsS http://127.0.0.1:24424/healthz
curl -fsS http://127.0.0.1:24424/routes
curl -fsS http://127.0.0.1:24424/v1/diagnosis
curl -fsS http://127.0.0.1:24424/v1/signals
```

`POST /v1/readings`, `POST /v1/plans/issue` (body `"strategy": "per-axle"`
for the blind-zone chain), and `POST /v1/dispatch` use the same application
service as the CLI. A ready-made socket smoke client:

```bash
PYTHONPATH=src python3 -m axlewatch --db ./smoke.db serve --port 24424 &
python3 scripts/http_chain_smoke.py http://127.0.0.1:24424
```

The legacy `demo` loads the same three axles and shows the original
all-complete flow: the complete plan is withheld while `K58/ax3` lacks a
retest (`issued: 0`, blind `["K58/ax3"]`), then the supplement issues three
orders and the K41 60 order is applied. Use `--db ./rail.db` to keep state.

## Optional Docker

```bash
docker compose up --build
```

Single container, Python 3.11 standard library only, serves on port 24424 with
SQLite at `/tmp/axlewatch.db` inside the container.

## Documentation

- [Operations runbook (Chinese)](docs/OPERATIONS.md) — commands, full chain,
  blind-zone boundary, dispatch comparison, rerunnable results.
- [Input and state contract](docs/SPEC.md) — readings, diagnosis states,
  strategies, dispatch gate reason codes, HTTP routes.
- [Implementation design](docs/DESIGN.md) — modules, data flow, invariants.
- Saved evidence: `docs/evidence/` (test log, `fault-replay.json`, HTTP smoke,
  fuzz, bench).
