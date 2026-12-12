# Axlewatch

## Local Python

Python 3.11 and the standard library are sufficient. Run from this directory.

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
PYTHONPATH=src python3 -m axlewatch demo
PYTHONPATH=src python3 -m axlewatch fuzz --seed 11 --turns 16
PYTHONPATH=src python3 -m axlewatch bench --samples 2000 --runs 3
```

The demo loads primary and independent retest temperatures for three axles. It
shows that the complete safety plan is withheld while `K58/ax3` lacks a retest,
then adds the retest, issues three work orders, and applies the 60 km/h axle
restriction to signal control. Use `--db ./rail.db` to keep state.

## Operations

```bash
PYTHONPATH=src python3 -m axlewatch --db ./rail.db serve --port 24424
curl -fsS http://127.0.0.1:24424/healthz
curl -fsS http://127.0.0.1:24424/routes
curl -fsS http://127.0.0.1:24424/v1/diagnosis
```

`POST /v1/readings`, `POST /v1/plans/issue`, and `POST /v1/dispatch` use the
same application service as the CLI. See [the input and state
contract](docs/SPEC.md) and [the implementation design](docs/DESIGN.md).

The current product completes safety planning only after every configured axle
has both a primary and retest series. A partial observation set remains visible
as a blind diagnosis but does not create automatic work orders.

## Optional Docker

```bash
docker compose up --build
```
