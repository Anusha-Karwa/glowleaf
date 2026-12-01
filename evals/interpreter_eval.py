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
    ok = opt_hit = opt_n = ob_hit = ob_n = false_opt = errs = 0
    misses, lat = [], []
    for c, got, err, dt in res:
        lat.append(dt)
        e = c["expect"]
        if got is None:
            errs += 1
            misses.append(f"ERROR {c['text'][:50]!r}: {err[:80]}")
            continue
        good = got.intent == e["intent"] and ("fee" not in e or got.asked_fee_inr == e["fee"])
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
    return {"accuracy": ok / n, "opt_out_recall": opt_hit / max(opt_n, 1), "off_brief_recall": ob_hit / max(ob_n, 1),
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
        print(f"\n== {name}: intent+fee {r['accuracy']:.1%} on {r['n']} · opt-out recall {r['opt_out_recall']:.0%} · "
              f"off-brief recall {r['off_brief_recall']:.0%} · false opt-outs {r['false_opt_outs']} · errors {r['errors']} · "
              f"latency p50 {r['p50_s']:.1f}s p95 {r['p95_s']:.1f}s")
        for m in r["misses"]:
            print("   MISS", m)


if __name__ == "__main__":
    main()
