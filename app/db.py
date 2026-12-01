"""SQLite persistence. The `invitations` row IS the checkpoint: the graph processes one event
to completion, then the new state is committed together with any outbox rows (one
transaction). A crash can only lose an uncommitted event, which is re-read because its
inbound row was never marked processed.

DB-level guards: final_fee <= max_fee, current_offer <= max_fee, status enum,
UNIQUE(run_id, invite_id), outbox idempotency key as PRIMARY KEY.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator, Optional

from .models import InvitationState

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    filename TEXT,
    uploader_email TEXT,
    uploaded_at TEXT NOT NULL,
    started_at TEXT,
    hard_deadline_at TEXT,
    completed_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('PREFLIGHT','RUNNING','PAUSED','REJECTED','COMPLETE')),
    paused_reason TEXT,
    inbox_failures INTEGER NOT NULL DEFAULT 0,
    report_json TEXT
);
CREATE TABLE IF NOT EXISTS invitations (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    invite_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    creator_email TEXT NOT NULL,
    manager_email TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('INVITED','AWAITING_REPLY','NEGOTIATING','AWAITING_CLARIFICATION',
                                           'CONFIRMED','DECLINED','NO_RESPONSE','ESCALATED')),
    standard_fee INTEGER NOT NULL,
    max_fee INTEGER NOT NULL,
    current_offer INTEGER,
    final_fee INTEGER,
    is_final INTEGER NOT NULL DEFAULT 0,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (run_id, invite_id),
    CHECK (final_fee IS NULL OR final_fee <= max_fee),
    CHECK (current_offer IS NULL OR current_offer <= max_fee),
    CHECK (standard_fee <= max_fee),
    CHECK ((status = 'CONFIRMED') = (final_fee IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS outbox (
    key TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    invite_id TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('creator','manager')),
    template TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    approved_amount INTEGER,
    in_reply_to TEXT,
    status TEXT NOT NULL CHECK (status IN ('queued','sent','blocked','failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    provider_message_id TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT
);
CREATE TABLE IF NOT EXISTS inbound (
    message_id TEXT PRIMARY KEY,
    run_id TEXT,
    invite_id TEXT,
    sender TEXT NOT NULL,
    subject TEXT,
    body TEXT,
    in_reply_to TEXT,
    received_at TEXT NOT NULL,
    processed_at TEXT,
    outcome TEXT
);
CREATE TABLE IF NOT EXISTS suppression (
    email TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    source_message_id TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS summaries (
    run_id TEXT NOT NULL,
    manager_email TEXT NOT NULL,
    outbox_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, manager_email)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    invite_id TEXT,
    at TEXT NOT NULL,
    type TEXT NOT NULL,
    detail_json TEXT
);
CREATE TABLE IF NOT EXISTS interpretations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT, invite_id TEXT, message_ids TEXT,
    interpreter TEXT, prompt_version TEXT,
    cleaned_reply TEXT, output_json TEXT, error TEXT, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS idx_outbox_status ON outbox(status);
CREATE INDEX IF NOT EXISTS idx_inbound_unprocessed ON inbound(processed_at);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id);
"""


def iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


class DB:
    def __init__(self, path: str = ":memory:", data: Optional[bytes] = None):
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        if data is not None:
            self.conn.deserialize(data)       # restore a snapshot (see app/snapshot.py)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self.lock:
            return list(self.conn.execute(sql, args))

    def one(self, sql: str, args: tuple = ()) -> Optional[sqlite3.Row]:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    # ---------------------------------------------------------------- invitations
    @staticmethod
    def write_state(c: sqlite3.Connection, s: InvitationState, now: datetime) -> None:
        c.execute(
            """INSERT INTO invitations (run_id, invite_id, seq, creator_email, manager_email, status, standard_fee,
                   max_fee, current_offer, final_fee, is_final, state_json, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(run_id, invite_id) DO UPDATE SET status=excluded.status, current_offer=excluded.current_offer,
                   final_fee=excluded.final_fee, is_final=excluded.is_final, state_json=excluded.state_json,
                   updated_at=excluded.updated_at""",
            (s.run_id, s.invite_id, s.seq, s.creator_email, s.manager_email, s.status, s.standard_fee, s.max_fee,
             s.current_offer, s.final_fee, int(s.is_final), s.model_dump_json(), iso(now)),
        )

    def load_state(self, run_id: str, invite_id: str) -> Optional[InvitationState]:
        r = self.one("SELECT state_json FROM invitations WHERE run_id=? AND invite_id=?", (run_id, invite_id))
        return InvitationState.model_validate_json(r["state_json"]) if r else None

    def run_states(self, run_id: str) -> list[InvitationState]:
        return [InvitationState.model_validate_json(r["state_json"])
                for r in self.q("SELECT state_json FROM invitations WHERE run_id=? ORDER BY seq", (run_id,))]

    # ---------------------------------------------------------------- misc
    @staticmethod
    def add_event(c: sqlite3.Connection, run_id: Optional[str], invite_id: Optional[str], at: datetime,
                  type_: str, detail: Any = None) -> None:
        c.execute("INSERT INTO events (run_id, invite_id, at, type, detail_json) VALUES (?,?,?,?,?)",
                  (run_id, invite_id, iso(at), type_, json.dumps(detail, default=str) if detail is not None else None))

    def to_bytes(self) -> bytes:
        with self.lock:
            return self.conn.serialize()

    def is_suppressed(self, email: str) -> bool:
        return self.one("SELECT 1 FROM suppression WHERE email=?", (email.strip().lower(),)) is not None

    def suppressed_emails(self) -> list[str]:
        return [r["email"] for r in self.q("SELECT email FROM suppression")]

    def run(self, run_id: str) -> Optional[sqlite3.Row]:
        return self.one("SELECT * FROM runs WHERE run_id=?", (run_id,))
