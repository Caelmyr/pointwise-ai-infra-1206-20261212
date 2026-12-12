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
condition is evaluated against the shifted temperature.

## Work orders and receipts

When all targets are diagnosed, the complete plan may contain:

- `calibration` for a sensor-drift target;
- `axle-speed-limit` with a numeric limit for a hot target;
- no work order for a normal target.

Each work order binds the plan, section, train/axle target, sensor revision, and
speed limit. The dispatch request also carries the installed sensor revision
and plan generation. A work order is consumed once and produces a persistent
receipt.

## HTTP routes

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | Process health |
| GET | `/routes` | Machine-readable route list |
| GET | `/v1/status` | Configuration, diagnosis, plans, orders, claims |
| GET | `/v1/diagnosis` | Current paired diagnoses |
| GET | `/v1/orders` | Work-order history |
| POST | `/v1/config` | Replace section and sensor configuration |
| POST | `/v1/readings` | Ingest primary/retest readings |
| POST | `/v1/plans/issue` | Create a safety plan and work orders |
| POST | `/v1/dispatch` | Apply a work order at a train/axle |
