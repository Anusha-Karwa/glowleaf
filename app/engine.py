"""The orchestrator: upload → validate → preflight → start → (poll replies, timers, outbox) → summary.

Every state change follows the same safe order (spec §9.3, the outbox pattern):
    1. the graph decides (pure + one interpreter call)
    2. new state + outbox rows + audit events are committed in ONE transaction
    3. only then are emails sent, each under an idempotency key
A crash between 2 and 3 leaves rows 'queued'; the next tick sends them exactly once.
"""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta
from typing import Callable, Optional

from . import policy
from .cleaning import clean_reply
from .config import Settings
from .db import DB, iso
from .email_provider import (EmailProvider, InboundEmail, PermanentInboxError, PermanentSendError,
                             TransientInboxError, TransientSendError)
from .graph import GraphDeps, PlannedEmail, build_graph
from .guard import GuardContext, OutgoingEmail, check
from .interpreter import OPT_OUT, PROMPT_VERSION, InterpretContext, Interpreter, PrefetchingInterpreter
from .models import FINAL_STATUSES, InvitationState
from .roster import rejection_recipients, validate_roster
from .templates import (render_creator, render_escalation, render_late_reply, render_partial_check, render_rejection, render_summary,
                        render_system_alert, summary_lines)

log = logging.getLogger("glowleaf")
SUBJECT_INVITE_RE = re.compile(r"\[(INV-\d+)\]")
CREATOR_SEND_ROUNDS = 2          # 2 rounds of 4 tries, then the creator is 'unreachable'
INBOX_FAILURES_BEFORE_PAUSE = 3


class Engine:
    def __init__(self, settings: Settings, db: DB, provider: EmailProvider, interpreter: Interpreter, clock,
                 sleep: Callable[[float], None] = time.sleep):
        self.s = settings
        self.db = db
        self.provider = provider
        self.interpreter = PrefetchingInterpreter(interpreter)
        self.clock = clock
        self.sleep = sleep
        self.lock = threading.RLock()
        self.cfg = policy.PolicyConfig(
            holding_note=settings.HOLDING_NOTE_ON_ESCALATION,
            below_standard_confirm_at=settings.BELOW_STANDARD_CONFIRM_AT,
            max_outbound=settings.MAX_OUTBOUND_PER_INVITE,
            t_remind=timedelta(minutes=settings.T_REMIND_MINUTES),
            t_giveup=timedelta(minutes=settings.T_GIVEUP_MINUTES),
            reminder_min_lead=timedelta(minutes=settings.REMINDER_MIN_LEAD_MINUTES),
        )
        self.graph = build_graph(GraphDeps(interpreter=self.interpreter, cfg=self.cfg,
                                           max_llm_calls=settings.MAX_LLM_CALLS_PER_INVITE,
                                           guard_ctx=self._planning_guard_ctx))
        self._crash_after_provider_send = False   # test hook: simulate a crash mid-send
        self.auto_creators = True                 # creators with a demand in the roster reply by themselves

    # ================================================================ upload / preflight / start
    def upload(self, content: bytes, filename: str, uploader_email: str, confirm: bool = False,
               skip_incomplete: bool = False) -> dict:
        """Validate and load a roster.

        By default (and always for automated /api/process calls) any blocking problem rejects the
        whole file: the manager is told and nothing goes to creators, as the brief requires.
        `skip_incomplete=True` is the manager's explicit choice, made AFTER she has seen the
        rejection: the complete invitations go ahead, and each incomplete one is kept in the
        campaign as ESCALATED "missing data, not contacted", so it is still accounted for."""
        with self.lock:
            now = self.clock.now()
            res = validate_roster(content, suppressed=self.db.suppressed_emails(), today=now.date())
            run_id = f"run-{now.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
            report = res.to_dict()
            report["auto_creators"] = res.has_demands and self.auto_creators   # never with live email
            plan = report.get("partial") or {}
            if not res.ok and skip_incomplete and plan.get("possible"):
                return self._load_partial(res, report, plan, run_id, filename, uploader_email, now, confirm)
            if not res.ok:
                recipients = rejection_recipients(res, uploader_email, self.s.FALLBACK_MANAGER_EMAIL)
                r = render_rejection([p.line() for p in res.errors], filename)
                with self.db.tx() as c:
                    c.execute("INSERT INTO runs (run_id, filename, uploader_email, uploaded_at, status, report_json) "
                              "VALUES (?,?,?,?, 'REJECTED', ?)", (run_id, filename, uploader_email, iso(now), json.dumps(report)))
                    self.db.add_event(c, run_id, None, now, "roster_rejected",
                                      {"errors": len(res.errors), "recipients": recipients})
                    for to in recipients:
                        self._queue(c, PlannedEmail(f"{run_id}:rejection:{to}", OutgoingEmail(
                            kind="manager", template="rejection", to=to, subject=r.subject, body=r.body)), run_id, now)
                self.dispatch(run_id)
                return {"run_id": run_id, "status": "REJECTED", "report": report, "rejection_sent_to": recipients}

            suppressed = set(self.db.suppressed_emails())
            with self.db.tx() as c:
                c.execute("INSERT INTO runs (run_id, filename, uploader_email, uploaded_at, status, report_json) "
                          "VALUES (?,?,?,?, 'PREFLIGHT', ?)", (run_id, filename, uploader_email, iso(now), json.dumps(report)))
                for inv in res.invitations:
                    cr = res.creators[inv.creator_id]
                    st = InvitationState(
                        run_id=run_id, invite_id=inv.invite_id, seq=inv.seq, creator_id=cr.creator_id,
                        creator_name=cr.name, creator_email=cr.email, niche=cr.niche, campaign=inv.campaign,
                        product=inv.product, deliverables=inv.deliverables, post_deadline=inv.post_deadline,
                        manager_email=inv.manager_email, standard_fee=cr.standard_fee, max_fee=cr.max_fee,
                        opted_out=cr.email in suppressed, creator_demand=res.demand_for(inv),
                    )
                    self.db.write_state(c, st, now)
                self.db.add_event(c, run_id, None, now, "roster_accepted",
                                  {"invitations": len(res.invitations), "warnings": len(res.warnings)})
            out = {"run_id": run_id, "status": "PREFLIGHT", "report": report, "preview": self.preview(run_id)}
            if confirm:
                out.update(self.start(run_id))
            return out

    def _load_partial(self, res, report, plan, run_id, filename, uploader_email, now, confirm) -> dict:
        from datetime import date as _date
        from .roster import EMAIL_RE
        managers = res.valid_manager_emails()
        report_to = (managers[0] if managers else
                     uploader_email.strip().lower() if uploader_email and EMAIL_RE.match(uploader_email.strip().lower())
                     else self.s.FALLBACK_MANAGER_EMAIL)
        if not report_to:
            raise ValueError("No valid manager or uploader email to report to.")
        suppressed = set(self.db.suppressed_emails())
        report["skipped"] = plan["skipped"]
        with self.db.tx() as c:
            c.execute("INSERT INTO runs (run_id, filename, uploader_email, uploaded_at, status, report_json) "
                      "VALUES (?,?,?,?, 'PREFLIGHT', ?)", (run_id, filename, uploader_email, iso(now), json.dumps(report)))
            seen: set[str] = set()
            for inv in res.invitations:
                label = inv.invite_id or f"row {inv.row}"
                if label in seen:
                    continue
                seen.add(label)
                cr = res.creators.get(inv.creator_id)
                if label not in plan["skipped"]:
                    st = InvitationState(
                        run_id=run_id, invite_id=inv.invite_id, seq=inv.seq, creator_id=cr.creator_id,
                        creator_name=cr.name, creator_email=cr.email, niche=cr.niche, campaign=inv.campaign,
                        product=inv.product, deliverables=inv.deliverables, post_deadline=inv.post_deadline,
                        manager_email=inv.manager_email, standard_fee=cr.standard_fee, max_fee=cr.max_fee,
                        opted_out=cr.email in suppressed, creator_demand=res.demand_for(inv))
                elif re.fullmatch(r"INV-\d+", inv.invite_id or ""):
                    fees_ok = bool(cr and cr.standard_fee and cr.max_fee and cr.standard_fee <= cr.max_fee)
                    detail = "Not contacted because the roster has missing or invalid data: " + " ".join(plan["skipped"][label])
                    st = InvitationState(
                        run_id=run_id, invite_id=inv.invite_id, seq=inv.seq, creator_id=inv.creator_id or "?",
                        creator_name=(cr.name if cr else "") or inv.creator_id or "Unknown creator",
                        creator_email=(cr.email if cr else "") or "", niche=cr.niche if cr else None,
                        campaign=inv.campaign or "(no campaign)", product=inv.product,
                        deliverables=inv.deliverables or "(no deliverables)", post_deadline=inv.post_deadline or now.date(),
                        manager_email=inv.manager_email if EMAIL_RE.match(inv.manager_email or "") else report_to,
                        standard_fee=cr.standard_fee if fees_ok else 0, max_fee=cr.max_fee if fees_ok else 0,
                        status="ESCALATED", is_final=True, escalation_reason="missing_data", escalation_detail=detail)
                else:
                    continue   # no usable invite ID: listed in the report only (can't have a summary line)
                self.db.write_state(c, st, now)
            self.db.add_event(c, run_id, None, now, "roster_partial",
                              {"go_ahead": len(plan["clean"]), "skipped": list(plan["skipped"])})
            # the manager is told clearly what's wrong, as the brief requires
            r = render_partial_check([p.line() for p in res.errors], filename, plan["clean"], list(plan["skipped"]))
            self._queue(c, PlannedEmail(f"{run_id}:roster-check:{report_to}", OutgoingEmail(
                kind="manager", template="roster_check", to=report_to, subject=r.subject, body=r.body)), run_id, now)
        self.dispatch(run_id)
        out = {"run_id": run_id, "status": "PREFLIGHT", "report": report, "preview": self.preview(run_id)}
        if confirm:
            out.update(self.start(run_id))
        return out

    def preview(self, run_id: str) -> dict:
        states = self.db.run_states(run_id)
        skipped = [s for s in states if s.escalation_reason == "missing_data"]
        states = [s for s in states if s.escalation_reason != "missing_data"]
        to_contact = [s for s in states if not s.opted_out]
        first = None
        if to_contact:
            r = render_creator("invite", to_contact[0], to_contact[0].standard_fee)
            first = {"to": to_contact[0].creator_email, "subject": r.subject, "body": r.body}
        return {
            "invitations": len(states),
            "will_contact": len(to_contact),
            "skipped_suppressed": [s.invite_id for s in states if s.opted_out],
            "budget_min": sum(s.standard_fee for s in to_contact),
            "budget_max": sum(s.max_fee for s in to_contact),
            "managers": sorted({s.manager_email for s in states}),
            "first_email": first,
            "skipped_missing_data": [{"invite_id": s.invite_id, "creator": s.creator_name, "why": s.escalation_detail}
                                     for s in skipped],
        }

    def start(self, run_id: str) -> dict:
        with self.lock:
            run = self.db.run(run_id)
            if run is None:
                raise KeyError(run_id)
            if run["status"] != "PREFLIGHT":
                return {"status": run["status"], "note": "run already started or rejected"}
            now = self.clock.now()
            deadline = now + timedelta(minutes=self.s.T_HARD_MINUTES)
            with self.db.tx() as c:
                c.execute("UPDATE runs SET status='RUNNING', started_at=?, hard_deadline_at=? WHERE run_id=?",
                          (iso(now), iso(deadline), run_id))
                self.db.add_event(c, run_id, None, now, "outreach_started", {"hard_deadline": iso(deadline)})
            for st in self.db.run_states(run_id):
                self._run_event(st, {"type": "start", "now": now,
                                     "suppressed": st.opted_out or self.db.is_suppressed(st.creator_email)})
            self.dispatch(run_id)
            self._check_completion(run_id)
            return {"status": "RUNNING", "started_at": iso(now), "hard_deadline_at": iso(deadline)}

    # ================================================================ the worker tick
    def tick(self) -> None:
        """One scheduler pass: read replies, run timers, retry the outbox, send summaries."""
        with self.lock:
            if self.auto_creators:
                self._simulate_creators()
            self.poll_inbox()
            for run in self.db.q("SELECT run_id FROM runs WHERE status IN ('RUNNING','PAUSED')"):
                self._timers(run["run_id"])
            self.dispatch()
            for run in self.db.q("SELECT run_id FROM runs WHERE status IN ('RUNNING','PAUSED')"):
                self._check_completion(run["run_id"])

    # ================================================================ automatic creators
    def _simulate_creators(self) -> None:
        """Creators with a demand in the roster answer Glowleaf's latest email by themselves.
        Their replies enter exactly like real emails: cleaned, read, decided by the same rules."""
        from .creator_sim import REPLY_AFTER_MINUTES, next_reply
        now = self.clock.now()
        replies: list[InboundEmail] = []
        for run in self.db.q("SELECT run_id, report_json FROM runs WHERE status='RUNNING'"):
            if not json.loads(run["report_json"] or "{}").get("auto_creators"):
                continue
            for st in self.db.run_states(run["run_id"]):
                if st.is_final or st.creator_demand is None:
                    continue
                last = self.db.one("SELECT template, approved_amount, subject, provider_message_id, created_at FROM outbox "
                                   "WHERE run_id=? AND invite_id=? AND kind='creator' AND status='sent' "
                                   "ORDER BY created_at DESC, rowid DESC LIMIT 1", (run["run_id"], st.invite_id))
                if last is None or not last["provider_message_id"]:
                    continue
                if self.db.one("SELECT 1 FROM inbound WHERE in_reply_to=?", (last["provider_message_id"],)):
                    continue                                   # already answered this email
                if now < datetime.fromisoformat(last["created_at"]) + timedelta(minutes=REPLY_AFTER_MINUTES):
                    continue
                answered = self.db.one("SELECT COUNT(*) n FROM inbound WHERE run_id=? AND invite_id=? AND sender=?",
                                       (run["run_id"], st.invite_id, st.creator_email))["n"]
                text = next_reply(st.creator_demand, last["template"], last["approved_amount"], answered)
                if text:
                    replies.append(InboundEmail(message_id=f"<sim-{uuid.uuid4().hex}@creator.simulated>",
                                                sender=st.creator_email, subject="Re: " + last["subject"], body=text,
                                                received_at=now, in_reply_to=last["provider_message_id"],
                                                references=[last["provider_message_id"]]))
        if replies:
            self.process_inbound(replies)

    # ================================================================ inbound
    def poll_inbox(self) -> None:
        now = self.clock.now()
        active = [r["run_id"] for r in self.db.q("SELECT run_id FROM runs WHERE status IN ('RUNNING','PAUSED')")]
        try:
            msgs = self.provider.fetch_new(now)
        except PermanentInboxError as exc:
            self._pause_runs(active, f"The reply inbox can no longer be read ({exc}).", now)
            return
        except TransientInboxError as exc:
            with self.db.tx() as c:
                for rid in active:
                    c.execute("UPDATE runs SET inbox_failures = inbox_failures + 1 WHERE run_id=?", (rid,))
                    self.db.add_event(c, rid, None, now, "inbox_transient_error", str(exc))
            failing = [r["run_id"] for r in self.db.q(
                "SELECT run_id FROM runs WHERE status='RUNNING' AND inbox_failures >= ?", (INBOX_FAILURES_BEFORE_PAUSE,))]
            if failing:
                self._pause_runs(failing, f"The reply inbox failed {INBOX_FAILURES_BEFORE_PAUSE} times in a row ({exc}).", now)
            return
        # inbox readable again: resume paused runs
        with self.db.tx() as c:
            for r in self.db.q("SELECT run_id FROM runs WHERE status='PAUSED' AND paused_reason LIKE 'inbox:%'"):
                c.execute("UPDATE runs SET status='RUNNING', paused_reason=NULL WHERE run_id=?", (r["run_id"],))
                self.db.add_event(c, r["run_id"], None, now, "resumed", "inbox readable again")
            c.execute("UPDATE runs SET inbox_failures=0 WHERE status IN ('RUNNING','PAUSED')")
        self.process_inbound(msgs)

    def process_inbound(self, msgs: list[InboundEmail]) -> None:
        now = self.clock.now()
        groups: "OrderedDict[tuple[str, str], list[InboundEmail]]" = OrderedDict()
        for m in sorted(msgs, key=lambda x: x.received_at):
            with self.db.tx() as c:
                exists = c.execute("SELECT 1 FROM inbound WHERE message_id=?", (m.message_id,)).fetchone()
                if exists:
                    continue   # dedupe on Message-ID
                run_id, invite_id = self._route(m)
                c.execute("INSERT INTO inbound (message_id, run_id, invite_id, sender, subject, body, in_reply_to, "
                          "received_at, outcome) VALUES (?,?,?,?,?,?,?,?,?)",
                          (m.message_id, run_id, invite_id, m.sender.lower(), m.subject, m.body, m.in_reply_to,
                           iso(m.received_at), None if invite_id else "unmatched"))
                if not invite_id:
                    c.execute("UPDATE inbound SET processed_at=? WHERE message_id=?", (iso(now), m.message_id))
                    self.db.add_event(c, None, None, now, "inbound_unmatched", {"from": m.sender, "subject": m.subject})
                    # an opt-out is honoured even when we can't tell which thread it belongs to
                    if OPT_OUT.search(clean_reply(m.body)):
                        self._suppress(c, m.sender, "opt-out in an unmatched email", m.message_id, now)
                    continue
            groups.setdefault((run_id, invite_id), []).append(m)

        self._prefetch(groups)
        for (run_id, invite_id), batch in groups.items():
            st = self.db.load_state(run_id, invite_id)
            run = self.db.run(run_id)
            ok = [m for m in batch if m.sender.lower() == st.creator_email.lower()]
            other = [m for m in batch if m.sender.lower() != st.creator_email.lower()]
            if ok:
                self._handle_creator_messages(run, st, ok, now)
            if other:
                st = self.db.load_state(run_id, invite_id)
                if st.is_final:
                    self._mark_processed(other, "ignored_other_sender_after_final", now)
                else:
                    self._run_event(st, {"type": "reply", "now": now, "sender_ok": False,
                                         "bodies": [m.body for m in other], "message_ids": [m.message_id for m in other],
                                         "thread_excerpt": self._thread_excerpt(st)},
                                    inbound=other, outcome="sender_mismatch")

    def _prefetch(self, groups) -> None:
        """Read every reply in this batch in parallel (AI readers take seconds per call)."""
        items = []
        for (run_id, invite_id), batch in groups.items():
            st = self.db.load_state(run_id, invite_id)
            run = self.db.run(run_id)
            if st is None or st.is_final or run["status"] == "COMPLETE" or st.llm_calls >= self.s.MAX_LLM_CALLS_PER_INVITE:
                continue
            ok = [m for m in batch if m.sender.lower() == st.creator_email.lower() and not m.auto_submitted]
            if not ok:
                continue
            cleaned = "\n\n".join(b for b in (clean_reply(m.body) for m in ok) if b)
            items.append((cleaned, InterpretContext(st.invite_id, st.campaign, st.deliverables, st.post_deadline,
                                                    st.current_offer, st.counter_used)))
        self.interpreter.prefetch(items)

    def _handle_creator_messages(self, run, st: InvitationState, msgs: list[InboundEmail], now: datetime) -> None:
        headered_auto = [m for m in msgs if m.auto_submitted]
        msgs = [m for m in msgs if not m.auto_submitted]
        if headered_auto:
            self._mark_processed(headered_auto, "auto_reply_header", now)
        if not msgs:
            return
        if st.is_final or run["status"] == "COMPLETE":
            self._late_reply(st, msgs, now)
            return
        self._run_event(st, {"type": "reply", "now": now, "sender_ok": True, "bodies": [m.body for m in msgs],
                             "message_ids": [m.message_id for m in msgs], "thread_excerpt": self._thread_excerpt(st)},
                        inbound=msgs, outcome="processed")

    def _late_reply(self, st: InvitationState, msgs: list[InboundEmail], now: datetime) -> None:
        """D7: never auto-reply to a closed thread. Honour opt-outs; forward to the manager once."""
        text = "\n\n".join(clean_reply(m.body) for m in msgs)
        with self.db.tx() as c:
            if OPT_OUT.search(text):
                self._suppress(c, st.creator_email, "opt-out after the invitation closed", msgs[-1].message_id, now)
            forward = (self.s.LATE_REPLY_FORWARD and not st.late_reply_forwarded
                       and st.status in ("NO_RESPONSE", "DECLINED") and not OPT_OUT.search(text) and text.strip())
            if forward:
                r = render_late_reply(st, text)
                self._queue(c, PlannedEmail(f"{st.run_id}:{st.invite_id}:late_reply", OutgoingEmail(
                    kind="manager", template="late_reply", to=st.manager_email, subject=r.subject, body=r.body,
                    invite_id=st.invite_id)), st.run_id, now)
                st = st.model_copy(update={"late_reply_forwarded": True})
                self.db.write_state(c, st, now)
            for m in msgs:
                c.execute("UPDATE inbound SET processed_at=?, outcome=? WHERE message_id=?",
                          (iso(now), "late_reply_forwarded" if forward else "late_reply_logged", m.message_id))
            self.db.add_event(c, st.run_id, st.invite_id, now, "late_reply", {"forwarded": bool(forward)})
        self.dispatch(st.run_id)

    def _route(self, m: InboundEmail) -> tuple[Optional[str], Optional[str]]:
        """Thread headers first, then [INV-xxx] in the subject (spec §7.2)."""
        for ref in [m.in_reply_to, *m.references]:
            if not ref:
                continue
            r = self.db.one("SELECT run_id, invite_id FROM outbox WHERE provider_message_id=? AND invite_id IS NOT NULL", (ref,))
            if r:
                return r["run_id"], r["invite_id"]
        mm = SUBJECT_INVITE_RE.search(m.subject or "")
        if mm:
            rows = self.db.q(
                "SELECT i.run_id, i.invite_id, i.creator_email FROM invitations i JOIN runs r ON r.run_id=i.run_id "
                "WHERE i.invite_id=? AND r.status IN ('RUNNING','PAUSED','COMPLETE') ORDER BY r.started_at DESC",
                (mm.group(1),))
            for r in rows:
                if r["creator_email"] == m.sender.lower():
                    return r["run_id"], r["invite_id"]
            if rows:
                return rows[0]["run_id"], rows[0]["invite_id"]
        return None, None

    def _mark_processed(self, msgs: list[InboundEmail], outcome: str, now: datetime) -> None:
        with self.db.tx() as c:
            for m in msgs:
                c.execute("UPDATE inbound SET processed_at=?, outcome=? WHERE message_id=?", (iso(now), outcome, m.message_id))

    # ================================================================ timers
    def _timers(self, run_id: str) -> None:
        run = self.db.run(run_id)
        if not run["started_at"]:
            return
        now = self.clock.now()
        deadline = datetime.fromisoformat(run["hard_deadline_at"])
        for st in self.db.run_states(run_id):
            if st.is_final:
                continue
            pending = self.db.one("SELECT 1 FROM inbound WHERE run_id=? AND invite_id=? AND processed_at IS NULL",
                                  (run_id, st.invite_id)) is not None
            ev = {"type": "timer", "now": now, "hard_deadline": deadline, "pending_inbound": pending,
                  "run_paused": run["status"] == "PAUSED", "thread_excerpt": self._thread_excerpt(st)}
            self._run_event(st, ev, quiet_if_nothing=True)

    # ================================================================ the core step
    def _run_event(self, st: InvitationState, ev: dict, inbound: Optional[list[InboundEmail]] = None,
                   outcome: str = "processed", quiet_if_nothing: bool = False) -> None:
        out = self.graph.invoke({"inv": st, "event": ev})
        action, new, emails = out["action"], out["new_inv"], out["emails"]
        now = ev["now"]
        if quiet_if_nothing and new == st and not emails:
            return
        with self.db.tx() as c:
            self.db.write_state(c, new, now)
            for pe in emails:
                self._queue(c, pe, new.run_id, now)
            if action.suppress:
                self._suppress(c, new.creator_email, "creator asked not to be emailed",
                               inbound[-1].message_id if inbound else None, now)
            for m in inbound or []:
                c.execute("UPDATE inbound SET processed_at=?, outcome=? WHERE message_id=?", (iso(now), outcome, m.message_id))
            if ev["type"] == "reply" and (out.get("interp") is not None or out.get("interp_error")):
                interp = out.get("interp")
                c.execute("INSERT INTO interpretations (run_id, invite_id, message_ids, interpreter, prompt_version, "
                          "cleaned_reply, output_json, error, at) VALUES (?,?,?,?,?,?,?,?,?)",
                          (new.run_id, new.invite_id, json.dumps(ev.get("message_ids", [])),
                           getattr(self.interpreter, "name", "?"), PROMPT_VERSION, out.get("cleaned"),
                           interp.model_dump_json() if interp else None, out.get("interp_error"), iso(now)))
            self.db.add_event(c, new.run_id, new.invite_id, now, f"{ev['type']}:{action.rule}", {
                "status": f"{st.status} -> {new.status}",
                "sends": [s.template + (f" ({s.amount})" if s.amount else "") for s in action.sends],
                "escalate": action.escalate, "note": action.note,
                "interp": out["interp"].model_dump(exclude_none=True) if out.get("interp") else None,
                "interp_error": out.get("interp_error"), "guard_blocks": out.get("guard_blocks") or None,
                "cleaned": out.get("cleaned"),
            })
        self.dispatch(new.run_id)

    # ================================================================ outbox + sending
    def _queue(self, c, pe: PlannedEmail, run_id: str, now: datetime) -> None:
        e = pe.email
        in_reply_to = None
        if e.invite_id and e.kind == "creator":
            r = c.execute("SELECT provider_message_id FROM outbox WHERE run_id=? AND invite_id=? AND kind='creator' "
                          "AND provider_message_id IS NOT NULL ORDER BY created_at DESC LIMIT 1", (run_id, e.invite_id)).fetchone()
            in_reply_to = r["provider_message_id"] if r else None
        c.execute("INSERT OR IGNORE INTO outbox (key, run_id, invite_id, kind, template, recipient, subject, body, "
                  "approved_amount, in_reply_to, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?, 'queued', ?)",
                  (pe.key, run_id, e.invite_id, e.kind, e.template, e.to.strip().lower(), e.subject, e.body,
                   e.approved_amount, in_reply_to, iso(now)))

    def _planning_guard_ctx(self, st: InvitationState) -> GuardContext:
        """Guard context while PLANNING an email. Pause switches are checked again at send time
        (the email then waits in the outbox), so they don't turn a decision into an escalation."""
        run = self.db.run(st.run_id)
        status = run["status"] if run else "RUNNING"
        return GuardContext(
            run_status="RUNNING" if status == "PAUSED" else status, pause_all_sends=False,
            suppressed=self.db.is_suppressed(st.creator_email), state=st,
            run_email_count=self._run_sent_count(st.run_id), max_emails_per_run=self.s.MAX_EMAILS_PER_RUN,
            max_outbound_per_invite=self.s.MAX_OUTBOUND_PER_INVITE)

    def _run_sent_count(self, run_id: str) -> int:
        return self.db.one("SELECT COUNT(*) n FROM outbox WHERE run_id=? AND status='sent'", (run_id,))["n"]

    def dispatch(self, run_id: Optional[str] = None) -> None:
        sql = "SELECT * FROM outbox WHERE status='queued'"
        args: tuple = ()
        if run_id:
            sql += " AND run_id=?"
            args = (run_id,)
        for row in self.db.q(sql + " ORDER BY created_at, rowid", args):
            self._send_row(row)

    def _send_row(self, row) -> None:
        now = self.clock.now()
        run = self.db.run(row["run_id"])
        st = self.db.load_state(row["run_id"], row["invite_id"]) if row["invite_id"] else None
        e = OutgoingEmail(kind=row["kind"], template=row["template"], to=row["recipient"], subject=row["subject"],
                          body=row["body"], approved_amount=row["approved_amount"], invite_id=row["invite_id"])
        if row["kind"] == "creator":
            # final re-check at send time, fail closed
            if self.s.PAUSE_ALL_SENDS or run["status"] == "PAUSED":
                return   # stays queued until sends resume
            reason = check(e, GuardContext(run_status=run["status"], pause_all_sends=False,
                                           suppressed=self.db.is_suppressed(e.to), state=st,
                                           run_email_count=self._run_sent_count(row["run_id"]),
                                           max_emails_per_run=self.s.MAX_EMAILS_PER_RUN))
            if reason:
                with self.db.tx() as c:
                    c.execute("UPDATE outbox SET status='blocked', error=? WHERE key=?", (reason, row["key"]))
                    self.db.add_event(c, row["run_id"], row["invite_id"], now, "send_blocked", {"key": row["key"], "reason": reason})
                if st and not st.is_final:
                    self._escalate_now(st, "guard_block", f"an outgoing email was blocked at send time: {reason}")
                return
        attempts = row["attempts"]
        delays = self.s.retry_delays or [1, 2, 4]
        err = None
        for i in range(len(delays) + 1):
            try:
                mid = self.provider.send(to=e.to, subject=e.subject, body=e.body, in_reply_to=row["in_reply_to"],
                                         now=now, idempotency_key=row["key"])
                if self._crash_after_provider_send:
                    raise RuntimeError("simulated crash after the provider accepted the email")
                with self.db.tx() as c:
                    c.execute("UPDATE outbox SET status='sent', provider_message_id=?, sent_at=?, attempts=? WHERE key=?",
                              (mid, iso(now), attempts + i + 1, row["key"]))
                    self.db.add_event(c, row["run_id"], row["invite_id"], now, "sent",
                                      {"template": row["template"], "to": row["kind"], "subject": row["subject"]})
                return
            except TransientSendError as exc:
                err = str(exc)
                if i < len(delays):
                    self.sleep(delays[i] * (1 + random.random() * 0.25))   # 1s, 2s, 4s + jitter (L8)
            except PermanentSendError as exc:
                with self.db.tx() as c:
                    c.execute("UPDATE outbox SET status='failed', error=?, attempts=? WHERE key=?",
                              (str(exc), attempts + i + 1, row["key"]))
                    self.db.add_event(c, row["run_id"], row["invite_id"], now, "send_failed_permanent",
                                      {"template": row["template"], "error": str(exc)})
                if row["kind"] == "creator" and st is not None:
                    self._escalate_now(st, "unreachable", f"email to the creator bounced: {exc}", force=True)
                return
        total = attempts + len(delays) + 1
        with self.db.tx() as c:
            c.execute("UPDATE outbox SET attempts=?, error=? WHERE key=?", (total, err, row["key"]))
            self.db.add_event(c, row["run_id"], row["invite_id"], now, "send_retry_queued",
                              {"template": row["template"], "attempts": total, "error": err})
        if row["kind"] == "creator" and total >= CREATOR_SEND_ROUNDS * (len(delays) + 1):
            with self.db.tx() as c:
                c.execute("UPDATE outbox SET status='failed' WHERE key=?", (row["key"],))
            if st is not None:
                self._escalate_now(st, "unreachable", f"email to the creator kept failing: {err}", force=True)

    def _escalate_now(self, st: InvitationState, reason: str, detail: str, force: bool = False) -> None:
        """Escalation outside the graph (send-time failures). `force` re-opens a CONFIRMED invite
        whose confirmation never reached the creator: no deal exists until they are told."""
        if st.is_final and not force:
            return
        if st.status == "ESCALATED":
            return
        now = self.clock.now()
        new = st.model_copy(update={"status": "ESCALATED", "is_final": True, "escalation_reason": reason,
                                    "escalation_detail": detail, "final_fee": None})
        r = render_escalation(new, reason, detail, "", self._thread_excerpt(st))
        with self.db.tx() as c:
            self.db.write_state(c, new, now)
            self._queue(c, PlannedEmail(f"{st.run_id}:{st.invite_id}:escalation", OutgoingEmail(
                kind="manager", template="escalation", to=st.manager_email, subject=r.subject, body=r.body,
                invite_id=st.invite_id)), st.run_id, now)
            self.db.add_event(c, st.run_id, st.invite_id, now, f"escalated:{reason}", {"detail": detail})
        self.dispatch(st.run_id)

    def _suppress(self, c, email: str, reason: str, source: Optional[str], now: datetime) -> None:
        c.execute("INSERT OR IGNORE INTO suppression (email, reason, source_message_id, created_at) VALUES (?,?,?,?)",
                  (email.strip().lower(), reason, source, iso(now)))
        # any creator email still waiting in the outbox for this address must not go out
        c.execute("UPDATE outbox SET status='blocked', error='recipient opted out' "
                  "WHERE status='queued' AND kind='creator' AND recipient=?", (email.strip().lower(),))
        self.db.add_event(c, None, None, now, "suppressed", {"reason": reason})

    def _pause_runs(self, run_ids: list[str], message: str, now: datetime) -> None:
        for rid in run_ids:
            run = self.db.run(rid)
            if run["status"] != "RUNNING":
                continue
            states = self.db.run_states(rid)
            managers = sorted({s.manager_email for s in states})
            r = render_system_alert(rid, message)
            with self.db.tx() as c:
                c.execute("UPDATE runs SET status='PAUSED', paused_reason=? WHERE run_id=?", ("inbox: " + message, rid))
                self.db.add_event(c, rid, None, now, "paused", message)
                n = c.execute("SELECT COUNT(*) n FROM events WHERE run_id=? AND type='paused'", (rid,)).fetchone()["n"]
                for m in managers:
                    self._queue(c, PlannedEmail(f"{rid}:alert:paused:{n}:{m}", OutgoingEmail(
                        kind="manager", template="system_alert", to=m, subject=r.subject, body=r.body)), rid, now)
            self.dispatch(rid)

    # ================================================================ completion + summary
    def _check_completion(self, run_id: str) -> None:
        states = self.db.run_states(run_id)
        if not states or not all(s.is_final for s in states):
            return
        now = self.clock.now()
        managers = sorted({s.manager_email for s in states})
        with self.db.tx() as c:
            for m in managers:
                key = f"{run_id}:summary:{m}"
                exists = c.execute("SELECT 1 FROM summaries WHERE run_id=? AND manager_email=?", (run_id, m)).fetchone()
                if exists:
                    continue
                mine = [s for s in states if s.manager_email == m]
                notes = None
                if self.s.SUMMARY_NOTES_BLOCK:
                    notes = [f"{s.invite_id}: {s.escalation_reason or s.decline_reason or ''}" for s in mine
                             if s.escalation_reason or s.decline_reason]
                r = render_summary(mine, notes)
                # the idempotency key is stored BEFORE sending: a restart can never send it twice
                c.execute("INSERT INTO summaries (run_id, manager_email, outbox_key, created_at) VALUES (?,?,?,?)",
                          (run_id, m, key, iso(now)))
                self._queue(c, PlannedEmail(key, OutgoingEmail(kind="manager", template="summary", to=m,
                                                               subject=r.subject, body=r.body)), run_id, now)
                self.db.add_event(c, run_id, None, now, "summary_queued", {"lines": len(mine)})
        self.dispatch(run_id)
        unsent = self.db.one("SELECT COUNT(*) n FROM outbox WHERE run_id=? AND template='summary' AND status!='sent'",
                             (run_id,))["n"]
        if unsent == 0:
            with self.db.tx() as c:
                c.execute("UPDATE runs SET status='COMPLETE', completed_at=? WHERE run_id=? AND status!='COMPLETE'",
                          (iso(now), run_id))
                self.db.add_event(c, run_id, None, now, "run_complete", None)

    # ================================================================ read models
    def _thread_excerpt(self, st: InvitationState) -> str:
        rows = self.db.q("SELECT created_at, template, subject, approved_amount FROM outbox WHERE run_id=? AND invite_id=? "
                         "AND kind='creator' AND status IN ('sent','queued') ORDER BY created_at", (st.run_id, st.invite_id))
        return "\n".join(f"  - {r['template']}{' at ' + str(r['approved_amount']) if r['approved_amount'] else ''}: "
                         f"{r['subject']}" for r in rows)

    def run_view(self, run_id: str) -> Optional[dict]:
        run = self.db.run(run_id)
        if run is None:
            return None
        states = self.db.run_states(run_id)
        events = [dict(r) for r in self.db.q("SELECT at, invite_id, type, detail_json FROM events WHERE run_id=? ORDER BY id", (run_id,))]
        outbox = [dict(r) for r in self.db.q("SELECT key, invite_id, kind, template, recipient, subject, body, "
                                             "approved_amount, status, attempts, error, created_at, sent_at "
                                             "FROM outbox WHERE run_id=? ORDER BY created_at, rowid", (run_id,))]
        now = self.clock.now()
        invites = []
        for s in states:
            nxt = None
            if not s.is_final and s.last_outbound_at and run["hard_deadline_at"]:
                if not s.reminder_sent:
                    nxt = ("reminder", iso(s.last_outbound_at + self.cfg.t_remind))
                elif s.reminder_sent_at:
                    nxt = ("give up", iso(s.reminder_sent_at + self.cfg.t_giveup))
            invites.append({**s.model_dump(mode="json"), "next_timer": nxt})
        counts: dict[str, int] = {}
        for s in states:
            counts[s.status] = counts.get(s.status, 0) + 1
        return {
            "run": dict(run) | {"report": json.loads(run["report_json"] or "{}")},
            "now": iso(now),
            "counts": counts,
            "summary_lines": summary_lines(states) if states and all(s.is_final for s in states) else None,
            "invitations": invites,
            "outbox": outbox,
            "events": events,
        }
