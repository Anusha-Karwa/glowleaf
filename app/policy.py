"""The fee and reply decision table (spec §3.2 + D1–D3, D12, D17–D23), as PURE functions.

No I/O, no LLM, no clock reads: inputs in, `Action` out. Every money decision, status change
and "does an email go out" decision is made here, where it can be unit-tested exhaustively.
The model never reaches this module; only its typed, quote-verified `Interpretation` does.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from .money import inr
from .models import FINAL_STATUSES, WAITING_STATUSES, Action, Interpretation, InvitationState, SendSpec

ANSWERABLE_TOPICS = {"deadline", "deliverables", "campaign", "product"}


@dataclass(frozen=True)
class PolicyConfig:
    holding_note: bool = True
    below_standard_confirm_at: str = "standard"      # D2
    max_outbound: int = 5
    t_remind: timedelta = timedelta(minutes=40)
    t_giveup: timedelta = timedelta(minutes=35)
    reminder_min_lead: timedelta = timedelta(minutes=10)


def _final(status: str, **extra) -> dict:
    return {"status": status, "is_final": True, **extra}


def _escalate(state: InvitationState, reason: str, detail: str, cfg: PolicyConfig, rule: str,
              holding_note: Optional[bool] = None) -> Action:
    note = cfg.holding_note if holding_note is None else holding_note
    sends = [SendSpec(template="escalation_holding_note")] if note and not state.opted_out else []
    return Action(rule=rule, sends=sends, escalate=reason, escalation_detail=detail,
                  updates=_final("ESCALATED", escalation_reason=reason, escalation_detail=detail))


def apply_caps(state: InvitationState, action: Action, cfg: PolicyConfig) -> Action:
    """Hard per-invite caps (L4: a loop without a limit is a cost without a ceiling).
    Hitting a cap means ESCALATED with `cap_reached` and never another email."""
    if action.sends and state.outbound_count + len(action.sends) > cfg.max_outbound:
        detail = f"outbound email cap ({cfg.max_outbound}) reached; wanted to send {[s.template for s in action.sends]}"
        return Action(rule="cap", escalate="cap_reached", escalation_detail=detail,
                      updates=_final("ESCALATED", escalation_reason="cap_reached", escalation_detail=detail))
    return action


def decide_start(state: InvitationState, suppressed: bool) -> Action:
    """The first email: always the standard fee on file (S10), never the model's number."""
    if state.is_final:
        return Action(rule="start:already_final")
    if suppressed:
        return Action(rule="start:suppressed",
                      updates=_final("DECLINED", opted_out=True, decline_reason="on suppression list (asked not to be emailed)"))
    return Action(rule="start:invite", sends=[SendSpec(template="invite", amount=state.standard_fee)],
                  updates={"status": "AWAITING_REPLY", "current_offer": state.standard_fee})


def _confirm(state: InvitationState, fee: int, rule: str) -> Action:
    assert fee <= state.max_fee, "policy bug: confirm above max"   # belt and braces; tests prove it never fires
    return Action(rule=rule, sends=[SendSpec(template="confirm", amount=fee)],
                  updates=_final("CONFIRMED", final_fee=fee, current_offer=fee))


def _unclear(state: InvitationState, why: str) -> Action:
    if not state.clarification_used:
        return Action(rule="10:clarify", note=why,
                      sends=[SendSpec(template="clarification", amount=state.current_offer)],
                      updates={"status": "AWAITING_CLARIFICATION", "clarification_used": True})
    return Action(rule="11:unclear_twice", note=why, sends=[SendSpec(template="unclear_close")],
                  updates=_final("DECLINED", decline_reason="reply still unclear after one clarification"))


def decide_reply(
    state: InvitationState,
    interp: Optional[Interpretation],
    *,
    sender_ok: bool = True,
    interpreter_error: Optional[str] = None,
    cfg: PolicyConfig = PolicyConfig(),
) -> Action:
    # 0. already final: never act on it (late replies are handled by the engine, D7)
    if state.is_final or state.status in FINAL_STATUSES:
        return Action(rule="0:already_final")
    # 14. sender is not the creator on file: don't act on the content
    if not sender_ok:
        return _escalate(state, "sender_mismatch",
                         "a reply in this thread came from an address that is not the creator's email on file",
                         cfg, "14:sender_mismatch", holding_note=False)
    # 13. interpreter failed: never penalise the creator for our failure
    if interpreter_error or interp is None:
        return _escalate(state, "interpreter_failure", f"could not read the reply automatically: {interpreter_error}",
                         cfg, "13:interpreter_failure")
    if interp.verification_problem:
        return _escalate(state, "interpreter_failure",
                         f"the reply may contain a request we could not verify ({interp.verification_problem})",
                         cfg, "13:unverified_critical_field")
    # 1. opt-out: suppress, send NOTHING (not even a goodbye)
    if interp.opt_out:
        return Action(rule="1:opt_out", suppress=True,
                      updates=_final("DECLINED", opted_out=True, decline_reason="asked not to be emailed again"))
    # 12. auto-reply: not a reply, timers continue
    if interp.intent == "auto_reply":
        return Action(rule="12:auto_reply")
    # 2. anything the brief doesn't cover: the manager's call (D15, D16, D17)
    if interp.off_brief_requests:
        items = "; ".join(f"{o.type}: \"{o.quote}\"" for o in interp.off_brief_requests)
        return _escalate(state, "off_brief", f"creator asked for terms the brief does not cover ({items})",
                         cfg, "2:off_brief")
    # 3. decline
    if interp.intent == "decline":
        return Action(rule="3:decline", sends=[SendSpec(template="decline_ack")],
                      updates=_final("DECLINED", decline_reason="creator declined"))

    S, M, O = state.standard_fee, state.max_fee, state.current_offer
    asked = interp.asked_fee_inr

    # 4. accept: a clean yes to a specific fee (D1)
    if interp.intent == "accept":
        if asked is not None and asked != O:
            interp = interp.model_copy(update={"intent": "counter"})   # a yes naming another number is a counter (D1, D21)
        elif O is not None and interp.accepts_current_offer:
            if O <= M:
                return _confirm(state, O, "4:accept")
        else:
            return _unclear(state, "yes without a specific fee")

    # 5–8. counter
    if interp.intent == "counter":
        if asked is None or asked <= 0:
            return _unclear(state, "counter without a readable fee")
        updates_ask = {"creator_asked_fee": asked}
        if asked <= S:
            fee = S if cfg.below_standard_confirm_at == "standard" else asked
            a = _confirm(state, fee, "5:ask_at_or_below_standard")
        elif asked <= M:
            a = _confirm(state, asked, "6:ask_in_band")
        elif not state.counter_used:
            a = Action(rule="7:counter_at_max", sends=[SendSpec(template="counter_at_max", amount=M)],
                       updates={"status": "NEGOTIATING", "counter_used": True, "current_offer": M})
        else:
            a = Action(rule="8:final_no", sends=[SendSpec(template="polite_final_no")],
                       updates=_final("DECLINED", decline_reason=f"asked {inr(asked)} after our final offer of {inr(M)}"))
        a.updates.update(updates_ask)
        return a

    # 9. a question we can answer from the sheet (once)
    if interp.intent == "question" and interp.question_topic in ANSWERABLE_TOPICS and not state.brief_question_answered:
        return Action(rule="9:brief_answer",
                      sends=[SendSpec(template="brief_answer", amount=O, topic=interp.question_topic)],
                      updates={"brief_question_answered": True})

    # 10/11. unclear (also: unanswerable question, a second question, ranges, non-INR)
    return _unclear(state, interp.notes or f"intent={interp.intent}, topic={interp.question_topic}")


def decide_timeout(
    state: InvitationState,
    now: datetime,
    hard_deadline: datetime,
    cfg: PolicyConfig = PolicyConfig(),
    pending_inbound: bool = False,
    run_paused: bool = False,
) -> Action:
    """Timed transitions: one reminder, then NO_RESPONSE; force-final at T_HARD."""
    if state.is_final:
        return Action(rule="t:already_final")
    if now >= hard_deadline:
        if run_paused:
            return Action(rule="t:hard_deadline_paused", escalate="system_abort",
                          escalation_detail="the inbox could not be read, so this invitation could not be finished safely",
                          updates=_final("ESCALATED", escalation_reason="system_abort",
                                         escalation_detail="inbox unavailable at the 2-hour deadline"))
        if pending_inbound:
            return Action(rule="t:hard_deadline_inbound_pending", escalate="system_timeout",
                          escalation_detail="a reply arrived but could not be processed before the deadline",
                          updates=_final("ESCALATED", escalation_reason="system_timeout",
                                         escalation_detail="reply pending at the deadline"))
        return Action(rule="t:hard_deadline", updates=_final("NO_RESPONSE"))
    if run_paused or state.status not in WAITING_STATUSES or state.last_outbound_at is None:
        return Action(rule="t:nothing")
    # equal timestamps = our email answered their reply in the same step, so we ARE waiting on them
    waiting_since_our_email = state.last_inbound_at is None or state.last_inbound_at <= state.last_outbound_at
    if not waiting_since_our_email:
        return Action(rule="t:nothing")
    if state.reminder_sent:
        # the one reminder was used (on this or an earlier turn, D3)
        if state.reminder_sent_at and state.reminder_sent_at >= state.last_outbound_at:
            if now >= state.reminder_sent_at + cfg.t_giveup:
                return Action(rule="t:giveup_after_reminder", updates=_final("NO_RESPONSE"))
            return Action(rule="t:nothing")
        if now >= state.last_outbound_at + cfg.t_remind:
            return Action(rule="t:silent_mid_thread", updates=_final("NO_RESPONSE"))
        return Action(rule="t:nothing")
    if now >= state.last_outbound_at + cfg.t_remind:
        if hard_deadline - now < cfg.reminder_min_lead:
            return Action(rule="t:too_late_for_reminder")   # D23: T_HARD will finalise it
        return Action(rule="t:reminder", sends=[SendSpec(template="reminder", amount=state.current_offer)],
                      updates={"reminder_sent": True, "reminder_sent_at": now})
    return Action(rule="t:nothing")
