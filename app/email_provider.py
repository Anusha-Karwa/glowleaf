"""Email providers behind one interface, so swapping providers is config, not a rewrite.

- `SandboxEmailProvider`: an in-database mailbox. Every outgoing email lands in
  `sandbox_mail`; simulated creators reply by inserting inbound messages. Supports failure
  injection (429s, bounces, inbox auth loss) for tests.
- `SMTPIMAPProvider`: real mail over SMTP (send) and IMAP (read).
"""
from __future__ import annotations

import email as email_lib
import email.utils
import imaplib
import re
import smtplib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from typing import Optional, Protocol

from .db import DB, iso


class TransientSendError(Exception):
    """Timeout, 429, 5xx: worth retrying."""


class PermanentSendError(Exception):
    """Bounce / invalid address: retrying changes nothing."""


class TransientInboxError(Exception):
    pass


class PermanentInboxError(Exception):
    """Auth revoked or mailbox gone: we can no longer see replies (or opt-outs)."""


@dataclass
class InboundEmail:
    message_id: str
    sender: str
    subject: str
    body: str
    received_at: datetime
    in_reply_to: Optional[str] = None
    references: list[str] = field(default_factory=list)
    auto_submitted: bool = False
    uid: Optional[str] = None          # IMAP UID, so the message can be marked read once processed
    is_bounce: bool = False            # a delivery failure notice (mailer-daemon)


class EmailProvider(Protocol):
    def send(self, *, to: str, subject: str, body: str, in_reply_to: Optional[str], now: datetime,
             idempotency_key: str) -> str:
        """Send one email. Returns the provider message id, or raises Transient/PermanentSendError.
        A provider that supports idempotency keys returns the original id for a repeated key."""

    def fetch_new(self, now: datetime) -> list[InboundEmail]:
        """New inbound messages since the last call. Raises Transient/PermanentInboxError."""


SANDBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS sandbox_mail (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    direction TEXT NOT NULL CHECK (direction IN ('out','in')),
    message_id TEXT UNIQUE NOT NULL,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    in_reply_to TEXT,
    idempotency_key TEXT UNIQUE,
    auto_submitted INTEGER NOT NULL DEFAULT 0,
    at TEXT NOT NULL,
    fetched INTEGER NOT NULL DEFAULT 0
);
"""


class SandboxEmailProvider:
    def __init__(self, db: DB, from_address: str):
        self.db = db
        self.from_address = from_address
        db.conn.executescript(SANDBOX_SCHEMA)
        # failure injection (tests / demos)
        self.transient_failures: dict[str, int] = {}     # recipient -> number of 429s before success
        self.bounce: set[str] = set()                     # recipients that hard-bounce
        self.inbox_mode: str = "ok"                       # ok | transient | revoked
        self.send_attempts: list[str] = []

    def send(self, *, to: str, subject: str, body: str, in_reply_to: Optional[str], now: datetime,
             idempotency_key: str) -> str:
        to = to.strip().lower()
        existing = self.db.one("SELECT message_id FROM sandbox_mail WHERE idempotency_key=?", (idempotency_key,))
        if existing:
            return existing["message_id"]   # same key = same email; never delivered twice
        self.send_attempts.append(to)
        if self.transient_failures.get(to, 0) > 0:
            self.transient_failures[to] -= 1
            raise TransientSendError("429 Too Many Requests (sandbox)")
        if to in self.bounce:
            raise PermanentSendError("550 mailbox unavailable (sandbox bounce)")
        mid = f"<{uuid.uuid4().hex}@glowleaf.sandbox>"
        with self.db.lock:
            self.db.conn.execute(
                "INSERT INTO sandbox_mail (direction, message_id, sender, recipient, subject, body, in_reply_to, "
                "idempotency_key, at) VALUES ('out',?,?,?,?,?,?,?,?)",
                (mid, self.from_address, to, subject, body, in_reply_to, idempotency_key, iso(now)))
        return mid

    def deliver_inbound(self, *, sender: str, subject: str, body: str, now: datetime,
                        in_reply_to: Optional[str] = None, auto_submitted: bool = False,
                        message_id: Optional[str] = None) -> str:
        """What a creator 'replying' looks like in the sandbox."""
        mid = message_id or f"<{uuid.uuid4().hex}@creator.sandbox>"
        with self.db.lock:
            self.db.conn.execute(
                "INSERT INTO sandbox_mail (direction, message_id, sender, recipient, subject, body, in_reply_to, "
                "auto_submitted, at) VALUES ('in',?,?,?,?,?,?,?,?)",
                (mid, sender.strip().lower(), self.from_address, subject, body, in_reply_to, int(auto_submitted), iso(now)))
        return mid

    def fetch_new(self, now: datetime) -> list[InboundEmail]:
        if self.inbox_mode == "revoked":
            raise PermanentInboxError("IMAP auth revoked (sandbox)")
        if self.inbox_mode == "transient":
            raise TransientInboxError("inbox timeout (sandbox)")
        with self.db.lock:
            rows = list(self.db.conn.execute(
                "SELECT * FROM sandbox_mail WHERE direction='in' AND fetched=0 ORDER BY id"))
            if rows:
                self.db.conn.execute(f"UPDATE sandbox_mail SET fetched=1 WHERE id IN ({','.join(str(r['id']) for r in rows)})")
        return [InboundEmail(message_id=r["message_id"], sender=r["sender"], subject=r["subject"], body=r["body"],
                             received_at=datetime.fromisoformat(r["at"]), in_reply_to=r["in_reply_to"],
                             references=[r["in_reply_to"]] if r["in_reply_to"] else [],
                             auto_submitted=bool(r["auto_submitted"]))
                for r in rows]

    def mailbox(self, address: Optional[str] = None, direction: str = "out") -> list[dict]:
        sql = "SELECT * FROM sandbox_mail WHERE direction=?"
        args: tuple = (direction,)
        if address:
            col = "recipient" if direction == "out" else "sender"
            sql += f" AND {col}=?"
            args += (address.strip().lower(),)
        return [dict(r) for r in self.db.q(sql + " ORDER BY id", args)]


class SMTPIMAPProvider:
    """Real email. Credentials come from env; scope the mailbox to send + read only."""

    def __init__(self, settings):
        self.s = settings

    def send(self, *, to: str, subject: str, body: str, in_reply_to: Optional[str], now: datetime,
             idempotency_key: str) -> str:
        msg = EmailMessage()
        msg["From"] = email.utils.formataddr((self.s.EMAIL_FROM_NAME, self.s.sender_address))
        msg["To"] = to
        msg["Subject"] = subject
        # deterministic Message-ID from the idempotency key, so a resend is recognisable as a duplicate
        mid = f"<{uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key).hex}@{self.s.sender_address.split('@')[-1]}>"
        msg["Message-ID"] = mid
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = in_reply_to
        msg.set_content(body)
        try:
            with smtplib.SMTP(self.s.SMTP_HOST or "smtp.gmail.com", self.s.SMTP_PORT or 587, timeout=30) as smtp:
                smtp.starttls()
                smtp.login(self.s.SMTP_USER, self.s.SMTP_PASSWORD)
                refused = smtp.send_message(msg)
                if refused:
                    raise PermanentSendError(str(refused))
        except smtplib.SMTPRecipientsRefused as exc:
            raise PermanentSendError(str(exc)) from exc
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, TimeoutError, OSError) as exc:
            raise TransientSendError(str(exc)) from exc
        except smtplib.SMTPResponseException as exc:
            if 400 <= exc.smtp_code < 500:
                raise TransientSendError(str(exc)) from exc
            raise PermanentSendError(str(exc)) from exc
        return mid

    # ---------------------------------------------------------------- reading replies
    def _imap(self):
        try:
            imap = imaplib.IMAP4_SSL(self.s.IMAP_HOST or "imap.gmail.com", timeout=30)
            imap.login(self.s.IMAP_USER or self.s.SMTP_USER, self.s.IMAP_PASSWORD or self.s.SMTP_PASSWORD)
        except imaplib.IMAP4.error as exc:
            raise PermanentInboxError(f"inbox login failed: {exc}") from exc
        except OSError as exc:
            raise TransientInboxError(str(exc)) from exc
        imap.select("INBOX")
        return imap

    def fetch_new(self, now: datetime) -> list[InboundEmail]:
        """Unread messages in the inbox, read WITHOUT marking them read (BODY.PEEK), in one request.
        The IMAP session stays open so mark_seen() can reuse it; close() ends it."""
        self.close()
        imap = self._imap()
        self._session = imap
        out: list[InboundEmail] = []
        try:
            _, data = imap.uid("search", None, "UNSEEN")
            uids = (data[0].split() if data and data[0] else [])[-200:]
            if uids:
                _, msg_data = imap.uid("fetch", b",".join(uids), "(UID BODY.PEEK[])")
                for part in msg_data:
                    if not isinstance(part, tuple):
                        continue
                    m = re.search(rb"UID (\d+)", part[0])
                    out.append(parse_message(part[1], now, m.group(1).decode() if m else None))
        except (imaplib.IMAP4.abort, OSError) as exc:
            self.close()
            raise TransientInboxError(str(exc)) from exc
        return out

    def mark_seen(self, uids: list[str]) -> None:
        if not uids:
            return self.close()
        imap = getattr(self, "_session", None) or self._imap()
        try:
            imap.uid("store", ",".join(uids), "+FLAGS", "(\\Seen)")
        finally:
            self._session = imap
            self.close()

    def close(self) -> None:
        imap, self._session = getattr(self, "_session", None), None
        if imap is not None:
            try:
                imap.logout()
            except Exception:
                pass


def _text_of(msg) -> str:
    if msg.is_multipart():
        for want in ("text/plain", "text/html"):
            for part in msg.walk():
                if part.get_content_type() == want and not part.get_filename():
                    payload = part.get_payload(decode=True) or b""
                    return payload.decode(part.get_content_charset() or "utf-8", "replace")
        return ""
    payload = msg.get_payload(decode=True) or b""
    return payload.decode(msg.get_content_charset() or "utf-8", "replace")


def parse_message(raw: bytes, now: datetime, uid: Optional[str] = None) -> InboundEmail:
    from email.header import decode_header, make_header
    msg = email_lib.message_from_bytes(raw)
    subject = str(make_header(decode_header(msg.get("Subject", "") or "")))
    sender = email.utils.parseaddr(msg.get("From", ""))[1].lower()
    local = sender.split("@")[0]
    is_bounce = (local in ("mailer-daemon", "postmaster") or msg.get_content_type() == "multipart/report"
                 or subject.lower().startswith(("delivery status notification", "undeliverable", "mail delivery failed",
                                                "returned mail", "delivery failure")))
    refs = (msg.get("References") or "").split()
    received = now
    try:
        sent = email.utils.parsedate_to_datetime(msg.get("Date"))
        if sent is not None:
            sent = sent.astimezone(now.tzinfo) if now.tzinfo else sent.replace(tzinfo=None)
            received = min(now, sent)
    except (TypeError, ValueError, IndexError):
        pass
    return InboundEmail(
        message_id=(msg.get("Message-ID") or f"<{uuid.uuid4().hex}@unknown>").strip(),
        sender=sender, subject=subject, body=_text_of(msg), received_at=received,
        in_reply_to=(msg.get("In-Reply-To") or "").strip() or None, references=refs,
        auto_submitted=(msg.get("Auto-Submitted", "no").lower() != "no" or bool(msg.get("X-Autoreply"))
                        or msg.get("Precedence", "").lower() in ("bulk", "auto_reply", "junk")),
        uid=uid, is_bounce=is_bounce)


class LiveCampaignProvider:
    """Real sending for one campaign; replies are fetched once for all campaigns (see app/live.py)
    and handed to each campaign's engine through `pending`."""

    def __init__(self, smtp: "SMTPIMAPProvider"):
        self.smtp = smtp
        self.pending: list[InboundEmail] = []
        self.sent: list[str] = []

    def send(self, **kw) -> str:
        mid = self.smtp.send(**kw)
        self.sent.append(kw["to"])
        return mid

    def fetch_new(self, now: datetime) -> list[InboundEmail]:
        out, self.pending = self.pending, []
        return out


def make_provider(settings, db: DB) -> EmailProvider:
    if settings.EMAIL_PROVIDER == "smtp_imap":
        return SMTPIMAPProvider(settings)
    return SandboxEmailProvider(db, settings.EMAIL_FROM_ADDRESS)
