"""One-shot processing: roster in, complete outcome out, in a single request.

Builds a fresh, isolated engine (in-memory database, sandbox mailbox, manual clock), uploads
the roster, starts outreach, plays any scripted creator replies, and runs the compressed
2-hour window to completion. Nothing is shared between calls, so the result is deterministic
and works on serverless hosts (Vercel) where there is no background worker or lasting disk.

Scripted replies: {"INV-001": ["I'd do it for 20k", "ok 14k works"], ...}. Reply n is sent
REPLY_DELAY_MIN minutes after the n-th email the system sends that creator, so a list plays out
as a conversation. An invitation with no replies stays silent (reminder, then NO_RESPONSE).
"""
from __future__ import annotations

from typing import Optional

from .clock import ManualClock, utcnow
from .config import Settings
from .db import DB
from .email_provider import SandboxEmailProvider
from .engine import Engine
from .interpreter import make_interpreter

REPLY_DELAY_MIN = 5
WINDOW_MIN = 130


def process(content: bytes, filename: str = "roster.xlsx", uploader_email: str = "",
            replies: Optional[dict[str, list[str]]] = None, settings: Optional[Settings] = None) -> dict:
    s = settings or Settings.from_env()
    s = Settings(**{**s.__dict__, "DATABASE_PATH": ":memory:", "SEND_RETRY_DELAYS": "0,0,0", "CLOCK": "manual",
                    "EMAIL_PROVIDER": "sandbox", "WORKER_ENABLED": False})
    db = DB(":memory:")
    prov = SandboxEmailProvider(db, s.EMAIL_FROM_ADDRESS)
    reader = make_interpreter(s)
    if hasattr(reader, "deadline"):          # keep the whole request fast for automated callers
        import time
        reader.deadline = time.monotonic() + s.PROCESS_AI_BUDGET_SECONDS
    eng = Engine(s, db, prov, reader, ManualClock(utcnow()), sleep=lambda _: None)
    # scripted replies (if given) replace the automatic creators driven by the roster's demand column
    eng.auto_creators = not any(v for v in (replies or {}).values())
    replies = {k.strip().upper(): [r for r in (v if isinstance(v, list) else [v]) if str(r).strip()]
               for k, v in (replies or {}).items()}

    out = eng.upload(content, filename, uploader_email, confirm=True)
    run_id = out["run_id"]
    result: dict = {"run_id": run_id, "status": out["status"], "errors": out["report"]["errors"],
                    "warnings": out["report"]["warnings"]}
    if out["status"] == "REJECTED":
        result["emails"] = _emails(eng, run_id)
        result["rejection_sent_to"] = out.get("rejection_sent_to", [])
        result["message"] = "Roster rejected: nothing was sent to creators. See errors."
        return result

    unknown = sorted(set(replies) - {st.invite_id for st in db.run_states(run_id)})
    if unknown:
        result["warnings"] = result["warnings"] + [{"severity": "warning", "text": f"replies given for unknown invitation {u}; ignored"}
                                                   for u in unknown]
    used: dict[str, int] = {}          # replies already delivered per invite
    scheduled: dict[str, float] = {}   # invite -> minute its next reply is due
    states = {st.invite_id: st for st in db.run_states(run_id)}
    minute = 0.0
    while minute < WINDOW_MIN:
        # schedule the next reply for each invite whose newest creator email has not been answered yet
        for inv_id, queue in replies.items():
            st = states.get(inv_id)
            if st is None or used.get(inv_id, 0) >= len(queue) or inv_id in scheduled:
                continue
            sent = [o for o in db.q("SELECT key FROM outbox WHERE run_id=? AND invite_id=? AND kind='creator' "
                                    "AND status='sent' ORDER BY created_at, rowid", (run_id, inv_id))]
            if len(sent) > used.get(inv_id, 0):
                scheduled[inv_id] = minute + REPLY_DELAY_MIN
        minute += 1
        eng.clock.advance(minutes=1)
        for inv_id, due in list(scheduled.items()):
            if due <= minute:
                st = states[inv_id]
                last = db.one("SELECT subject, provider_message_id FROM outbox WHERE run_id=? AND invite_id=? "
                              "AND kind='creator' AND status='sent' ORDER BY created_at DESC, rowid DESC LIMIT 1",
                              (run_id, inv_id))
                prov.deliver_inbound(sender=st.creator_email, subject="Re: " + last["subject"],
                                     body=replies[inv_id][used.get(inv_id, 0)], now=eng.clock.now(),
                                     in_reply_to=last["provider_message_id"])
                used[inv_id] = used.get(inv_id, 0) + 1
                del scheduled[inv_id]
        eng.tick()
        if db.run(run_id)["status"] == "COMPLETE" and not scheduled:
            break

    view = eng.run_view(run_id)
    summaries = [o for o in view["outbox"] if o["template"] == "summary"]
    result.update({
        "status": view["run"]["status"],
        "summary": {"subject": summaries[0]["subject"], "body": summaries[0]["body"]} if len(summaries) == 1 else
                   [{"to": o["recipient"], "subject": o["subject"], "body": o["body"]} for o in summaries],
        "summary_lines": view["summary_lines"],
        "invitations": [{"invite_id": i["invite_id"], "creator_id": i["creator_id"], "status": i["status"],
                         "final_fee": i["final_fee"], "reason": i["escalation_reason"] or i["decline_reason"],
                         "emails_sent": i["outbound_count"]} for i in view["invitations"]],
        "escalations": [{"to": o["recipient"], "subject": o["subject"], "body": o["body"]}
                        for o in view["outbox"] if o["template"] == "escalation"],
        "emails": _emails(eng, run_id),
        "replies_used": used,
        "minutes_simulated": minute,
    })
    return result


def _emails(eng: Engine, run_id: str) -> list[dict]:
    return [{"at": o["created_at"], "to": o["recipient"], "kind": o["kind"], "template": o["template"],
             "subject": o["subject"], "body": o["body"], "status": o["status"]}
            for o in eng.db.q("SELECT * FROM outbox WHERE run_id=? ORDER BY created_at, rowid", (run_id,))]
