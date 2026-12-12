"""Transactional persistence for the axle safety workflow."""
from contextlib import contextmanager
from pathlib import Path
import json
import sqlite3
from typing import Any, Iterable, Iterator

from axlewatch.runlog_ingest import Measurement

from .contracts import (
    ClaimError,
    ClaimReceipt,
    StoredPlan,
    WorkOrder,
    plan_identity,
)


SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS measurements (
    sample_key TEXT NOT NULL,
    evidence_revision INTEGER NOT NULL,
    target TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(sample_key, evidence_revision)
);
CREATE TABLE IF NOT EXISTS settings (
    name TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
    generation INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT UNIQUE NOT NULL,
    section_id TEXT NOT NULL,
    diagnosis_digest TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_orders (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT UNIQUE NOT NULL,
    plan_id TEXT NOT NULL,
    target TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claims (
    receipt_id TEXT PRIMARY KEY,
    order_id TEXT UNIQUE NOT NULL,
    plan_id TEXT NOT NULL,
    train_id TEXT NOT NULL,
    axle_id TEXT NOT NULL,
    sensor_revision INTEGER NOT NULL,
    plan_generation INTEGER NOT NULL
);
"""


class WorkOrderStore:
    def __init__(self, path: str = ":memory:"):
        self.path = path
        if path != ":memory:":
            Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(SCHEMA)

    def close(self):
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            yield self.connection
        except Exception:
            self.connection.rollback()
            raise
        else:
            self.connection.commit()

    def save_measurements(self, rows: Iterable[Measurement]) -> int:
        changed = 0
        with self.transaction() as connection:
            for row in rows:
                text = row.canonical_text()
                prior = connection.execute(
                    "SELECT payload FROM measurements WHERE sample_key=? AND evidence_revision=?",
                    (row.key, row.evidence_revision),
                ).fetchone()
                if prior is None:
                    connection.execute(
                        "INSERT INTO measurements VALUES(?,?,?,?)",
                        (row.key, row.evidence_revision, row.target, text),
                    )
                    changed += 1
                elif prior["payload"] != text:
                    raise ClaimError(
                        f"conflicting evidence {row.key} revision {row.evidence_revision}"
                    )
        return changed

    def measurements(self) -> tuple[Measurement, ...]:
        rows = self.connection.execute(
            "SELECT payload FROM measurements ORDER BY sample_key,evidence_revision"
        )
        return tuple(
            Measurement.parse(json.loads(row["payload"])) for row in rows
        )

    def set_setting(self, name: str, value: Any) -> Any:
        payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO settings(name,payload) VALUES(?,?) "
                "ON CONFLICT(name) DO UPDATE SET payload=excluded.payload",
                (name, payload),
            )
        return value

    def setting(self, name: str, default: Any = None) -> Any:
        row = self.connection.execute(
            "SELECT payload FROM settings WHERE name=?", (name,)
        ).fetchone()
        return default if row is None else json.loads(row["payload"])

    def insert_plan(
        self,
        section_id: str,
        payload: dict[str, Any],
    ) -> StoredPlan:
        identity = plan_identity(section_id, str(payload["diagnosis_digest"]), payload)
        with self.transaction() as connection:
            prior = connection.execute(
                "SELECT payload FROM plans WHERE plan_id=?", (identity,)
            ).fetchone()
            if prior is not None:
                return self._plan_from_row(prior["payload"])
            cursor = connection.execute(
                "INSERT INTO plans(plan_id,section_id,diagnosis_digest,payload) "
                "VALUES(?,?,?,?)",
                (
                    identity,
                    section_id,
                    str(payload["diagnosis_digest"]),
                    "{}",
                ),
            )
            generation = int(cursor.lastrowid)
            record = {
                **payload,
                "plan_id": identity,
                "section_id": section_id,
                "generation": generation,
            }
            encoded = json.dumps(record, ensure_ascii=False, sort_keys=True)
            connection.execute(
                "UPDATE plans SET payload=? WHERE plan_id=?", (encoded, identity)
            )
        return self._plan_from_row(encoded)

    def plan(self, plan_id: str) -> StoredPlan:
        row = self.connection.execute(
            "SELECT payload FROM plans WHERE plan_id=?", (plan_id,)
        ).fetchone()
        if row is None:
            raise ClaimError("unknown safety plan")
        return self._plan_from_row(row["payload"])

    def plans(self, section_id: str | None = None) -> tuple[StoredPlan, ...]:
        query = "SELECT payload FROM plans"
        args: tuple[Any, ...] = ()
        if section_id is not None:
            query += " WHERE section_id=?"
            args = (section_id,)
        query += " ORDER BY generation"
        return tuple(
            self._plan_from_row(row["payload"])
            for row in self.connection.execute(query, args)
        )

    def active_plan(self, section_id: str) -> StoredPlan | None:
        rows = [
            plan for plan in self.plans(section_id)
            if plan.active and plan.mode != "withheld"
        ]
        return rows[-1] if rows else None

    def current_executable_plan(self, section_id: str) -> StoredPlan | None:
        """Newest plan in the section that may authorize automatic dispatch.

        A later issued plan (new generation) supersedes every earlier plan,
        including earlier active plans whose orders remain in history.
        Withheld plans never authorize orders.
        """
        return self.active_plan(section_id)

    def insert_order(self, order: WorkOrder) -> WorkOrder:
        with self.transaction() as connection:
            prior = connection.execute(
                "SELECT payload,status,sequence FROM work_orders WHERE order_id=?",
                (order.order_id,),
            ).fetchone()
            if prior is not None:
                return self._order_from_row(prior["payload"], prior["sequence"], prior["status"])
            cursor = connection.execute(
                "INSERT INTO work_orders(order_id,plan_id,target,payload,status) "
                "VALUES(?,?,?,?,?)",
                (
                    order.order_id,
                    order.plan_id,
                    order.target,
                    json.dumps(order.payload(), ensure_ascii=False, sort_keys=True),
                    order.status,
                ),
            )
            sequence = int(cursor.lastrowid)
        return WorkOrder(
            order.order_id,
            order.plan_id,
            order.section_id,
            order.target,
            order.kind,
            order.speed_limit,
            order.sensor_revision,
            order.status,
            sequence,
        )

    def order(self, order_id: str) -> WorkOrder:
        row = self.connection.execute(
            "SELECT payload,sequence,status FROM work_orders WHERE order_id=?",
            (order_id,),
        ).fetchone()
        if row is None:
            raise ClaimError("unknown work order")
        return self._order_from_row(row["payload"], row["sequence"], row["status"])

    def orders(self, plan_id: str | None = None) -> tuple[WorkOrder, ...]:
        query = "SELECT payload,sequence,status FROM work_orders"
        args: tuple[Any, ...] = ()
        if plan_id is not None:
            query += " WHERE plan_id=?"
            args = (plan_id,)
        query += " ORDER BY sequence"
        return tuple(
            self._order_from_row(row["payload"], row["sequence"], row["status"])
            for row in self.connection.execute(query, args)
        )

    def consume(self, order_id: str, train_id: str, axle_id: str) -> ClaimReceipt:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT payload,status FROM work_orders WHERE order_id=?",
                (order_id,),
            ).fetchone()
            if row is None:
                raise ClaimError("unknown work order")
            if row["status"] != "open":
                raise ClaimError("work order already consumed")
            order = json.loads(row["payload"])
            plan = connection.execute(
                "SELECT generation FROM plans WHERE plan_id=?", (order["plan_id"],)
            ).fetchone()
            receipt_id = hashlib_text(order_id, train_id, axle_id, plan["generation"])
            connection.execute(
                "UPDATE work_orders SET status='consumed' WHERE order_id=?", (order_id,)
            )
            connection.execute(
                "INSERT INTO claims VALUES(?,?,?,?,?,?,?)",
                (
                    receipt_id,
                    order_id,
                    order["plan_id"],
                    train_id,
                    axle_id,
                    order["sensor_revision"],
                    plan["generation"],
                ),
            )
        return ClaimReceipt(
            receipt_id,
            order_id,
            order["plan_id"],
            train_id,
            axle_id,
            order["sensor_revision"],
            plan["generation"],
        )

    def claims(self) -> tuple[ClaimReceipt, ...]:
        rows = self.connection.execute("SELECT * FROM claims ORDER BY rowid")
        return tuple(
            ClaimReceipt(
                row["receipt_id"],
                row["order_id"],
                row["plan_id"],
                row["train_id"],
                row["axle_id"],
                row["sensor_revision"],
                row["plan_generation"],
            )
            for row in rows
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "measurement_count": len(self.measurements()),
            "plans": [plan.view() for plan in self.plans()],
            "orders": [order.payload() for order in self.orders()],
            "claims": [claim.payload() for claim in self.claims()],
        }

    @staticmethod
    def _plan_from_row(payload: str) -> StoredPlan:
        content = json.loads(payload)
        return StoredPlan(
            content["plan_id"],
            content.get("section_id", ""),
            content["mode"],
            bool(content["active"]),
            content["diagnosis_digest"],
            int(content["rule_version"]),
            int(content["generation"]),
            content,
        )

    @staticmethod
    def _order_from_row(payload: str, sequence: int, status: str) -> WorkOrder:
        content = json.loads(payload)
        return WorkOrder(
            content["order_id"],
            content["plan_id"],
            content.get("section_id", ""),
            content["target"],
            content["kind"],
            content.get("speed_limit"),
            int(content["sensor_revision"]),
            status,
            sequence,
        )


def hashlib_text(order_id: str, train_id: str, axle_id: str, generation: int) -> str:
    from hashlib import sha256

    material = "\0".join((order_id, train_id, axle_id, str(generation)))
    return sha256(material.encode("utf-8")).hexdigest()
