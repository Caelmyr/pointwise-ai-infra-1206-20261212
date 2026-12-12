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
| `response_policy` | Convert complete diagnoses into safety actions | `POST /v1/plans/issue` | `src/axlewatch/response_policy/` | `tests/test_response_policy.py` |
| `workorder_store` | Persist readings, plans, orders, and receipts | SQLite API | `src/axlewatch/workorder_store/` | `tests/test_workorder_store.py` |
| `workorder_issue` | Bind a plan to immutable work orders | `GET /v1/orders` | `src/axlewatch/workorder_issue/` | `tests/test_workorder_issue.py` |
| `signal_dispatch` | Apply an order to the requested axle | `POST /v1/dispatch` | `src/axlewatch/signal_dispatch/` | `tests/test_signal_dispatch.py` |

## 3. Main data flow

Run-log intake selects the newest evidence revision for each sample identity
and stores all accepted versions. Paired analysis keeps current sensor
revisions, removes masked records, checks source stability, then distinguishes
sensor drift from an independently confirmed hot axle.

The complete-plan policy emits calibration and axle-speed orders only after all
configured axles have both sources. The work-order issuer binds the current
sensor revision and plan identity. Signal dispatch checks the requested axle
and consumes an open order once, recording a receipt.

## 4. State and numeric invariants

- Temperature parsing and aggregation use `Decimal`.
- Identical replay does not duplicate evidence; conflicting same-revision data
  is rejected.
- A common shift leaves paired residuals and source spans unchanged.
- An absolute hot decision follows the shifted temperature.
- Missing or unstable retest evidence remains uncertain.
- A withheld plan creates no automatic work order.
- Existing plans, orders, claims, and masked evidence survive restart.

## 5. Operating boundaries

The current policy supports one complete all-axle plan. It does not yet issue a
targeted partial response or a section-wide conservative response during a
blind axle interval. The signal path currently checks axle scope and one-time
consumption but does not compare a work order's bound sensor revision or plan
generation with the incoming deployment request.

The service is pure Python 3.11, has no third-party runtime dependency, and
uses at most one application container.
