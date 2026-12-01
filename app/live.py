"""Live email: read the real inbox once and move every running campaign forward.

Called by the dashboard every few seconds while a live campaign is open (POST /api/campaign/sync)
and by any scheduler (GET /api/sync), so campaigns keep moving when nobody is watching.

1. Fetch unread replies from the mailbox (without marking them read).
2. Match each to its campaign and invitation: thread headers first, then [INV-xxx] in the subject
   (the engine itself then checks the sender is the creator on file).
3. Hand each campaign its replies, run its timers on the real clock, save it.
4. Only then mark the matched replies (and replies that belong to no campaign) as read, so a crash
   or a save conflict never loses a reply: it is simply picked up on the next sync.
If the inbox can't be read at all, creator emails are paused (we might otherwise email someone who
just asked to stop) and the manager is alerted, as the retry table requires.
"""
from __future__ import annotations

import re
from typing import Optional

from . import snapshot
from .clock import utcnow
from .email_provider import PermanentInboxError, TransientInboxError
from .store import ConflictError
from .views import campaign_view

INV_RE = re.compile(r"\[(INV-\d+)\]")


def _match(engine, run_id: str, m) -> Optional[str]:
    """The invite this message belongs to in this campaign, or None."""
    for ref in [m.in_reply_to, *m.references]:
        if ref and engine.db.one("SELECT 1 FROM outbox WHERE provider_message_id=? AND run_id=?", (ref, run_id)):
            row = engine.db.one("SELECT invite_id FROM outbox WHERE provider_message_id=? AND run_id=?", (ref, run_id))
            return row["invite_id"]
    hit = INV_RE.search(m.subject or "")
    if hit:
        st = engine.db.load_state(run_id, hit.group(1))
        if st is not None and (m.is_bounce or st.creator_email.lower() == m.sender.lower()
                               or st.creator_email.lower() in (m.body or "").lower()):
            return st.invite_id
    return None


def sync_all(store, settings, smtp) -> dict:
    """Move every running live campaign forward. Returns what happened, for the dashboard."""
    try:
        return _sync_all(store, settings, smtp)
    finally:
        if hasattr(smtp, "close"):
            smtp.close()


def _sync_all(store, settings, smtp) -> dict:
    now = utcnow()
    report = {"checked_at": now.isoformat(), "new_replies": 0, "campaigns": 0, "inbox": "ok"}
    try:
        messages = smtp.fetch_new(now)
    except PermanentInboxError as exc:
        messages, report["inbox"] = None, f"Can't read the reply inbox: {exc}"
    except TransientInboxError as exc:
        return {**report, "inbox": f"Inbox temporarily unavailable ({exc}); will retry."}
    claimed: set[str] = set()
    conflicts = False
    for cid in store.ids_with_status(("RUNNING", "PAUSED")):
        got = store.get(cid)
        if got is None:
            continue
        state, version, _ = got
        engine = snapshot.new_engine(settings, state, live=True, smtp=smtp)
        run_id = cid
        if messages is None:
            engine._pause_runs([run_id], report["inbox"], engine.clock.now())
        else:
            mine = []
            for m in messages:
                if m.message_id in claimed:
                    continue
                inv = _match(engine, run_id, m)
                if inv is None:
                    continue
                if m.is_bounce:
                    st = engine.db.load_state(run_id, inv)
                    if st and not st.is_final:
                        engine._escalate_now(st, "unreachable", f"the email to {st.creator_email} bounced: {m.subject}")
                else:
                    mine.append(m)
                claimed.add(m.message_id)
            engine.provider.pending = mine
            report["new_replies"] += len(mine)
            engine.tick()                      # replies, timers, outbox retries, summary
        try:
            store.save(run_id, snapshot.state_bytes(engine), campaign_view(engine, run_id), version)
            store.add_do_not_contact([(r["email"], r["reason"]) for r in engine.db.q("SELECT email, reason FROM suppression")], run_id)
            report["campaigns"] += 1
        except ConflictError:
            conflicts = True                   # someone else saved first; their sync will pick these up
            claimed -= {m.message_id for m in (messages or []) if _match(engine, run_id, m)}
    if messages:
        done = [m.uid for m in messages if m.uid and (m.message_id in claimed or not conflicts)]
        try:
            smtp.mark_seen(done)
        except Exception:
            pass                               # harmless: they are de-duplicated by Message-ID next time
    return report
