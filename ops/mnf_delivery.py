"""SQLite delivery receipts. A claimed delivery remains uncertain after a crash."""

from contextlib import closing
import sqlite3
import time


class DeliveryQueue:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS delivery (
                id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL DEFAULT 0,
                message_id INTEGER
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS intraday_notice (
                day TEXT NOT NULL, chat_id TEXT NOT NULL, state TEXT NOT NULL, revision INTEGER NOT NULL,
                PRIMARY KEY(day, chat_id)
            )""")

    def enqueue(self, key, chat_id, text):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO delivery(id, chat_id, text, status) VALUES (?, ?, ?, 'pending')",
                       (key, chat_id, text))

    def status(self, key):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT status FROM delivery WHERE id = ?", (key,)).fetchone()
        return row[0] if row else None

    def activity(self, chat_id, day):
        with closing(sqlite3.connect(self.path)) as db:
            return dict(db.execute("""SELECT status, count(*) FROM delivery
                WHERE chat_id = ? AND (text LIKE ? OR text LIKE ?) GROUP BY status""",
                                   (chat_id, f"{day} · %", f"MNF {day} %")))

    def transition(self, day, chat_id, state, text):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT state, revision FROM intraday_notice WHERE day = ? AND chat_id = ?",
                               (day, chat_id)).fetchone()
            if (prior is None and state == "[]") or (prior and prior[0] == state):
                return
            revision = prior[1] + 1 if prior else 1
            db.execute("INSERT OR REPLACE INTO intraday_notice VALUES (?, ?, ?, ?)", (day, chat_id, state, revision))
            db.execute("UPDATE delivery SET status = 'expired' WHERE chat_id = ? AND id LIKE ? AND status = 'pending'",
                       (chat_id, f"intraday:{day}:{chat_id}:%"))
            if text:
                db.execute("INSERT INTO delivery(id, chat_id, text, status) VALUES (?, ?, ?, 'pending')",
                           (f"intraday:{day}:{chat_id}:{revision}", chat_id, text))

    def claim(self, chat_id, *, now=None):
        now = int(time.time()) if now is None else now
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute("""UPDATE delivery SET status = 'uncertain', attempts = attempts + 1
                WHERE id = (SELECT id FROM delivery WHERE chat_id = ? AND status = 'pending' AND due <= ?
                            ORDER BY rowid LIMIT 1)
                RETURNING id, chat_id, text, attempts""", (chat_id, now)).fetchone()
        return dict(zip(("id", "chat_id", "text", "attempt"), row)) if row else None

    def finish(self, chat_id, key, attempt, status, *, message_id=None, retry_after=60, now=None):
        if status not in {"sent", "rejected", "retry"}:
            raise ValueError("invalid delivery outcome")
        if status == "sent" and (type(message_id) is not int or message_id < 1):
            raise ValueError("missing Telegram message ID")
        if type(attempt) is not int or attempt < 1 or type(retry_after) is not int or retry_after < 1:
            raise ValueError("invalid retry receipt")
        now = int(time.time()) if now is None else now
        if status == "retry":
            status = "pending" if attempt < 3 else "rejected"
        with closing(sqlite3.connect(self.path)) as db, db:
            update = db.execute("""UPDATE delivery SET status = ?, due = ?, message_id = ?
                WHERE id = ? AND chat_id = ? AND status = 'uncertain' AND attempts = ?""",
                (status, now + retry_after, message_id, key, chat_id, attempt))
            if update.rowcount != 1:
                raise ValueError("delivery claim is absent or changed")
        return status
