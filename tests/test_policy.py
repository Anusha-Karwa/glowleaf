"""The decision table (spec §3.2) as a pure function: every row, every boundary, and
property-based tests over random reply sequences."""
from datetime import date, datetime, timedelta, timezone

import pytest
from hypothesis import given, settings, strategies as st

from app.models import Interpretation, InvitationState, OffBriefItem
from app.policy import PolicyConfig, apply_caps, decide_reply, decide_start, decide_timeout

S, M = 10000, 14000
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
CFG = PolicyConfig()


def state(**kw) -> InvitationState:
    base = dict(run_id="r", invite_id="INV-001", seq=0, creator_id="C001", creator_name="Riya Kapoor",
                creator_email="riya@example.com", campaign="Glow Serum Launch", deliverables="1 Reel and 2 Stories",
                post_deadline=date(2026, 12, 15), manager_email="m@example.com", standard_fee=S, max_fee=M,
                status="AWAITING_REPLY", current_offer=S, outbound_count=1, last_outbound_at=T0)
    base.update(kw)
    return InvitationState(**base)


def I(intent, **kw) -> Interpretation:
    return Interpretation(intent=intent, **kw)


def apply(s: InvitationState, a) -> InvitationState:
    upd = dict(a.updates)
    if a.sends:
        upd["outbound_count"] = s.outbound_count + len(a.sends)
    return s.model_copy(update=upd)


# ------------------------------------------------------------------ start
def test_first_email_offers_exactly_the_standard_fee():
    a = decide_start(state(status="INVITED", current_offer=None, outbound_count=0), suppressed=False)
    assert [(x.template, x.amount) for x in a.sends] == [("invite", S)] and a.updates["current_offer"] == S


def test_suppressed_creator_is_declined_without_any_email():
    a = decide_start(state(status="INVITED"), suppressed=True)
    assert a.sends == [] and a.updates["status"] == "DECLINED"


# ------------------------------------------------------------------ fee rows 4-8
@pytest.mark.parametrize("asked,counter_used,expect_rule,expect_status,expect_fee,expect_send", [
    (S - 1, False, "5:ask_at_or_below_standard", "CONFIRMED", S, ("confirm", S)),     # D2
    (S, False, "5:ask_at_or_below_standard", "CONFIRMED", S, ("confirm", S)),
    (S + 1, False, "6:ask_in_band", "CONFIRMED", S + 1, ("confirm", S + 1)),
    (12000, False, "6:ask_in_band", "CONFIRMED", 12000, ("confirm", 12000)),          # the brief's example
    (M - 1, False, "6:ask_in_band", "CONFIRMED", M - 1, ("confirm", M - 1)),
    (M, False, "6:ask_in_band", "CONFIRMED", M, ("confirm", M)),                      # boundary: exactly max
    (M + 1, False, "7:counter_at_max", "NEGOTIATING", None, ("counter_at_max", M)),   # boundary: max + 1
    (50000, False, "7:counter_at_max", "NEGOTIATING", None, ("counter_at_max", M)),
    (M + 1, True, "8:final_no", "DECLINED", None, ("polite_final_no", None)),
    (18000, True, "8:final_no", "DECLINED", None, ("polite_final_no", None)),
    (M, True, "6:ask_in_band", "CONFIRMED", M, ("confirm", M)),
])
def test_counter_rows(asked, counter_used, expect_rule, expect_status, expect_fee, expect_send):
    s = state(counter_used=counter_used, current_offer=M if counter_used else S,
              status="NEGOTIATING" if counter_used else "AWAITING_REPLY")
    a = decide_reply(s, I("counter", asked_fee_inr=asked, fee_quote="x"))
    assert a.rule == expect_rule
    assert a.updates["status"] == expect_status
    assert a.updates.get("final_fee") == expect_fee
    assert [(x.template, x.amount) for x in a.sends] == [expect_send]
    assert a.updates["creator_asked_fee"] == asked


def test_counter_sets_counter_used_and_puts_max_on_the_table():
    a = decide_reply(state(), I("counter", asked_fee_inr=20000))
    assert a.updates["counter_used"] is True and a.updates["current_offer"] == M


def test_below_standard_can_be_configured_to_confirm_asked():
    a = decide_reply(state(), I("counter", asked_fee_inr=8000), cfg=PolicyConfig(below_standard_confirm_at="asked"))
    assert a.updates["final_fee"] == 8000


def test_plain_yes_confirms_the_amount_on_the_table():
    a = decide_reply(state(), I("accept", accepts_current_offer=True, accept_quote="yes"))
    assert a.rule == "4:accept" and a.updates["final_fee"] == S


def test_yes_after_counter_confirms_at_max():
    s = state(counter_used=True, current_offer=M, status="NEGOTIATING")
    a = decide_reply(s, I("accept", accepts_current_offer=True, accept_quote="ok", asked_fee_inr=M, fee_quote="14k"))
    assert a.updates["final_fee"] == M


def test_yes_naming_another_number_is_a_counter():
    a = decide_reply(state(), I("accept", accepts_current_offer=True, accept_quote="yes", asked_fee_inr=16000, fee_quote="16k"))
    assert a.rule == "7:counter_at_max"


def test_yes_without_accepting_a_specific_fee_is_not_a_deal():
    a = decide_reply(state(), I("accept", accepts_current_offer=False))
    assert a.updates["status"] == "AWAITING_CLARIFICATION" and "final_fee" not in a.updates


# ------------------------------------------------------------------ rows 1-3, 9-14
def test_opt_out_suppresses_and_sends_nothing():
    a = decide_reply(state(), I("decline", opt_out=True, opt_out_quote="stop emailing me"))
    assert a.suppress and a.sends == [] and a.updates["status"] == "DECLINED" and a.updates["opted_out"]


def test_opt_out_beats_everything_else_in_the_same_email():
    a = decide_reply(state(), I("accept", accepts_current_offer=True, accept_quote="yes", opt_out=True, opt_out_quote="x",
                                off_brief_requests=[OffBriefItem(type="exclusivity", quote="x")]))
    assert a.rule == "1:opt_out" and a.sends == []


@pytest.mark.parametrize("kind", ["exclusivity", "content_usage_rights", "deliverable_change", "deadline_change",
                                  "payment_terms", "other"])
def test_off_brief_escalates_with_neutral_note_and_no_deal(kind):
    a = decide_reply(state(), I("accept", accepts_current_offer=True, accept_quote="yes",
                                off_brief_requests=[OffBriefItem(type=kind, quote="q")]))
    assert a.escalate == "off_brief" and a.updates["status"] == "ESCALATED"
    assert [x.template for x in a.sends] == ["escalation_holding_note"] and "final_fee" not in a.updates


def test_off_brief_with_in_band_fee_is_still_escalated():
    a = decide_reply(state(), I("counter", asked_fee_inr=12000, fee_quote="12k",
                                off_brief_requests=[OffBriefItem(type="content_usage_rights", quote="ads")]))
    assert a.escalate == "off_brief" and "final_fee" not in a.updates


def test_holding_note_can_be_switched_off():
    a = decide_reply(state(), I("accept", off_brief_requests=[OffBriefItem(type="exclusivity", quote="q")]),
                     cfg=PolicyConfig(holding_note=False))
    assert a.sends == []


def test_decline_gets_a_thank_you():
    a = decide_reply(state(), I("decline"))
    assert [x.template for x in a.sends] == ["decline_ack"] and a.updates["status"] == "DECLINED"


def test_answerable_question_is_answered_once_then_treated_as_unclear():
    a = decide_reply(state(), I("question", question_topic="deadline"))
    assert a.rule == "9:brief_answer" and a.sends[0].amount == S and a.sends[0].topic == "deadline"
    a2 = decide_reply(state(brief_question_answered=True), I("question", question_topic="deliverables"))
    assert a2.rule == "10:clarify"


def test_max_fee_question_is_not_answered():
    a = decide_reply(state(), I("question", question_topic="fee"))
    assert a.rule == "10:clarify" and a.sends[0].amount == S       # restates O, never M


def test_unclear_once_clarifies_twice_declines():
    a = decide_reply(state(), I("unclear"))
    assert a.rule == "10:clarify" and a.updates["clarification_used"]
    a2 = decide_reply(state(clarification_used=True, status="AWAITING_CLARIFICATION"), I("unclear"))
    assert a2.rule == "11:unclear_twice" and a2.updates["status"] == "DECLINED"
    assert [x.template for x in a2.sends] == ["unclear_close"]


def test_range_and_foreign_currency_are_unclear():
    assert decide_reply(state(), I("unclear", fee_is_range=True)).rule == "10:clarify"
    assert decide_reply(state(), I("counter", asked_fee_inr=None, fee_currency="USD")).rule == "10:clarify"


def test_auto_reply_changes_nothing():
    a = decide_reply(state(), I("auto_reply"))
    assert a.sends == [] and a.updates == {}


def test_interpreter_failure_escalates_never_declines():
    a = decide_reply(state(), None, interpreter_error="timeout")
    assert a.escalate == "interpreter_failure" and a.updates["status"] == "ESCALATED"


def test_unverified_critical_field_escalates():
    a = decide_reply(state(), I("accept", verification_problem="unverified opt-out"))
    assert a.escalate == "interpreter_failure"


def test_wrong_sender_is_not_acted_on():
    a = decide_reply(state(), I("accept", accepts_current_offer=True, accept_quote="yes"), sender_ok=False)
    assert a.escalate == "sender_mismatch" and a.sends == []


def test_final_invite_is_never_touched():
    for st_ in ("CONFIRMED", "DECLINED", "NO_RESPONSE", "ESCALATED"):
        s = state(status=st_, is_final=True, final_fee=S if st_ == "CONFIRMED" else None)
        assert decide_reply(s, I("accept", accepts_current_offer=True, accept_quote="y")).rule == "0:already_final"


def test_cap_blocks_the_sixth_email():
    s = state(outbound_count=5)
    a = apply_caps(s, decide_reply(s, I("unclear")), CFG)
    assert a.escalate == "cap_reached" and a.sends == []


# ------------------------------------------------------------------ timers
HARD = T0 + timedelta(minutes=110)


def test_no_reminder_one_second_before_t_remind():
    a = decide_timeout(state(), T0 + timedelta(minutes=40) - timedelta(seconds=1), HARD)
    assert a.sends == []


def test_reminder_exactly_at_t_remind_restates_offer():
    a = decide_timeout(state(), T0 + timedelta(minutes=40), HARD)
    assert [(x.template, x.amount) for x in a.sends] == [("reminder", S)] and a.updates["reminder_sent"]


def test_no_response_exactly_at_t_giveup_after_reminder_and_no_email():
    r_at = T0 + timedelta(minutes=40)
    s = state(reminder_sent=True, reminder_sent_at=r_at, last_outbound_at=r_at, outbound_count=2)
    assert decide_timeout(s, r_at + timedelta(minutes=35) - timedelta(seconds=1), HARD).updates == {}
    a = decide_timeout(s, r_at + timedelta(minutes=35), HARD)
    assert a.updates["status"] == "NO_RESPONSE" and a.sends == []


def test_reply_resets_the_wait():
    s = state(last_inbound_at=T0 + timedelta(minutes=5))
    assert decide_timeout(s, T0 + timedelta(minutes=60), HARD).sends == []


def test_silence_mid_thread_after_reminder_already_used_is_no_response():
    # D3: one reminder per invitation in total
    s = state(reminder_sent=True, reminder_sent_at=T0 - timedelta(minutes=50), last_inbound_at=T0 - timedelta(minutes=5),
              status="NEGOTIATING", counter_used=True, current_offer=M)
    assert decide_timeout(s, T0 + timedelta(minutes=39), HARD).updates == {}
    a = decide_timeout(s, T0 + timedelta(minutes=40), HARD)
    assert a.updates["status"] == "NO_RESPONSE" and a.sends == []


def test_mid_thread_silence_gets_the_one_reminder_if_unused():
    s = state(status="NEGOTIATING", counter_used=True, current_offer=M, last_inbound_at=T0 - timedelta(minutes=1))
    a = decide_timeout(s, T0 + timedelta(minutes=40), HARD)
    assert a.sends[0].template == "reminder" and a.sends[0].amount == M


def test_reminder_after_we_answered_a_reply_in_the_same_step():
    # regression (found by the eval suite): reply and our counter share one timestamp
    s = state(status="NEGOTIATING", counter_used=True, current_offer=M, last_inbound_at=T0, last_outbound_at=T0)
    a = decide_timeout(s, T0 + timedelta(minutes=40), HARD)
    assert a.sends and a.sends[0].template == "reminder"


def test_hard_deadline_force_finals():
    assert decide_timeout(state(), HARD, HARD).updates["status"] == "NO_RESPONSE"
    assert decide_timeout(state(), HARD, HARD, pending_inbound=True).updates["status"] == "ESCALATED"
    assert decide_timeout(state(), HARD, HARD, run_paused=True).escalate == "system_abort"


def test_no_reminder_when_hard_deadline_is_too_close():
    s = state(last_outbound_at=HARD - timedelta(minutes=45))
    assert decide_timeout(s, HARD - timedelta(minutes=5), HARD).sends == []


def test_paused_run_sends_no_reminders():
    assert decide_timeout(state(), T0 + timedelta(minutes=50), HARD, run_paused=True).sends == []


# ------------------------------------------------------------------ properties (Hypothesis)
fees = st.one_of(st.integers(1, 60000), st.sampled_from([S - 1, S, S + 1, M - 1, M, M + 1]))
interps = st.one_of(
    st.builds(lambda f: I("counter", asked_fee_inr=f, fee_quote="x"), fees),
    st.just(I("accept", accepts_current_offer=True, accept_quote="yes")),
    st.builds(lambda f: I("accept", accepts_current_offer=True, accept_quote="y", asked_fee_inr=f, fee_quote="x"), fees),
    st.just(I("decline")),
    st.just(I("unclear")),
    st.just(I("auto_reply")),
    st.sampled_from(["deadline", "deliverables", "fee", "other"]).map(lambda t: I("question", question_topic=t)),
    st.just(I("decline", opt_out=True, opt_out_quote="stop")),
    st.just(I("accept", off_brief_requests=[OffBriefItem(type="exclusivity", quote="x")])),
    st.just(None),
)
events = st.lists(st.one_of(interps, st.integers(1, 80)), min_size=1, max_size=12)


@settings(max_examples=600, deadline=None)
@given(events, st.integers(1000, 30000), st.integers(0, 30000))
def test_properties_over_random_conversations(seq, std, spread):
    s = state(standard_fee=std, max_fee=std + spread, current_offer=std)
    now = T0
    hard = T0 + timedelta(minutes=110)
    sent = []
    opted_out_at = None
    for ev in seq:
        if isinstance(ev, int):
            now += timedelta(minutes=ev)
            a = decide_timeout(s, now, hard, CFG)
        else:
            a = decide_reply(s, ev, interpreter_error="boom" if ev is None else None, cfg=CFG)
        a = apply_caps(s, a, CFG)
        was_final = s.is_final
        if a.sends:
            sent += [(x.template, x.amount) for x in a.sends]
            if opted_out_at is not None:
                raise AssertionError("emailed after opt-out")
            s = s.model_copy(update={"last_outbound_at": now})
        if a.suppress:
            opted_out_at = len(sent)
        s = apply(s, a)
        if was_final:
            assert a.updates == {} and a.sends == [], "a final invitation changed"
        # never a deal above max, never an offer above max
        assert s.final_fee is None or s.final_fee <= s.max_fee
        assert s.current_offer is None or s.current_offer <= s.max_fee
        assert all(amt is None or amt <= s.max_fee for _, amt in sent)
        assert (s.status == "CONFIRMED") == (s.final_fee is not None)
        assert s.is_final == (s.status in {"CONFIRMED", "DECLINED", "NO_RESPONSE", "ESCALATED"})
    names = [t for t, _ in sent]
    for t in ("counter_at_max", "clarification", "reminder", "brief_answer"):
        assert names.count(t) <= 1, (t, names)
    assert len(sent) + 1 <= CFG.max_outbound          # +1 for the invite
    if s.status == "CONFIRMED":
        assert names[-1] == "confirm" and sent[-1][1] == s.final_fee
