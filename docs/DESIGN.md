# Axlewatch Design

## 1. Project positioning

- Application domain: AI Infra and railway telemetry.
- Engineering role: compare onboard and independent axle-temperature readings,
  identify sensor drift separately from a real hot bearing, and issue
  persistent speed or calibration work orders.
- Target users: railway monitoring engineers and traffic-control dispatchers.

Exact decimal temperatures and SQLite state keep diagnosis, work orders, and
dispatch receipts consistent across process restarts.

## 2. Module responsibilities

| Subsystem | Core responsibility | Public entry | Implementation | Tests |
|---|---|---|---|---|
| `runlog_ingest` | Parse, revise, deduplicate, and mask temperature readings | `POST /v1/readings` | `src/axlewatch/runlog_ingest/` | `tests/test_runlog_ingest.py` |
| `sensor_catalog` | Register train/axle targets and current sensor revisions | `POST /v1/config` | `src/axlewatch/sensor_catalog/` | `tests/test_sensor_catalog.py` |
| `paired_analysis` | Compare primary and retest series per axle | `GET /v1/diagnosis` | `src/axlewatch/paired_analysis/` | `tests/test_paired_analysis.py` |
| `response_policy` | Convert complete diagnoses into safety actions; per-axle blind strategy and section rule table | `POST /v1/plans/issue` (`strategy`) | `src/axlewatch/response_policy/` | `tests/test_response_policy.py`, `tests/test_per_axle_policy.py` |
| `workorder_store` | Persist readings, plans, orders, and receipts | SQLite API | `src/axlewatch/workorder_store/` | `tests/test_workorder_store.py` |
| `workorder_issue` | Bind a plan to immutable work orders | `GET /v1/orders` | `src/axlewatch/workorder_issue/` | `tests/test_workorder_issue.py` |
| `signal_dispatch` | Full scope/revision/generation/currency/one-time gate before applying an order | `POST /v1/dispatch` | `src/axlewatch/signal_dispatch/` | `tests/test_signal_dispatch.py`, `tests/test_dispatch_gates.py` |
| `blind_chain` | Scripted per-axle blind-zone chain, contrast matrix, invariance and reopen probe | `python3 -m axlewatch fault-replay` | `src/axlewatch/blind_chain.py` | `tests/test_blind_chain.py` |

## 3. Main data flow

Run-log intake selects the newest evidence revision for each sample identity
and stores all accepted versions. Paired analysis keeps current sensor
revisions, removes masked records, checks source stability, then distinguishes
sensor drift from an independently confirmed hot axle.

Two planning strategies share the same diagnosis report and persistence:

- `complete` (baseline): emits calibration / axle-speed orders only after all
  configured axles have both sources; a blind set produces a persisted
  `withheld` plan with no orders. The original `demo` chain and all baseline
  tests use this path.
- `per-axle` (selected delivery strategy): every target is answered in the
  current generation. Drift → calibration; confirmed hot → 60 km/h axle limit;
  missing/unstable retest → `inspection-stop`; normal → no order. The blind
  K58/ax3 therefore receives a stop order while K27 and K41 continue under
  their own bounded orders. After the K58 supplement the new diagnosis yields
  calibration for K27 and K58 and retains the K41 60 order; issuing this plan
  creates generation 2 and supersedes generation 1.

The work-order issuer binds the current sensor revision and plan identity to
immutable orders. Signal dispatch runs the eight-step gate in
`signal_dispatch.service.evaluate_dispatch` (existence, exact train/axle
scope, bound sensor revision, executable plan, request generation equals the
order's plan generation, plan is the newest executable plan for the section,
open status) and only then consumes the order once, recording a receipt. The
gate is the single business implementation reused by the CLI `fault-replay`
scenario, the HTTP adapter, and the workbench service.

The `blind_chain` scenario (`python3 -m axlewatch fault-replay`) scripts the
canonical sample — including the identical K27 resend and the invalid K58
slot — records every positive and negative dispatch result, proves arrival
order/batching invariance, and reopens the SQLite file to read back two plans,
six orders, six receipts, and thirteen measurement rows.

## 4. State and numeric invariants

- Temperature parsing and aggregation use `Decimal`.
- Identical replay does not duplicate evidence; conflicting same-revision data
  is rejected.
- A common shift leaves paired residuals and source spans unchanged.
- An absolute hot decision follows the shifted temperature.
- Missing or unstable retest evidence remains uncertain and receives a
  targeted stop order under the per-axle strategy instead of a numeric limit.
- A withheld legacy plan creates no automatic work order; a per-axle blind
  plan does create its targeted orders, all gated.
- A newer plan generation supersedes older plans: their orders and receipts
  survive restart and stay readable, but dispatch returns `plan-superseded`
  (or `order-already-consumed` for an already executed one).
- Existing plans, orders, claims, and masked evidence survive restart.

## 5. Operating boundaries

The product now supports the selected targeted per-axle response during a blind
axle interval, with generation/sensor/scope dispatch enforcement and
persistent read-back. A section-wide conservative alternative
(`plan_section_conservative_response`, 80 km/h section limit materialised per
target plus the retained 60 km/h K41 axle order and a priority-retest order)
exists as a tested rule table but is not the activated delivery chain; the
`fault-replay` command and the documented HTTP walkthrough exercise only the
selected per-axle chain, so diagnosis, active plan, orders, and executable
train/axle targets are always one consistent story per database.

The signal gate compares the incoming sensor revision and plan generation with
the order/plan bindings and verifies plan currency; wrong axle, stale sensor
revision, mismatched or superseded generation, unknown order, inactive plan,
and repeat execution all return explicit rejection codes without writing
receipts.

The service is pure Python 3.11 standard library, has no third-party runtime
dependency, and uses at most one application container.
