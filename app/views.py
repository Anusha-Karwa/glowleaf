"""Everything the dashboard shows, in plain English.

`campaign_view()` turns the engine's raw state (invitations, emails, replies, decision events)
into what a brand manager wants to read: who is where, what was said, why each decision was
made, what needs her, how much budget is committed, and what happens next.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Optional

from .engine import Engine
from .models import InvitationState
from .creator_sim import describe as describe_demand
from .money import inr

STATUS = {
    "INVITED": ("Preparing", "neutral", "Invitation is being prepared."),
    "AWAITING_REPLY": ("Awaiting reply", "info", "Invitation sent; waiting for the creator."),
    "NEGOTIATING": ("Best offer sent", "info", "We made our one counter-offer at the approved maximum."),
    "AWAITING_CLARIFICATION": ("Clarifying", "info", "Their reply was unclear; we asked one question."),
    "CONFIRMED": ("Confirmed", "good", "Deal agreed and confirmed in writing."),
    "DECLINED": ("Declined", "bad", "No deal."),
    "NO_RESPONSE": ("No response", "muted", "Never replied after one reminder; not contacted again."),
    "ESCALATED": ("Needs your decision", "warn", "Passed to you; the system will not reply to this creator again."),
}
REASONS = {
    "off_brief": "asked for something the brief doesn't cover",
    "interpreter_failure": "the reply couldn't be read reliably",
    "sender_mismatch": "a reply came from a different email address",
    "unreachable": "their email address bounced",
    "cap_reached": "a safety limit on emails was reached",
    "guard_block": "the safety check stopped an email",
    "system_abort": "the inbox was unavailable at the deadline",
    "system_timeout": "a reply arrived too late to process",
    "missing_data": "missing or invalid data in the roster, so not contacted",
}
OFF_BRIEF_LABEL = {
    "exclusivity": "exclusivity", "content_usage_rights": "use of their content in ads",
    "deliverable_change": "a change to the deliverables", "deadline_change": "a change to the deadline",
    "payment_terms": "different payment terms", "other": "terms outside the brief",
}
TEMPLATE_LABEL = {
    "invite": "Invitation", "reminder": "Reminder", "confirm": "Confirmation", "counter_at_max": "Best offer",
    "polite_final_no": "Polite close", "clarification": "Clarifying question", "brief_answer": "Answer from brief",
    "escalation_holding_note": "Holding note", "decline_ack": "Thank-you", "unclear_close": "Polite close",
    "escalation": "Escalation", "summary": "Summary", "rejection": "File rejected", "late_reply": "Late reply",
    "system_alert": "System alert",
}
AMOUNT_IN_SEND = re.compile(r"\((\d+)\)")


def _dt(s) -> Optional[datetime]:
    return datetime.fromisoformat(s) if s else None


def _minute(t: Optional[datetime], start: Optional[datetime]) -> Optional[float]:
    if t is None or start is None:
        return None
    return round((t - start).total_seconds() / 60, 1)


def explain(rule: str, detail: dict, st: InvitationState) -> tuple[str, str]:
    """(plain-English sentence, tone) for one decision event."""
    interp = detail.get("interp") or {}
    asked = interp.get("asked_fee_inr")
    sends = detail.get("sends") or []
    amt = None
    for s in sends:
        m = AMOUNT_IN_SEND.search(s)
        if m:
            amt = int(m.group(1))
    S, M = st.standard_fee, st.max_fee
    r = rule.split(":", 1)[1] if ":" in rule else rule
    if r.startswith("guard_block"):
        return "The safety check stopped an outgoing email, so this was passed to you instead.", "warn"
    table = {
        "start:invite": (f"Invitation sent with the standard fee of {inr(S)}.", "info"),
        "start:suppressed": ("Not contacted: this creator previously asked not to be emailed.", "muted"),
        "1:opt_out": ("Asked not to be emailed again. Added to the do-not-contact list; nothing more will ever be sent.", "bad"),
        "3:decline": ("Declined the collaboration. We sent a short thank-you.", "bad"),
        "4:accept": (f"Said yes to {inr(amt or st.final_fee or 0)}. Deal confirmed and terms restated in writing.", "good"),
        "5:ask_at_or_below_standard": (f"Asked {inr(asked or 0)}, at or below the standard fee, so we confirmed at the standard {inr(amt or S)}.", "good"),
        "6:ask_in_band": (f"Asked {inr(asked or 0)}: above the standard {inr(S)} but within the approved maximum {inr(M)}. Confirmed at {inr(asked or 0)}.", "good"),
        "7:counter_at_max": (f"Asked {inr(asked or 0)}, above the approved maximum. We made our one counter-offer at {inr(M)}; their audience or other offers don't change this.", "info"),
        "8:final_no": (f"Still asked {inr(asked or 0)} after our best offer of {inr(M)}. Closed politely with no deal.", "bad"),
        "9:brief_answer": (f"Asked about the {(interp.get('question_topic') or 'brief')}. Answered from the brief and restated the offer.", "info"),
        "10:clarify": ("Their reply wasn't clear enough to act on, so we asked one clarifying question.", "info"),
        "11:unclear_twice": ("Still unclear after our clarifying question, so it's treated as a no.", "bad"),
        "12:auto_reply": ("Automatic out-of-office reply. Ignored; the reminder clock keeps running.", "muted"),
        "13:interpreter_failure": ("The reply couldn't be read reliably, so it was passed to you rather than guessed.", "warn"),
        "13:unverified_critical_field": ("The reply might contain a request we couldn't verify, so it was passed to you.", "warn"),
        "14:sender_mismatch": ("A reply came from a different email address. Not acted on; passed to you.", "warn"),
        "cap": ("A safety limit on emails was reached, so this was passed to you.", "warn"),
        "cap:llm": ("A safety limit on reading attempts was reached, so this was passed to you.", "warn"),
        "0:already_final": ("A reply arrived after this invitation was closed. Not acted on.", "muted"),
        "t:reminder": ("No reply for 40 minutes, so we sent the one reminder.", "info"),
        "t:giveup_after_reminder": ("No reply 35 minutes after the reminder. Marked as no response; won't be contacted again.", "muted"),
        "t:silent_mid_thread": ("Went quiet and the one reminder was already used. Marked as no response.", "muted"),
        "t:hard_deadline": ("The outreach window closed with no agreement. Marked as no response.", "muted"),
        "t:hard_deadline_paused": ("The inbox was unavailable at the deadline, so this was passed to you.", "warn"),
        "t:hard_deadline_inbound_pending": ("A reply arrived but couldn't be processed before the deadline; passed to you.", "warn"),
        "t:too_late_for_reminder": ("Too close to the deadline for a reminder to help.", "muted"),
    }
    if rule == "start:start:invite":
        r = "start:invite"
    elif rule == "start:start:suppressed":
        r = "start:suppressed"
    elif rule.startswith("timer:"):
        r = rule[len("timer:"):]
    if r == "2:off_brief":
        asks = ", ".join(OFF_BRIEF_LABEL.get(o.get("type"), o.get("type")) for o in interp.get("off_brief_requests", [])) or "terms outside the brief"
        return (f"Asked for {asks}, which the brief doesn't cover. We neither agreed nor refused: sent a neutral holding note and passed it to you.", "warn")
    return table.get(r, (rule, "muted"))


def campaign_view(engine: Engine, run_id: str) -> Optional[dict]:
    db = engine.db
    run = db.run(run_id)
    if run is None:
        return None
    report = json.loads(run["report_json"] or "{}")
    states = db.run_states(run_id)
    by_inv = {s.invite_id: s for s in states}
    now = engine.clock.now()
    start = _dt(run["started_at"])
    origin = start or _dt(run["uploaded_at"])
    cfg = engine.cfg

    outbox = [dict(r) for r in db.q("SELECT * FROM outbox WHERE run_id=? ORDER BY created_at, rowid", (run_id,))]
    inbound = [dict(r) for r in db.q("SELECT * FROM inbound WHERE run_id=? ORDER BY received_at", (run_id,))]
    events = [dict(r) for r in db.q("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,))]

    threads: dict[str, list] = {s.invite_id: [] for s in states}
    activity = []
    for o in outbox:
        if o["invite_id"] in threads and o["kind"] == "creator":
            threads[o["invite_id"]].append({
                "at": o["created_at"], "minute": _minute(_dt(o["created_at"]), origin), "kind": "out",
                "label": TEMPLATE_LABEL.get(o["template"], o["template"]), "subject": o["subject"], "body": o["body"],
                "to": o["recipient"], "status": o["status"]})
        elif o["invite_id"] in threads and o["template"] == "escalation":
            threads[o["invite_id"]].append({
                "at": o["created_at"], "minute": _minute(_dt(o["created_at"]), origin), "kind": "manager",
                "label": "Sent to you", "subject": o["subject"], "body": o["body"], "to": o["recipient"]})
    for m in inbound:
        if m["invite_id"] in threads:
            threads[m["invite_id"]].append({
                "at": m["received_at"], "minute": _minute(_dt(m["received_at"]), origin), "kind": "in",
                "label": "Reply" if m["sender"] == by_inv[m["invite_id"]].creator_email else "Reply from another address",
                "from": m["sender"], "body": m["body"], "outcome": m["outcome"]})
    for ev in events:
        inv = ev["invite_id"]
        detail = json.loads(ev["detail_json"] or "null") or {}
        t = ev["type"]
        if inv and inv in by_inv and (t.startswith(("reply:", "timer:", "start:")) or t.startswith("escalated:")):
            if t.startswith("escalated:"):
                text, tone = (f"Passed to you: {REASONS.get(t.split(':', 1)[1], t)}.", "warn")
            else:
                text, tone = explain(t, detail, by_inv[inv])
            item = {"at": ev["at"], "minute": _minute(_dt(ev["at"]), origin), "kind": "decision", "text": text,
                    "tone": tone, "rule": t}
            if detail.get("interp"):
                i = detail["interp"]
                item["understood"] = {k: i.get(k) for k in ("intent", "asked_fee_inr", "opt_out", "question_topic")
                                      if i.get(k) not in (None, False, "none")}
                if i.get("off_brief_requests"):
                    item["understood"]["asks"] = [OFF_BRIEF_LABEL.get(o["type"], o["type"]) + f' ("{o["quote"]}")'
                                                  for o in i["off_brief_requests"]]
            threads[inv].append(item)
            activity.append({**item, "invite_id": inv, "name": by_inv[inv].creator_name})
        elif t in ("roster_accepted", "roster_rejected", "outreach_started", "summary_queued", "run_complete", "paused",
                   "resumed", "late_reply"):
            label = {"roster_accepted": "Roster checked: no blocking problems.",
                     "roster_rejected": "Roster rejected: problems found; nothing sent to creators.",
                     "outreach_started": "Outreach started. The 2-hour clock is running.",
                     "summary_queued": "Every invitation is final; the summary email was sent to you.",
                     "run_complete": "Campaign complete.", "paused": "Paused: the reply inbox is unavailable.",
                     "resumed": "Resumed.", "late_reply": "A late reply was forwarded to you."}[t]
            activity.append({"at": ev["at"], "minute": _minute(_dt(ev["at"]), origin), "kind": "system", "text": label,
                             "tone": "info", "invite_id": inv, "name": by_inv[inv].creator_name if inv in by_inv else None})
    for k in threads:
        threads[k].sort(key=lambda x: (x["at"], {"in": 0, "decision": 1, "out": 2, "manager": 3}[x["kind"]]))

    creators = []
    for s in states:
        label, tone, meaning = STATUS[s.status]
        nxt = None
        if not s.is_final and start and s.last_outbound_at:
            waiting = s.last_inbound_at is None or s.last_inbound_at <= s.last_outbound_at
            if waiting and not s.reminder_sent:
                nxt = f"Reminder at minute {int(_minute(s.last_outbound_at + cfg.t_remind, start))} if no reply"
            elif waiting and s.reminder_sent_at and s.reminder_sent_at >= s.last_outbound_at:
                nxt = f"Marked no response at minute {int(_minute(s.reminder_sent_at + cfg.t_giveup, start))} if no reply"
            elif waiting:
                nxt = f"Marked no response at minute {int(_minute(s.last_outbound_at + cfg.t_remind, start))} if no reply"
        reason = None
        if s.status == "ESCALATED":
            reason = REASONS.get(s.escalation_reason or "", s.escalation_reason)
        elif s.status == "DECLINED":
            reason = s.decline_reason
        if s.escalation_reason == "missing_data":
            label, tone, meaning = ("Missing data: not contacted", "bad",
                                    "This row of the roster had missing or invalid data, so the creator was never emailed.")
        creators.append({
            "invite_id": s.invite_id, "creator_id": s.creator_id, "name": s.creator_name, "email": s.creator_email,
            "niche": s.niche, "campaign": s.campaign, "product": s.product, "deliverables": s.deliverables,
            "deadline": s.post_deadline.isoformat(), "standard_fee": s.standard_fee, "max_fee": s.max_fee,
            "status": s.status, "status_label": label, "tone": tone, "meaning": meaning, "reason": reason,
            "current_offer": s.current_offer, "asked": s.creator_asked_fee, "final_fee": s.final_fee,
            "emails_sent": s.outbound_count, "counter_used": s.counter_used, "clarification_used": s.clarification_used,
            "reminder_sent": s.reminder_sent, "opted_out": s.opted_out, "is_final": s.is_final, "next_step": nxt,
            "manager_email": s.manager_email, "thread": threads[s.invite_id],
            "demand": s.creator_demand, "demand_text": describe_demand(s.creator_demand),
            "summary_line": f"{s.invite_id} | {s.status} | {s.final_fee if s.status == 'CONFIRMED' else '-'}",
        })

    decisions = []
    for s in states:
        if s.status != "ESCALATED":
            continue
        quote = next((m["body"] for m in reversed(threads[s.invite_id]) if m["kind"] == "in"), "")
        esc = next((o for o in outbox if o["invite_id"] == s.invite_id and o["template"] == "escalation"), None)
        decisions.append({"invite_id": s.invite_id, "name": s.creator_name, "reason": REASONS.get(s.escalation_reason or "", ""),
                          "missing_data": s.escalation_reason == "missing_data",
                          "detail": s.escalation_detail, "quote": quote, "standard_fee": s.standard_fee, "max_fee": s.max_fee,
                          "asked": s.creator_asked_fee, "email": esc})

    inbox = [{"at": o["created_at"], "minute": _minute(_dt(o["created_at"]), origin), "to": o["recipient"],
              "subject": o["subject"], "body": o["body"], "label": TEMPLATE_LABEL.get(o["template"], o["template"]),
              "status": o["status"]}
             for o in outbox if o["kind"] == "manager"]

    counts = {k: 0 for k in STATUS}
    for s in states:
        counts[s.status] += 1
    confirmed = [s for s in states if s.status == "CONFIRMED"]
    contacted = [s for s in states if not (s.opted_out and s.outbound_count == 0) and s.escalation_reason != "missing_data"]
    summary = next((o for o in outbox if o["template"] == "summary"), None)
    campaigns = sorted({s.campaign for s in states})
    minute_now = _minute(now, start) if start else 0
    return {
        "run_id": run_id,
        "title": " · ".join(campaigns) if campaigns else (run["filename"] or "Campaign"),
        "filename": run["filename"],
        "status": run["status"],
        "status_label": {"PREFLIGHT": "Ready to launch", "RUNNING": "Outreach running", "PAUSED": "Paused",
                         "REJECTED": "File rejected", "COMPLETE": "Complete"}[run["status"]],
        "uploaded_at": run["uploaded_at"], "started_at": run["started_at"], "completed_at": run["completed_at"],
        "now": now.isoformat(), "minute": minute_now,
        "timeline": {"window": engine.s.OUTREACH_WINDOW_MINUTES, "hard_stop": engine.s.T_HARD_MINUTES,
                     "remind": engine.s.T_REMIND_MINUTES, "giveup": engine.s.T_GIVEUP_MINUTES},
        "errors": report.get("errors", []), "warnings": report.get("warnings", []),
        "partial": report.get("partial"), "skipped": report.get("skipped"),
        "preview": engine.preview(run_id) if run["status"] == "PREFLIGHT" else None,
        "counts": counts,
        "groups": {
            "confirmed": counts["CONFIRMED"],
            "in_progress": counts["INVITED"] + counts["AWAITING_REPLY"] + counts["NEGOTIATING"] + counts["AWAITING_CLARIFICATION"],
            "needs_you": counts["ESCALATED"], "declined": counts["DECLINED"], "no_response": counts["NO_RESPONSE"],
            "total": len(states),
        },
        "budget": {
            "committed": sum(s.final_fee for s in confirmed),
            "confirmed_at_standard": sum(s.standard_fee for s in confirmed),
            "confirmed_at_max": sum(s.max_fee for s in confirmed),
            "all_at_standard": sum(s.standard_fee for s in contacted),
            "all_at_max": sum(s.max_fee for s in contacted),
            "above_max": sum(1 for s in confirmed if s.final_fee > s.max_fee),
        },
        "managers": sorted({s.manager_email for s in states}),
        "creators": creators,
        "decisions": decisions,
        "inbox": inbox,
        "summary": {"subject": summary["subject"], "body": summary["body"], "to": summary["recipient"]} if summary else None,
        "activity": list(reversed(activity)),
        "auto_creators": bool(report.get("auto_creators")),
        "check": _check_summary(states, report),
        "funnel": _funnel(states),
        "runway": _runway(run, states, outbox, inbound, origin),
        "fees": [{"invite_id": s.invite_id, "name": s.creator_name, "standard_fee": s.standard_fee, "max_fee": s.max_fee,
                  "final_fee": s.final_fee, "asked": s.creator_asked_fee} for s in confirmed],
        "all_emails": [{"at": o["created_at"], "to": o["recipient"], "kind": o["kind"], "template": o["template"],
                        "invite_id": o["invite_id"], "subject": o["subject"], "body": o["body"], "status": o["status"]}
                       for o in outbox],
    }


def _real(states):
    return [s for s in states if s.escalation_reason != "missing_data"]


def _check_summary(states, report: dict) -> dict:
    """What the roster check found: how many invitations are ready, how many need fixing, and why."""
    skipped = report.get("skipped") or {}
    by_id = {s.invite_id: s for s in states}
    problems = []
    for label, texts in skipped.items():
        st = by_id.get(label)
        items = []
        for t in texts:
            where, _, rest = t.partition(": ")
            msg, _, fix = rest.partition(" Fix: ")
            items.append({"where": where, "problem": msg.rstrip("."), "fix": fix})
        problems.append({"invite_id": label, "creator": st.creator_name if st else None, "items": items})
    errors = report.get("errors") or []
    file_level = [e for e in errors if not (e.get("row") and e.get("sheet") in ("Creators", "Invitations"))] if not report.get("ok") else []
    if report.get("partial") and report["partial"].get("possible"):
        file_level = []
    ready = [s for s in _real(states)]
    return {
        "ready": len(ready),
        "ready_ids": [s.invite_id for s in ready],
        "will_contact": sum(1 for s in ready if not s.opted_out),
        "opted_out": [s.invite_id for s in ready if s.opted_out],
        "need_fixing": len(skipped) if skipped else (len({(e.get("sheet"), e.get("row")) for e in errors}) if not report.get("ok") else 0),
        "problems": problems,
        "file_level": file_level,
        "problem_count": len(errors),
        "warnings": report.get("warnings") or [],
    }


def _funnel(states) -> dict:
    real = [s for s in _real(states) if not (s.opted_out and s.outbound_count == 0)]
    return {
        "invited": sum(1 for s in real if s.outbound_count > 0),
        "replied": sum(1 for s in real if s.creator_ever_replied),
        "agreed": sum(1 for s in real if s.status == "CONFIRMED"),
        "total": len(real),
    }


def _runway(run, states, outbox, inbound, origin) -> list[dict]:
    """The campaign's stages, in order, each done / active / waiting, with a count."""
    real = _real(states)
    n = len(real)
    invited = sum(1 for s in real if s.outbound_count > 0)
    replied = sum(1 for s in real if s.creator_ever_replied)
    final = sum(1 for s in real if s.is_final)
    summary = next((o for o in outbox if o["template"] == "summary" and o["status"] == "sent"), None)
    started = run["started_at"] is not None
    skipped = len(states) - n

    def st(done, active):
        return "done" if done else ("active" if active else "waiting")

    return [
        {"key": "checked", "label": "Roster checked", "detail": f"{n} ready" + (f" · {skipped} skipped" if skipped else ""),
         "state": "done"},
        {"key": "invited", "label": "Invites sent", "detail": f"{invited} of {n}" if started else "waiting for launch",
         "state": st(started and invited >= n - sum(1 for s in real if s.opted_out), started)},
        {"key": "replies", "label": "Replies in", "detail": f"{replied} of {n} replied" if started else "–",
         "state": st(started and final == n, started and replied > 0)},
        {"key": "final", "label": "Everyone accounted for", "detail": f"{final} of {n} final" if started else "–",
         "state": st(started and final == n, started and final > 0)},
        {"key": "summary", "label": "Summary sent", "detail": "sent to you" if summary else "when all are final",
         "state": st(bool(summary), False)},
    ]
