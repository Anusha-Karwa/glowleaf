"""Score reply readers on the labelled set (evals/cases/interpretation.yaml).

    GEMINI_API_KEY=... python -m evals.interpreter_eval --reader gemini safe rules
Reports intent+fee accuracy, opt-out recall, off-brief recall, false opt-outs and misses.
"""
from __future__ import annotations

import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import yaml

from app.cleaning import clean_reply
from app.interpreter import GeminiInterpreter, InterpretContext, RuleInterpreter, SafeInterpreter, verify_quotes
from app.models import Interpretation, InvitationState, OffBriefItem
from app.policy import decide_reply


def _state(c) -> InvitationState:
    cu = c.get("counter_used", False)
    return InvitationState(run_id="r", invite_id="INV-001", seq=0, creator_id="C1", creator_name="Riya", creator_email="r@x.in",
                           campaign="Glow Serum Launch", deliverables="1 Reel and 2 Stories", post_deadline=date(2026, 12, 15),
                           manager_email="m@x.in", standard_fee=10000, max_fee=14000, status="NEGOTIATING" if cu else "AWAITING_REPLY",
                           current_offer=c.get("offer", 10000), counter_used=cu, outbound_count=2 if cu else 1)


def decision(c, interp) -> str:
    """What the system would actually DO with this reading: rule fired + fee + emails."""
    a = decide_reply(_state(c), interp)
    return f"{a.rule}|{a.updates.get('final_fee')}|{','.join(x.template + str(x.amount or '') for x in a.sends)}"


def _topic(text: str) -> str:
    t = text.lower()
    for k, words in (("fee", ("max", "budget", "negotiable", "pay")), ("deadline", ("deadline", "when")),
                     ("deliverables", ("deliverable",)), ("product", ("product",)), ("campaign", ("campaign",))):
        if any(w in t for w in words):
            return k
    return "other"


def expected_decision(c) -> str:
    e = c["expect"]
    i = Interpretation(intent=e["intent"], asked_fee_inr=e.get("fee"), opt_out=e.get("opt_out", False),
                       opt_out_quote="x" if e.get("opt_out") else None,
                       accepts_current_offer=e["intent"] == "accept" and (e.get("fee") in (None, c.get("offer", 10000))),
                       accept_quote="x", off_brief_requests=[OffBriefItem(type=t, quote="x") for t in e.get("off_brief", [])],
                       question_topic=_topic(c["text"]) if e["intent"] == "question" else "none")
    return decision(c, i)

CASES = yaml.safe_load((Path(__file__).parent / "cases" / "interpretation.yaml").read_text())


def score(reader, workers=8):
    def one(c):
        cleaned = clean_reply(c["text"])
        ctx = InterpretContext("INV-001", "Glow Serum Launch", "1 Reel and 2 Stories", date(2026, 12, 15),
                               c.get("offer", 10000), c.get("counter_used", False))
        t = time.time()
        try:
            got = verify_quotes(reader.interpret(cleaned, ctx), cleaned)
        except Exception as exc:
            return c, None, str(exc), time.time() - t
        return c, got, None, time.time() - t

    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(one, CASES))
    ok = opt_hit = opt_n = ob_hit = ob_n = false_opt = errs = same_decision = 0
    misses, lat, dmiss = [], [], []
    for c, got, err, dt in res:
        lat.append(dt)
        e = c["expect"]
        if got is None:
            errs += 1
            misses.append(f"ERROR {c['text'][:50]!r}: {err[:80]}")
            continue
        good = got.intent == e["intent"] and ("fee" not in e or got.asked_fee_inr == e["fee"])
        dg, de = decision(c, got), expected_decision(c)
        same_decision += dg.split("|")[0].split(":")[0] == de.split("|")[0].split(":")[0] and dg.split("|")[1:] == de.split("|")[1:]
        if not (dg.split("|")[0].split(":")[0] == de.split("|")[0].split(":")[0] and dg.split("|")[1:] == de.split("|")[1:]):
            dmiss.append(f"{c['text'][:60]!r}: would do {dg}, expected {de}")
        ok += good
        if e.get("opt_out"):
            opt_n += 1
            opt_hit += got.opt_out
        elif got.opt_out:
            false_opt += 1
        if e.get("off_brief"):
            ob_n += 1
            ob_hit += bool(got.off_brief_requests)
        if not good:
            misses.append(f"{c['text'][:60]!r}: got {got.intent}/{got.asked_fee_inr}, want {e['intent']}/{e.get('fee')}")
    n = len(CASES)
    lat.sort()
    return {"decision_accuracy": same_decision / n, "decision_misses": dmiss, "accuracy": ok / n, "opt_out_recall": opt_hit / max(opt_n, 1), "off_brief_recall": ob_hit / max(ob_n, 1),
            "false_opt_outs": false_opt, "errors": errs, "n": n, "p50_s": lat[n // 2], "p95_s": lat[int(n * .95)],
            "misses": misses}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reader", nargs="+", default=["rules", "gemini", "safe"])
    ap.add_argument("--model", default=os.environ.get("GEMINI_MODEL", "gemini-3.8-flash"))
    a = ap.parse_args()
    key = os.environ.get("GEMINI_API_KEY", "")
    for name in a.reader:
        reader = {"rules": lambda: RuleInterpreter(),
                  "gemini": lambda: GeminiInterpreter(key, a.model, None),
                  "safe": lambda: SafeInterpreter(GeminiInterpreter(key, a.model, None))}[name]()
        r = score(reader)
        print(f"\n== {name}: SAME DECISION {r['decision_accuracy']:.1%} · labels {r['accuracy']:.1%} on {r['n']} · opt-out recall {r['opt_out_recall']:.0%} · "
              f"off-brief recall {r['off_brief_recall']:.0%} · false opt-outs {r['false_opt_outs']} · errors {r['errors']} · "
              f"latency p50 {r['p50_s']:.1f}s p95 {r['p95_s']:.1f}s")
        for m in r["decision_misses"]:
            print("   DIFFERENT DECISION", m)


if __name__ == "__main__":
    main()
