"""Campaign storage in Postgres (Neon on Vercel).

When DATABASE_URL (or POSTGRES_URL) is set, every campaign is stored in the database:
- `campaigns`: one row per campaign, with summary columns (title, status, counts, budget),
  the full dashboard view as JSON, and the engine's complete state as a compressed blob.
  A `version` column prevents two simultaneous actions from overwriting each other.
- `campaign_invitations` and `campaign_emails`: readable copies of each creator's status and
  every email, refreshed on each save, so the data can be browsed and queried in Neon directly.

Each request loads the campaign, applies one action with the same engine as everywhere else,
and saves it back in one transaction. That is what makes it work on serverless hosts, where
each request may run on a different machine.
"""
from __future__ import annotations

import json
import os
import threading
import time
import zlib
from contextlib import contextmanager
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    filename      TEXT,
    status        TEXT NOT NULL,
    creators      INTEGER NOT NULL DEFAULT 0,
    confirmed     INTEGER NOT NULL DEFAULT 0,
    needs_you     INTEGER NOT NULL DEFAULT 0,
    committed_inr BIGINT NOT NULL DEFAULT 0,
    groups        JSONB NOT NULL DEFAULT '{}'::jsonb,
    view          JSONB NOT NULL,
    state         BYTEA NOT NULL,
    version       INTEGER NOT NULL DEFAULT 1,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS campaigns_updated ON campaigns (updated_at DESC);
CREATE TABLE IF NOT EXISTS campaign_invitations (
    campaign_id   TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    invite_id     TEXT NOT NULL,
    seq           INTEGER NOT NULL,
    creator_id    TEXT, creator_name TEXT, creator_email TEXT, manager_email TEXT,
    campaign      TEXT, deliverables TEXT, post_deadline DATE,
    standard_fee  INTEGER NOT NULL, max_fee INTEGER NOT NULL,
    status        TEXT NOT NULL, asked_fee INTEGER, final_fee INTEGER, reason TEXT, emails_sent INTEGER,
    PRIMARY KEY (campaign_id, invite_id),
    CHECK (final_fee IS NULL OR final_fee <= max_fee)
);
CREATE TABLE IF NOT EXISTS do_not_contact (
    email       TEXT PRIMARY KEY,
    reason      TEXT NOT NULL,
    campaign_id TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sync_runs (
    id          BIGSERIAL PRIMARY KEY,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    source      TEXT NOT NULL,
    inbox       TEXT,
    new_replies INTEGER NOT NULL DEFAULT 0,
    campaigns   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS sync_runs_at ON sync_runs (at DESC);
CREATE TABLE IF NOT EXISTS campaign_emails (
    campaign_id   TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    n             INTEGER NOT NULL,
    sent_at       TIMESTAMPTZ, recipient TEXT, kind TEXT, template TEXT, invite_id TEXT,
    subject       TEXT, body TEXT, status TEXT,
    PRIMARY KEY (campaign_id, n)
);
"""


class StoreError(Exception):
    pass


class ConflictError(StoreError):
    pass


def database_url() -> Optional[str]:
    for k in ("DATABASE_URL", "POSTGRES_URL", "NEON_DATABASE_URL"):
        v = os.environ.get(k)
        if v and v.startswith(("postgres://", "postgresql://")):
            return v
    return None


class PostgresStore:
    kind = "database"

    def __init__(self, url: str):
        import psycopg  # imported lazily: only needed when a database is configured

        self._psycopg = psycopg
        self.url = url
        self._ready = False
        self._cached = None                 # one connection, reused while this server instance is warm
        self._lock = threading.Lock()
        self._used = 0.0

    def _connect(self):
        try:
            return self._psycopg.connect(self.url, connect_timeout=10, autocommit=True)
        except Exception as exc:
            raise StoreError(f"Can't reach the campaign database ({type(exc).__name__}). Please try again.") from exc

    @contextmanager
    def _conn(self):
        """A transaction on a connection that is reused while this server instance stays warm.
        Opening a new TLS connection to Neon costs several round trips; a connection idle for a while
        is checked first and replaced if the server dropped it."""
        with self._lock:
            c = self._cached
            if c is not None and (c.closed or c.broken or time.monotonic() - self._used > 20):
                try:
                    c.execute("SELECT 1")
                except Exception:
                    try:
                        c.close()
                    except Exception:
                        pass
                    c = None
            if c is None:
                c = self._cached = self._connect()
            try:
                with c.transaction():
                    yield c
            except self._psycopg.OperationalError as exc:
                self._cached = None
                try:
                    c.close()
                except Exception:
                    pass
                raise StoreError("Lost the connection to the campaign database. Please try again.") from exc
            finally:
                self._used = time.monotonic()

    def ensure_schema(self) -> None:
        if self._ready:
            return
        with self._conn() as c:
            c.execute("SELECT pg_advisory_xact_lock(4242001)")   # concurrent cold starts create it once
            c.execute(SCHEMA)
        self._ready = True

    # ---------------------------------------------------------------- reads
    def list(self, limit: int = 50) -> list[dict]:
        self.ensure_schema()
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, title, filename, status, groups, committed_inr, updated_at FROM campaigns "
                "ORDER BY updated_at DESC LIMIT %s", (limit,)).fetchall()
        return [{"id": r[0], "title": r[1], "file": r[2], "status": r[3], "groups": r[4], "committed": r[5],
                 "updated": r[6].isoformat()} for r in rows]

    def ids_with_status(self, statuses: tuple[str, ...]) -> list[str]:
        self.ensure_schema()
        with self._conn() as c:
            return [r[0] for r in c.execute("SELECT id FROM campaigns WHERE status = ANY(%s) ORDER BY updated_at",
                                            (list(statuses),)).fetchall()]

    def get(self, cid: str) -> Optional[tuple[bytes, int, dict]]:
        """(engine state bytes, version, view) or None."""
        self.ensure_schema()
        with self._conn() as c:
            r = c.execute("SELECT state, version, view FROM campaigns WHERE id=%s", (cid,)).fetchone()
        if r is None:
            return None
        return zlib.decompress(bytes(r[0])), r[1], r[2]

    # ---------------------------------------------------------------- writes
    def save(self, cid: str, state: bytes, view: dict, version: Optional[int]) -> int:
        """Insert (version None) or update if the stored version still matches. Returns the new version."""
        self.ensure_schema()
        blob = zlib.compress(state, 9)
        g = view.get("groups") or {}
        cols = (view.get("title") or "Campaign", view.get("filename"), view["status"], g.get("total", 0),
                g.get("confirmed", 0), g.get("needs_you", 0), (view.get("budget") or {}).get("committed", 0),
                json.dumps(g), json.dumps(view, default=str), blob)
        with self._conn() as c:
            if version is None:
                c.execute("INSERT INTO campaigns (title, filename, status, creators, confirmed, needs_you, committed_inr, "
                          "groups, view, state, id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", (*cols, cid))
                new_version = 1
            else:
                r = c.execute("UPDATE campaigns SET title=%s, filename=%s, status=%s, creators=%s, confirmed=%s, needs_you=%s, "
                              "committed_inr=%s, groups=%s, view=%s, state=%s, version=version+1, updated_at=now() "
                              "WHERE id=%s AND version=%s RETURNING version", (*cols, cid, version)).fetchone()
                if r is None:
                    raise ConflictError("This campaign was changed by another action at the same moment. "
                                        "The latest version has been loaded; please try again.")
                new_version = r[0]
            c.execute("DELETE FROM campaign_invitations WHERE campaign_id=%s", (cid,))
            c.execute("DELETE FROM campaign_emails WHERE campaign_id=%s", (cid,))
            with c.cursor() as cur:
                cur.executemany(
                    "INSERT INTO campaign_invitations VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    [(cid, x["invite_id"], i, x["creator_id"], x["name"], x["email"], x["manager_email"], x["campaign"],
                      x["deliverables"], x["deadline"], x["standard_fee"], x["max_fee"], x["status"], x["asked"],
                      x["final_fee"], x["reason"], x["emails_sent"]) for i, x in enumerate(view.get("creators", []))])
                cur.executemany(
                    "INSERT INTO campaign_emails VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    [(cid, i, e["at"], e["to"], e["kind"], e["template"], e.get("invite_id"), e["subject"], e["body"],
                      e["status"]) for i, e in enumerate(view.get("all_emails", []))])
        return new_version

    def do_not_contact(self) -> list[tuple[str, str]]:
        """Every address that asked not to be emailed, across all campaigns."""
        self.ensure_schema()
        with self._conn() as c:
            return [(r[0], r[1]) for r in c.execute("SELECT email, reason FROM do_not_contact").fetchall()]

    def add_do_not_contact(self, rows: list[tuple[str, str]], cid: str) -> None:
        if not rows:
            return
        self.ensure_schema()
        with self._conn() as c, c.cursor() as cur:
            cur.executemany("INSERT INTO do_not_contact (email, reason, campaign_id) VALUES (%s,%s,%s) "
                            "ON CONFLICT (email) DO NOTHING", [(e.lower(), r, cid) for e, r in rows])

    def log_sync(self, source: str, result: dict) -> None:
        """Record one inbox check, so the dashboard can show that the scheduler is running."""
        self.ensure_schema()
        with self._conn() as c:
            c.execute("INSERT INTO sync_runs (source, inbox, new_replies, campaigns) VALUES (%s,%s,%s,%s)",
                      (source, str(result.get("inbox"))[:300], int(result.get("new_replies") or 0), int(result.get("campaigns") or 0)))
            c.execute("DELETE FROM sync_runs WHERE at < now() - interval '3 days'")

    def recent_syncs(self, limit: int = 20) -> list[dict]:
        self.ensure_schema()
        with self._conn() as c:
            rows = c.execute("SELECT at, source, inbox, new_replies, campaigns FROM sync_runs ORDER BY at DESC LIMIT %s",
                             (limit,)).fetchall()
        return [{"at": r[0].isoformat(), "source": r[1], "inbox": r[2], "new_replies": r[3], "campaigns": r[4]} for r in rows]

    def delete(self, cid: str) -> bool:
        self.ensure_schema()
        with self._conn() as c:
            return c.execute("DELETE FROM campaigns WHERE id=%s", (cid,)).rowcount > 0


def make_store() -> Optional[PostgresStore]:
    url = database_url()
    return PostgresStore(url) if url else None
