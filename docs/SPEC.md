# Axlewatch Input and State Contract

## Temperature reading

Each reading is a JSON object:

| Field | Type | Rule |
|---|---|---|
| `key` | string | Stable sample identity |
| `train_id` | string | Train formation identifier |
| `axle_id` | string | Axle identifier within the formation |
| `source` | `primary` or `retest` | Measurement source |
| `value` | decimal string or number | Temperature in degrees Celsius |
| `sensor_revision` | positive integer | Installed sensor generation |
| `evidence_revision` | positive integer, default `1` | Replaces earlier evidence with the same key |
| `valid` | boolean, default `true` | False slots remain auditable but do not enter diagnosis |
| `reason` | string | Optional invalid-slot explanation |

Missing sentinels are not zero. Duplicate identical evidence is idempotent;
the same key and evidence revision with different content is rejected.

## Deployment and diagnosis

The deployment contains a section id, registered train/axle targets, one
current sensor revision per target, and integer response-rule version. Baseline
diagnosis uses only current sensor revisions and requires both sources.

Per-target states are:

- `normal`: paired evidence is consistent and below the hot condition.
- `sensor-drift`: the primary and independent retest disagree while the retest
  temperature itself is below the hot condition.
- `bearing-hot`: the independent retest is above the hot condition.
- `insufficient-retest`: one source has too few usable samples.
- `unstable-retest`: either source spread exceeds the configured limit.

The exact thresholds are deployment settings. A common temperature shift does
not change the paired residual or either source span, while an absolute hot
condition is evaluated against the shifted temperature. All aggregation uses
`Decimal`; zero spans are valid stable pairs and never produce division or
other abnormal values.

Arrival order and batching do not affect diagnosis: a single row at a time,
reverse order, arbitrary supplement batches, and a complete resend produce the
same `DiagnosisReport` payload and digest.

## Response strategies

`POST /v1/plans/issue` accepts `"strategy"` (default `"complete"`):

- `complete` (legacy baseline): a plan is active and issues orders only when
  every registered target is fully diagnosed; otherwise a `withheld` plan is
  persisted with zero orders.
- `per-axle` (the selected blind-zone strategy of this delivery): the plan is
  always active and emits one bounded action per target from the current
  diagnosis, so a local blind interval is handled without withholding the
  whole section:
  - `sensor-drift` → `calibration` (no speed limit);
  - `bearing-hot` → `axle-speed-limit` with fixed limit `60 km/h` bound to that
    exact train/axle target;
  - `insufficient-retest` / `unstable-retest` → `inspection-stop`
    (检查拦停, no numeric limit): the axle is held for inspection and the
    policy never auto-releases it;
  - `normal` → no order; the verified target keeps running.

  While any target is uncertain the plan mode is `per-axle-blind` and
  `blind` lists those targets; once every target is diagnosed the mode is
  `per-axle`.

A second, alternative `section-conservative` rule table is implemented in
`axlewatch.response_policy.plan_section_conservative_response` and covered by
tests (section-wide `80 km/h` materialised per target plus the retained
`K41/ax2` `60 km/h` axle order and a `priority-retest` for blind targets); it
is **not** the strategy exercised by the delivered `fault-replay` chain or the
default HTTP action. Effective per-target speed is always the minimum of the
plan's limits, so an 80 section order can never be interpreted as permission
for `K41/ax2` to exceed 60.

Every plan record fixes: `section_id`, `rule_version`, `strategy`,
`policy_version` (diagnosis/rule family), `diagnosis_digest`, the ordered
actions (targets, kinds, limits, reasons), and the SQLite-assigned
`generation` (monotonic per database; the newest executable plan for a
section is the current scheme generation). Re-issuing the identical diagnosis
and payload is content-idempotent and returns the same plan id/generation; a
new diagnosis creates a new generation and supersedes the previous one.

## Work orders and receipts

Each work order binds the plan (plan id and generation), section, train/axle
target, order kind, optional speed limit, and the current sensor revision of
its target. The dispatch request carries the order id, train, axle, the
field-installed sensor revision, and the plan generation the downstream
request refers to.

A work order is consumed once and produces a persistent receipt. Orders,
plans, and receipts survive process restart and remain readable via
`GET /v1/orders`, `GET /v1/status`, and the SQLite store.

### Automatic signal dispatch gate

`POST /v1/dispatch` (and the shared `signal_dispatch.evaluate_dispatch` used by
CLI/HTTP/scenario) enters automatic signal disposition only when every check
passes, in this order:

| Order | Failure reason | Meaning |
|---|---|---|
| 1 | `unknown-order` | No work order with that id |
| 2 | `wrong-axle-scope` | Request train/axle differs from the order's bound target |
| 3 | `stale-sensor-revision` | Field sensor revision differs from the order binding |
| 4 | `plan-not-found` | The order's plan row cannot be read |
| 5 | `plan-not-executable` | Bound plan is inactive or `withheld` |
| 6 | `plan-generation-mismatch` | Request `plan_generation` differs from the order's bound generation |
| 7 | `plan-superseded` | The bound plan is not the newest executable plan of the section |
| 8 | `order-already-consumed` | The order already has a receipt |
| — | `work-order-applied` | All gates passed; receipt persisted and signal action recorded |

Business rejections are returned as HTTP 200 with `"accepted": false` and the
stable reason; malformed requests (missing fields, non-integer revisions) are
HTTP 400 `invalid-request` / `missing-field`. Rejected attempts never consume
an order or write a receipt.

`GET /v1/signals` returns the current executable plan generation/strategy,
the strictest effective speed per target, the still-open orders of the current
plan (`enforceable_orders`), all current-plan orders, and all receipts. Orders
of superseded generations and consumed orders stay in `GET /v1/orders` and
`GET /v1/status` history but are never listed as enforceable.

## HTTP routes

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | Process health |
| GET | `/routes` | Machine-readable route list |
| GET | `/v1/status` | Configuration, diagnosis, plans, orders, claims, signals |
| GET | `/v1/diagnosis` | Current paired diagnoses |
| GET | `/v1/orders` | Work-order history (optional `?plan_id=`) |
| GET | `/v1/signals` | Current enforceable plan/orders and receipts |
| POST | `/v1/config` | Replace section and sensor configuration |
| POST | `/v1/readings` | Ingest primary/retest readings |
| POST | `/v1/plans/issue` | Create a safety plan and work orders (`strategy`: `complete` \| `per-axle`) |
| POST | `/v1/dispatch` | Apply a work order at a train/axle through the full gate |

## Operational entries

- `PYTHONPATH=src python3 -m axlewatch demo` (alias `run`): legacy complete
  chain, including the withheld phase and the final K41 60 dispatch.
- `PYTHONPATH=src python3 -m axlewatch fault-replay [--db PATH]`: the selected
  per-axle blind-zone chain with the full dispatch contrast matrix, ordering
  invariance probe, and SQLite reopen verification; prints one JSON report and
  exits non-zero if any check fails. Without `--db` a fresh temporary SQLite
  file is used.
- `python3 scripts/http_chain_smoke.py [BASE_URL]`: 20-check real-socket HTTP
  chain against a running `serve`.
- `bash scripts/delivery_checks.sh`: full regression + fault-replay + fuzz +
  HTTP smoke, with logs under `docs/evidence/`.
- `PYTHONPATH=src python3 -m axlewatch bench --samples 2000 --runs 3` and
  `... fuzz --seed 11 --turns 16` remain available.
