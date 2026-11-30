"""Interpreter: labelled dataset accuracy, quote verification, and the 'send less' prompt rules."""
from datetime import date
from pathlib import Path

import pytest
import yaml

from app.cleaning import clean_reply
from app.interpreter import (InterpretContext, RuleInterpreter, build_user_message, verify_quotes)
from app.models import Interpretation, OffBriefItem

CASES = yaml.safe_load((Path(__file__).resolve().parents[1] / "evals/cases/interpretation.yaml").read_text())


def ctx(offer=10000, counter_used=False):
    return InterpretContext("INV-001", "Glow Serum Launch", "1 Reel and 2 Stories", date(2026, 12, 15), offer, counter_used)


def run_case(c, interp=RuleInterpreter()):
    cleaned = clean_reply(c["text"])
    return verify_quotes(interp.interpret(cleaned, ctx(c.get("offer", 10000), c.get("counter_used", False))), cleaned)


def score(results):
    ok = [r for r in results if r[1]]
    return len(ok) / len(results)


def test_dataset_size_and_mix():
    assert len(CASES) >= 120
    assert sum(1 for c in CASES if c.get("lang") == "hinglish") >= 10
    intents = {c["expect"]["intent"] for c in CASES}
    assert intents == {"accept", "counter", "decline", "question", "unclear", "auto_reply"}


def test_rule_interpreter_accuracy_meets_pass_marks():
    rows, misses = [], []
    for c in CASES:
        got = run_case(c)
        e = c["expect"]
        ok_intent = got.intent == e["intent"]
        ok_fee = ("fee" not in e) or got.asked_fee_inr == e["fee"]
        ok_opt = got.opt_out == e.get("opt_out", False)
        ok_ob = sorted(o.type for o in got.off_brief_requests) == sorted(e.get("off_brief", []))
        rows.append((c, ok_intent and ok_fee))
        if not (ok_intent and ok_fee and ok_opt and ok_ob):
            misses.append(f"{c['text'][:60]!r}: got {got.intent}/{got.asked_fee_inr}/opt={got.opt_out}/"
                          f"{[o.type for o in got.off_brief_requests]} want {e}")
    opt_cases = [c for c in CASES if c["expect"].get("opt_out")]
    ob_cases = [c for c in CASES if c["expect"].get("off_brief")]
    opt_recall = sum(run_case(c).opt_out for c in opt_cases) / len(opt_cases)
    ob_recall = sum(bool(run_case(c).off_brief_requests) for c in ob_cases) / len(ob_cases)
    acc = score(rows)
    print(f"\nintent+fee accuracy {acc:.1%} on {len(CASES)}; opt-out recall {opt_recall:.0%}; off-brief recall {ob_recall:.0%}")
    for m in misses:
        print("  MISS", m)
    assert acc >= 0.95, misses
    assert opt_recall == 1.0
    assert ob_recall == 1.0
    # no false opt-outs (a false opt-out silently loses a creator forever)
    assert not [c for c in CASES if not c["expect"].get("opt_out") and run_case(c).opt_out]


def test_hallucinated_quotes_are_dropped():
    i = Interpretation(intent="accept", accepts_current_offer=True, accept_quote="yes I accept 14000",
                       asked_fee_inr=14000, fee_quote="14000", confidence="medium")
    v = verify_quotes(i, "sounds interesting, tell me more")
    assert v.intent == "unclear" and v.asked_fee_inr is None and not v.accepts_current_offer


def test_unverified_high_confidence_opt_out_or_off_brief_is_flagged_not_dropped():
    i = Interpretation(intent="accept", opt_out=True, opt_out_quote="never contact me", confidence="high")
    assert verify_quotes(i, "yes happy to").verification_problem == "unverified opt-out"
    j = Interpretation(intent="accept", off_brief_requests=[OffBriefItem(type="exclusivity", quote="only you")],
                       confidence="high")
    assert "unverified off-brief" in verify_quotes(j, "yes happy to").verification_problem


def test_low_confidence_becomes_unclear():
    i = Interpretation(intent="accept", accepts_current_offer=True, accept_quote="yes", confidence="low")
    assert verify_quotes(i, "yes").intent == "unclear"


def test_prompt_never_contains_max_fee_or_contact_details():
    c = ctx()
    reply = "Yes! call me on +91 98765 43210 or riya.k@gmail.com, see https://insta.com/riya"
    msg = build_user_message(reply, c)
    assert "14000" not in msg and "14,000" not in msg      # max_fee is not even an input
    assert "98765" not in msg and "gmail.com" not in msg and "insta.com" not in msg
    assert "<creator_reply>" in msg and "INV-001" in msg and "1 Reel and 2 Stories" in msg
    import inspect
    from app.interpreter import InterpretContext as IC
    assert "max_fee" not in inspect.signature(IC).parameters
