"""Campaign snapshots: the whole campaign (database, mailbox, clock) as one signed, compressed
string that the browser keeps and sends back with each action.

Why: on serverless hosts (Vercel) two clicks can land on two different servers with no shared
disk. With a snapshot, every request carries its own campaign, so the dashboard works
reliably without an external database. The snapshot is HMAC-signed so it cannot be edited in
the browser, and the database constraints and pre-send guard still apply on every action.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import zlib
from datetime import datetime
from typing import Optional

from .clock import ManualClock, utcnow
from .config import Settings
from .db import DB
from .email_provider import SandboxEmailProvider
from .engine import Engine
from .interpreter import make_interpreter

MAX_SNAPSHOT_CHARS = 3_000_000


class SnapshotError(Exception):
    pass


def _secret() -> bytes:
    return (os.environ.get("SNAPSHOT_SECRET") or "glowleaf-sandbox-snapshot-key").encode()


def new_engine(settings: Optional[Settings] = None, data: Optional[bytes] = None, live: bool = False,
               smtp=None) -> Engine:
    """An engine for one campaign. Sandbox: simulated mailbox and a simulated clock that only moves
    when told. Live: real emails through `smtp`, the real clock, and no automatic creators."""
    s = settings or Settings.from_env()
    s = Settings(**{**s.__dict__, "DATABASE_PATH": ":memory:", "SEND_RETRY_DELAYS": "0,0,0" if not live else "1,2",
                    "CLOCK": "manual", "WORKER_ENABLED": False,
                    **({} if live else {"EMAIL_PROVIDER": "sandbox", "MODE": "sandbox"})})
    db = DB(":memory:", data=data)
    if data is not None:
        db.conn.executescript(__import__("app.db", fromlist=["SCHEMA"]).SCHEMA)   # forward-compatible schema
    if live:
        from .email_provider import LiveCampaignProvider, SMTPIMAPProvider
        provider = LiveCampaignProvider(smtp or SMTPIMAPProvider(s))
        clock = ManualClock(utcnow())
    else:
        provider = SandboxEmailProvider(db, s.EMAIL_FROM_ADDRESS)
        row = db.one("SELECT value FROM meta WHERE key='clock'")
        clock = ManualClock(datetime.fromisoformat(row["value"])) if row else ManualClock(utcnow())
    import time as _time
    eng = Engine(s, db, provider, make_interpreter(s), clock, sleep=(_time.sleep if live else (lambda _: None)))
    if live:
        eng.auto_creators = False      # real people reply by real email
    return eng


def state_bytes(engine: Engine) -> bytes:
    """The engine's whole state (database + mailbox + clock) as raw bytes."""
    with engine.db.tx() as c:
        c.execute("INSERT INTO meta (key, value) VALUES ('clock', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (engine.clock.now().isoformat(),))
    return engine.db.to_bytes()


def dump(engine: Engine) -> str:
    raw = zlib.compress(state_bytes(engine), 9)
    sig = hmac.new(_secret(), raw, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(sig + raw).decode()


def load(snapshot: str, settings: Optional[Settings] = None) -> Engine:
    if not snapshot or len(snapshot) > MAX_SNAPSHOT_CHARS:
        raise SnapshotError("Campaign data is missing or too large. Please start the campaign again.")
    try:
        blob = base64.urlsafe_b64decode(snapshot.encode())
        sig, raw = blob[:16], blob[16:]
    except Exception:
        raise SnapshotError("Campaign data is unreadable. Please start the campaign again.")
    if not hmac.compare_digest(sig, hmac.new(_secret(), raw, hashlib.sha256).digest()[:16]):
        raise SnapshotError("Campaign data failed its integrity check (it was changed or comes from another server).")
    try:
        data = zlib.decompress(raw)
    except zlib.error:
        raise SnapshotError("Campaign data is corrupted. Please start the campaign again.")
    return new_engine(settings, data)
