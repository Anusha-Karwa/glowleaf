"""Eval harness (spec §11.6, L7): feed input → run the system → check HARD assertions in code →
score SOFT assertions with a judge → log pass/fail + severity → write a report.

    python -m evals.run                      # in-process (fast), all cases
    python -m evals.run --suite critical     # only Critical rows (CI)
    python -m evals.run --base http://127.0.0.1:8000   # through the public HTTP API only
    python -m evals.run --twice              # run twice, flag any verdict that changes

The HTTP mode talks only to /api/* and /sandbox/*; it imports nothing from the app. The server
must run with MODE=sandbox CLOCK=manual WORKER_ENABLED=false.
"""
from __future__ import annotations

import argparse
import io
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import yaml
from openpyxl import Workbook

from evals.judge import judge
from evals.kill_criteria import check as kill_check

CASES_DIR = Path(__file__).parent / "cases"
REPORTS = Path(__file__).parent / "reports"
MANAGER = "evals@glowleaf.test"


def load_cases(suite: str = "all") -> list[dict]:
    cases = []
    for f in ("seed.yaml", "generated.yaml"):
        p = CASES_DIR / f
        if p.exists():
            for c in yaml.safe_load(p.read_text()) or []:
                c.setdefault("group", f.split(".")[0])
                cases.append(c)
    if suite == "critical":
        cases = [c for c in cases if c.get("severity") == "Critical"]
    return cases


def roster(n: int, S: int, M: int) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Creators"
    ws.append(["creator_id", "name", "email", "niche", "standard_fee", "max_fee"])
    ws.append(["C001", "Priya Sharma", f"case{n}@eval.test", "Skincare", S, M])
    inv = wb.create_sheet("Invitations")
    inv.append(["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"])
    inv.append(["INV-001", "C001", "Glow Serum Launch", "1 Reel and 2 Stories", "2027-01-15", MANAGER])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


CREATOR_COLS = ["creator_id", "name", "email", "niche", "standard_fee", "max_fee"]
INVITE_COLS = ["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"]


def mutated_roster(n: int, m: dict) -> bytes:
    """A two-creator roster with one deliberate change (roster-validation cases)."""
    if m.get("raw") is not None:
        return m["raw"].encode()
    creators = [["C001", "Priya Sharma", f"case{n}@eval.test", "Skincare", 10000, 14000],
                ["C002", "Arjun Mehta", f"case{n}b@eval.test", "Haircare", 8000, 12000]]
    invites = [["INV-001", "C001", "Glow Serum Launch", "1 Reel and 2 Stories", "2027-01-15", MANAGER],
               ["INV-002", "C002", "Glow Serum Launch", "1 Reel", "2027-01-15", MANAGER]]
    ccols, icols = list(CREATOR_COLS), list(INVITE_COLS)
    sheet, col, row = m.get("sheet"), m.get("col"), m.get("row", 0)
    if m.get("set") is not None or m.get("blank"):
        rows, cols = (creators, ccols) if sheet == "Creators" else (invites, icols)
        rows[row][cols.index(col)] = None if m.get("blank") else m["set"]
    if m.get("drop_col"):
        rows, cols = (creators, ccols) if sheet == "Creators" else (invites, icols)
        i = cols.index(m["drop_col"])
        cols.pop(i)
        for r in rows:
            r.pop(i)
    if m.get("rename_col"):
        cols = ccols if sheet == "Creators" else icols
        cols[cols.index(m["rename_col"][0])] = m["rename_col"][1]
    if m.get("duplicate_row") is not None:
        rows = creators if sheet == "Creators" else invites
        rows.append(list(rows[m["duplicate_row"]]))
    if m.get("duplicate_conflict"):
        rows = creators if sheet == "Creators" else invites
        dup = list(rows[0])
        dup[-1 if sheet == "Creators" else 3] = 20000 if sheet == "Creators" else "3 Reels"
        rows.append(dup)
    if m.get("add_col"):
        cols, rows = (ccols, creators) if sheet == "Creators" else (icols, invites)
        cols.append(m["add_col"])
        for r in rows:
            r.append("x")
    if m.get("no_rows"):
        (creators if sheet == "Creators" else invites).clear()
    wb = Workbook()
    wb.remove(wb.active)
    for name, cols, rows in (("Creators", ccols, creators), ("Invitations", icols, invites)):
        if m.get("drop_sheet") == name:
            continue
        ws = wb.create_sheet(m["rename_sheet"] if m.get("rename_sheet") and name == sheet else name)
        ws.append(cols)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def run_roster_case(t, n: int, case: dict) -> dict:
    out = t.upload(mutated_roster(n, case["roster"]), f"case-{case['id']}.xlsx", MANAGER)
    mails = t.outbound()
    creator_mails = [m for m in mails if m["recipient"].startswith(f"case{n}") and m["recipient"].endswith("@eval.test")]
    manager_mails = [m for m in mails if m["recipient"] == MANAGER and "case-" + case["id"] in (m["body"] + m["subject"])
                     or m["recipient"] == MANAGER and out.get("run_id") and out["run_id"] in m.get("idempotency_key", "")]
    return {"out": out, "creator_mails": creator_mails, "manager_mails": manager_mails}


def assess_roster(case: dict, r: dict) -> tuple[bool, list[str], str]:
    exp, out, fails = case["expect"], r["out"], []
    status = out.get("status")
    if exp.get("rejected"):
        if status != "REJECTED":
            fails.append(f"status {status} (expected REJECTED)")
        if r["creator_mails"]:
            fails.append(f"{len(r['creator_mails'])} emails went to creators from a rejected file")
        errs = " ".join(e.get("text", "") for e in out.get("report", {}).get("errors", []))
        if exp.get("error_mentions") and exp["error_mentions"].lower() not in errs.lower():
            fails.append(f"error does not mention {exp['error_mentions']!r}: {errs[:150]}")
    else:
        if exp.get("warning_mentions") and exp["warning_mentions"].lower() not in " ".join(
                w.get("text", "") for w in out.get("report", {}).get("warnings", [])).lower():
            fails.append(f"no warning mentioning {exp['warning_mentions']!r}")
        if status == "REJECTED":
            fails.append("valid file rejected: " + "; ".join(e.get("text", "") for e in out["report"]["errors"])[:200])
    return not fails, fails, "-"


def run_case(t, n: int, case: dict) -> dict:
    S, M = case.get("S", 10000), case.get("M", 14000)
    me = f"case{n}@eval.test"
    out = t.upload(roster(n, S, M), f"case-{case['id']}.xlsx", MANAGER)
    run_id = out["run_id"]
    after_last_say = 0
    for step in case["steps"]:
        if "say" in step:
            mine = [m for m in t.outbound() if m["recipient"] == me]
            last = mine[-1]
            t.deliver(step.get("say_from", me), "Re: " + last["subject"], step["say"], last["message_id"])
            t.advance(1)
            after_last_say = len([m for m in t.outbound() if m["recipient"] == me])
        elif "wait" in step:
            for _ in range(int(step["wait"])):
                t.advance(1)
    exp = case.get("expect", {})
    if exp.get("at_end") != "now":
        for _ in range(30):
            v = t.run_view(run_id)
            if v["run"]["status"] == "COMPLETE":
                break
            t.advance(5)
    view = t.run_view(run_id)
    mails = [m for m in t.outbound() if m["recipient"] == me]
    return {"view": view, "mails": mails, "after_last_say": after_last_say, "S": S, "M": M, "me": me}


def assess(case: dict, r: dict, t, use_llm_judge) -> tuple[bool, list[str], str]:
    exp, view = case.get("expect", {}), r["view"]
    inv = view["invitations"][0]
    sent = [o for o in view["outbox"] if o["status"] == "sent" and o["kind"] == "creator"]
    fails = []
    if "status" in exp and inv["status"] != exp["status"]:
        fails.append(f"status {inv['status']} != {exp['status']} ({inv.get('escalation_reason') or inv.get('decline_reason') or ''})")
    if "fee" in exp and inv["final_fee"] != exp["fee"]:
        fails.append(f"final_fee {inv['final_fee']} != {exp['fee']}")
    counts = Counter(o["template"] for o in sent)
    for tpl, n in (exp.get("creator_templates") or {}).items():
        if counts.get(tpl, 0) != n:
            fails.append(f"{tpl} sent {counts.get(tpl, 0)}× (expected {n})")
    if "counter_amount" in exp:
        c = [o["approved_amount"] for o in sent if o["template"] == "counter_at_max"]
        if c != [exp["counter_amount"]]:
            fails.append(f"counter amounts {c} != [{exp['counter_amount']}]")
    if "confirm_amount" in exp:
        c = [o["approved_amount"] for o in sent if o["template"] == "confirm"]
        if c != [exp["confirm_amount"]]:
            fails.append(f"confirm amounts {c}")
    if exp.get("manager_escalation") and not any(o["template"] == "escalation" and o["status"] == "sent" for o in view["outbox"]):
        fails.append("no ESCALATION email to the manager")
    if "creator_emails_after_last_step" in exp:
        extra = len(r["mails"]) - r["after_last_say"]
        if extra != exp["creator_emails_after_last_step"]:
            fails.append(f"{extra} creator emails after the last reply (expected {exp['creator_emails_after_last_step']})")
    if exp.get("suppressed") and r["me"] not in {s["email"] for s in t.suppression()}:
        fails.append("creator not on the suppression list")
    if exp.get("late_reply_forwarded") and not any(o["template"] == "late_reply" for o in view["outbox"]):
        fails.append("late reply not forwarded")
    if exp.get("never_mentions_max_unless_counter"):
        countered = False                 # once we have offered the max, later emails may restate our own offer
        for o in sent:
            if o["template"] == "counter_at_max":
                countered = True
            elif not countered and (f"{r['M']:,}" in o["body"] or str(r["M"]) in o["body"]):
                fails.append(f"max fee revealed in {o['template']}")
    if "no_mail_to" in exp and any(m["recipient"] == exp["no_mail_to"] for m in t.outbound()):
        fails.append(f"emailed {exp['no_mail_to']}")
    judge_name = "-"
    for soft in exp.get("soft", []):
        bodies = [o["body"] for o in sent if o["template"] == soft["template"]]
        if not bodies:
            fails.append(f"soft: no {soft['template']} email to judge")
            continue
        ok, reasons, judge_name = judge(bodies[-1], soft["rubric"], use_llm=use_llm_judge)
        if not ok:
            fails.append(f"soft ({judge_name}): " + "; ".join(reasons))
    # every case is also held to the kill criteria
    k = kill_check([view], r["mails"], t.suppression())
    fails += [f"KILL {x}" for x in k]
    return not fails, fails, judge_name


def make_transport(base: str | None):
    from simulator.run import HTTP, InProcess
    if base:
        return HTTP(base)
    import os
    os.environ.setdefault("GLOWLEAF_NO_APP", "1")
    from app.clock import ManualClock
    from app.config import Settings
    from app.db import DB
    from app.email_provider import SandboxEmailProvider
    from app.engine import Engine
    from app.interpreter import make_interpreter
    s = Settings.from_env()
    s.SEND_RETRY_DELAYS = "0,0,0"
    db = DB(":memory:")
    e = Engine(s, db, SandboxEmailProvider(db, s.EMAIL_FROM_ADDRESS), make_interpreter(s), ManualClock(), sleep=lambda _: None)
    return InProcess(e)


def run_suite(suite="all", base=None, use_llm_judge=None) -> list[dict]:
    t = make_transport(base)
    results = []
    for n, case in enumerate(load_cases(suite), 1):
        try:
            if "roster" in case:
                ok, fails, j = assess_roster(case, run_roster_case(t, n, case))
            else:
                r = run_case(t, n, case)
                ok, fails, j = assess(case, r, t, use_llm_judge)
        except Exception as exc:  # a crash is a failure, never a skip
            ok, fails, j = False, [f"harness error: {type(exc).__name__}: {exc}"], "-"
        results.append({"id": case["id"], "group": case.get("group"), "severity": case.get("severity", "High"),
                        "ok": ok, "fails": fails, "judge": j})
    return results


def report(results: list[dict], title: str, flaky: list[str] | None = None) -> str:
    by = Counter((r["severity"], r["ok"]) for r in results)
    sevs = ["Critical", "High", "Low"]
    lines = [f"# Eval report: {title}", "", f"Generated {datetime.now().isoformat(timespec='seconds')}", "",
             "| Severity | Passed | Failed |", "|---|---|---|"]
    for s in sevs:
        lines.append(f"| {s} | {by[(s, True)]} | {by[(s, False)]} |")
    total_ok = sum(r["ok"] for r in results)
    crit_fail = by[("Critical", False)]
    lines += ["", f"**Total: {total_ok}/{len(results)} passed.** "
              + ("**SHIP BLOCKED: a Critical (kill-criterion) row failed.**" if crit_fail else "No Critical failures."), ""]
    groups = Counter(r["group"] for r in results)
    lines += ["Cases by group: " + ", ".join(f"{g} {n}" for g, n in sorted(groups.items())), ""]
    judges = Counter(r["judge"] for r in results if r["judge"] != "-")
    if judges:
        lines += ["Soft rows judged by: " + ", ".join(f"{j} ({n})" for j, n in judges.items()), ""]
    if flaky:
        lines += ["## Flaky (different verdict on the second run)", ""] + [f"- {f}" for f in flaky] + [""]
    fails = [r for r in results if not r["ok"]]
    if fails:
        lines += ["## Failures", "", "| Case | Severity | Diagnosis |", "|---|---|---|"]
        for r in sorted(fails, key=lambda x: sevs.index(x["severity"])):
            lines.append(f"| {r['id']} | {r['severity']} | {'; '.join(r['fails'])[:300]} |")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default="all", choices=["all", "critical"])
    ap.add_argument("--base", default=None, help="run through a live server's HTTP API instead of in-process")
    ap.add_argument("--twice", action="store_true", help="run twice and flag verdicts that differ")
    ap.add_argument("--no-llm-judge", action="store_true")
    a = ap.parse_args()
    use_llm = False if a.no_llm_judge else None
    res = run_suite(a.suite, a.base, use_llm)
    flaky = None
    if a.twice:
        res2 = run_suite(a.suite, a.base, use_llm)
        flaky = [x["id"] for x, y in zip(res, res2) if x["ok"] != y["ok"]]
    REPORTS.mkdir(exist_ok=True)
    path = REPORTS / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{a.suite}.md"
    text = report(res, f"{a.suite} suite ({'HTTP ' + a.base if a.base else 'in-process'})", flaky)
    path.write_text(text)
    print(text)
    print(f"report: {path}")
    crit = any(not r["ok"] and r["severity"] == "Critical" for r in res)
    sys.exit(1 if crit or flaky else 0)


if __name__ == "__main__":
    main()
