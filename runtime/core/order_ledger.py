"""Local SQLite receipts for the synthetic broker rehearsal."""

from contextlib import closing, contextmanager
import json
import sqlite3

from runtime.core.common import DIGEST, encoded


SCHEMA = """
CREATE TABLE rehearsal (reference BLOB NOT NULL);
CREATE TABLE approvals (
    plan_sha256 TEXT PRIMARY KEY, scope BLOB NOT NULL, granted_at TEXT NOT NULL, revoked_at TEXT
);
CREATE TABLE intents (
    client_id TEXT PRIMARY KEY, payload BLOB NOT NULL, submitted_at TEXT NOT NULL
);
CREATE TABLE checkpoints (
    at TEXT PRIMARY KEY, audit BLOB NOT NULL, broker_state BLOB NOT NULL
);
"""


def directory(root, identity):
    if not isinstance(identity, str) or not DIGEST.fullmatch(identity):
        raise ValueError("expected a full rehearsal ID")
    return root / "rehearsals" / "sqlite" / identity


@contextmanager
def connect(folder, *, reference=None):
    file = folder / "ledger.sqlite3"
    uri = file.as_uri() + ("?mode=ro" if reference is None else "?mode=rwc")
    with closing(sqlite3.connect(uri, uri=True)) as db:
        version, = db.execute("PRAGMA user_version").fetchone()
        if reference is not None and version == 0:
            db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            with db:
                db.execute("INSERT INTO rehearsal VALUES (?)", (encoded(reference),))
                db.execute("PRAGMA user_version = 1")
            version = 1
        if version != 1:
            raise ValueError("unsupported rehearsal ledger schema")
        if reference is not None:
            saved, = db.execute("SELECT reference FROM rehearsal").fetchone()
            if json.loads(saved) != reference:
                raise ValueError("rehearsal ledger identity mismatch")
        yield db


def as_of(db, *, at=None):
    checkpoints = db.execute("SELECT audit, broker_state FROM checkpoints WHERE at <= ? ORDER BY at",
                             (at or "9999",)).fetchall()
    intents = db.execute("SELECT client_id, payload FROM intents WHERE submitted_at <= ? ORDER BY client_id",
                         (at or "9999",)).fetchall()
    return {
        "audit": [json.loads(audit) for audit, _ in checkpoints],
        "ledger": json.loads(checkpoints[-1][1]) if checkpoints else {"orders": {}, "positions": {}, "pending": {}},
        "intents": {key: json.loads(payload) for key, payload in intents},
    }


def status(root, identity, plan_id, at):
    with connect(directory(root.resolve(), identity)) as db, db:
        db.execute("BEGIN")
        reference, = db.execute("SELECT reference FROM rehearsal").fetchone()
        reference = json.loads(reference)
        if reference.get("plan_id") != plan_id:
            raise ValueError("rehearsal does not reference this frozen MNF plan")
        state = as_of(db, at=at)
        approvals = []
        for scope, granted, revoked in db.execute(
                "SELECT scope, granted_at, revoked_at FROM approvals WHERE granted_at <= ? ORDER BY plan_sha256", (at,)):
            scope = json.loads(scope)
            revoked = revoked if revoked and revoked <= at else None
            approvals.append({"scope": scope, "granted_at": granted, "revoked_at": revoked})
    last = state["audit"][-1] if state["audit"] else None
    receipts = state["ledger"]["orders"]
    return {
        "rehearsal_id": identity, "execution": "fake_broker", "reference": reference,
        "checkpoint": last, "broker_state": state["ledger"], "approvals": approvals, "order_authorized": False,
        "unconfirmed_intents": sorted(state["intents"].keys() - receipts.keys()),
    }
