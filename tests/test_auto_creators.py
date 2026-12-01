"""Automatic creators: replies come from the roster's creator_demand column."""
import inspect
from datetime import date

import pytest

from app.config import Settings
from app.creator_sim import describe, next_reply, parse_demand
from app.interpreter import InterpretContext, build_user_message
from app.oneshot import process
from scripts.make_sample_roster import DEMO
from tests.conftest import TEMPLATE

DEMO_FILE = TEMPLATE.parent / "demo_roster_20.xlsx"
RULES = Settings(INTERPRETER="rules")


@pytest.mark.parametrize("raw,kind,fee,mn", [
    ("12000", "fee", 12000, None), ("12k", "fee", 12000, None), ("₹12,000", "fee", 12000, None),
    ("Rs 12000/-", "fee", 12000, None), ("20000, min 14000", "fee", 20000, 14000), ("20k (will accept 15k)", "fee", 20000, 15000),
    ("yes", "yes", None, None), ("Accept", "yes", None, None), ("no", "no", None, None), ("not interested", "no", None, None),
    ("no reply", "silent", None, None), ("", "silent", None, None), ("stop emailing", "stop", None, None),
    ("unsubscribe", "stop", None, None), ("maybe", "unclear", None, None),
    ("Yes, but I need exclusivity", "text", None, None),
])
def test_parse_demand(raw, kind, fee, mn):
    d = parse_demand(raw)
    assert (d.kind, d.fee, d.min_fee) == (kind, fee, mn)
    assert describe(raw)


def test_creator_insists_after_counter_offer():
    assert "₹20,000" in next_reply("20000", "invite", 10000, 0)
    assert next_reply("20000", "counter_at_max", 14000, 1) == "Oh no, this is not possible. I want ₹20,000 only."
    assert "₹14,000 works" in next_reply("20000, min 14000", "counter_at_max", 14000, 1)
    assert next_reply("20000", "polite_final_no", None, 2) is None
    assert next_reply("no reply", "invite", 10000, 0) is None and next_reply("no reply", "reminder", 10000, 0) is None


def test_demo_roster_runs_by_itself_and_every_creator_ends_correctly():
    r = process(DEMO_FILE.read_bytes(), "demo.xlsx", "", None, RULES)
    assert r["status"] == "COMPLETE" and r["replies_used"] == {}
    want = {1: "CONFIRMED | 10000", 2: "CONFIRMED | 11000", 3: "CONFIRMED | 16000", 4: "DECLINED", 5: "ESCALATED",
            6: "ESCALATED", 7: "DECLINED", 8: "NO_RESPONSE", 9: "CONFIRMED | 14000", 10: "DECLINED", 11: "DECLINED",
            12: "DECLINED", 13: "CONFIRMED | 15000", 14: "CONFIRMED | 6000", 15: "ESCALATED", 16: "CONFIRMED | 11000",
            17: "CONFIRMED | 14000", 18: "NO_RESPONSE", 19: "CONFIRMED | 11000", 20: "ESCALATED"}
    for i, line in enumerate(r["summary_lines"], 1):
        assert line.startswith(f"INV-{i:03d} | {want[i]}"), (DEMO[i - 1], line)
    # never above max, never an email after an opt-out, the counter-offer story for the insisting creator
    kabir = [e for e in r["emails"] if e["to"] == "kabir.mehta@example.com"]
    assert [e["template"] for e in kabir] == ["invite", "counter_at_max", "polite_final_no"]
    assert [e["template"] for e in r["emails"] if e["to"] == "meera.joshi@example.com"] == ["invite"]


def test_scripted_replies_override_the_demand_column():
    r = process((TEMPLATE.parent / "sample_roster.xlsx").read_bytes(), "s.xlsx", "", {"INV-001": ["Not this time, thanks"]}, RULES)
    assert r["summary_lines"] == ["INV-001 | DECLINED | -"]
    r = process((TEMPLATE.parent / "sample_roster.xlsx").read_bytes(), "s.xlsx", "", None, RULES)
    assert r["summary_lines"] == ["INV-001 | CONFIRMED | 12000"]          # sample demand is 12000


def test_negotiating_side_never_sees_the_demand():
    assert "demand" not in inspect.signature(InterpretContext).parameters
    msg = build_user_message("My fee for this is ₹20,000.", InterpretContext("INV-001", "Camp", "1 Reel", date(2027, 1, 1), 10000, False))
    assert "demand" not in msg.lower()
    src = inspect.getsource(__import__("app.policy", fromlist=["x"]))
    assert "creator_demand" not in src
