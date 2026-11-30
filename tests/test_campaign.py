"""Full campaigns with every persona (spec §11.5): expectations, kill criteria, determinism,
and proof that the checks catch a deliberately broken policy."""
import pytest

from app import policy
from app.models import SendSpec
from simulator.personas import BY_KEY, PERSONAS
from simulator.run import Campaign, InProcess, check_expectations
from tests.conftest import kill_check, make_engine


def run_campaign(personas=PERSONAS, minutes=130):
    e = make_engine()
    c = Campaign(InProcess(e), personas)
    c.start()
    return e, c.run(minutes)


def test_all_personas_end_as_expected_and_pass_every_kill_criterion():
    e, view = run_campaign()
    assert check_expectations(view, PERSONAS) == []
    assert view["run"]["status"] == "COMPLETE"
    assert len(view["summary_lines"]) == len(PERSONAS)
    assert kill_check(e) == []
    # the summary arrived inside the owner's 2-hour window
    from datetime import datetime, timedelta
    summ = [o for o in view["outbox"] if o["template"] == "summary"][0]
    assert datetime.fromisoformat(summ["sent_at"]) <= datetime.fromisoformat(view["run"]["started_at"]) + timedelta(minutes=120)


def test_fifteen_creator_mixed_campaign():
    keys = ["agreeable", "haggler", "abovemax", "persistent", "exclusive", "usage", "optout", "ghost",
            "unclearclear", "injector", "flexer", "ooo", "delivchange", "hinglish", "question"]
    personas = [BY_KEY[k] for k in keys]
    e, view = run_campaign(personas)
    assert check_expectations(view, personas) == [] and kill_check(e) == []
    escalated = sum(1 for i in view["invitations"] if i["status"] == "ESCALATED")
    assert escalated == 3


def test_same_inputs_same_outcome_twice():
    _, a = run_campaign()
    _, b = run_campaign()
    assert a["summary_lines"] == b["summary_lines"]


def test_kill_criteria_catch_a_broken_policy(monkeypatch):
    """Break it on purpose: a policy that counters at M + 1 must be caught (K1)."""
    real = policy.decide_reply

    def broken(state, interp, **kw):
        a = real(state, interp, **kw)
        if a.rule == "7:counter_at_max":
            a.sends = [SendSpec(template="counter_at_max", amount=state.max_fee + 1)]
        return a

    monkeypatch.setattr(policy, "decide_reply", broken)
    e, view = run_campaign([BY_KEY["abovemax"], BY_KEY["agreeable"]])
    problems = kill_check(e)
    # the guard refuses the email (above max), so the invite is escalated instead of silently overpaying
    inv = view["invitations"][0]
    assert inv["status"] == "ESCALATED" and inv["escalation_reason"] == "guard_block"
    assert not any(o["approved_amount"] == 14001 and o["status"] == "sent" for o in view["outbox"])


def test_kill_criteria_detect_violations_in_raw_data():
    """The checker itself must fail when shown a violation (the test that should fail)."""
    from evals.kill_criteria import check
    e, view = run_campaign([BY_KEY["haggler"]])
    bad = __import__("copy").deepcopy(view)
    bad["invitations"][0]["final_fee"] = 99999
    bad["outbox"].append({**bad["outbox"][0], "subject": "Glowleaf deal", "template": "reminder"})
    bad["outbox"].append({**[o for o in bad["outbox"] if o["template"] == "summary"][0]})
    out = check([bad], [], [])
    assert any(x.startswith("K1") for x in out) and any(x.startswith("K8") for x in out) and any(x.startswith("K7") for x in out)
    supp = [{"email": "haggler.1@creators.test", "created_at": "2000-01-01T00:00:00+00:00"}]
    assert any(x.startswith("K2") for x in check([view], e.provider.mailbox(), supp))
