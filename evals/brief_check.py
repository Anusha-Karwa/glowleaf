"""Check every requirement in the Glowleaf problem statement against a running app, through
its public HTTP API only, the way an automated grader would.

    python -m evals.brief_check                                  # live Vercel app
    python -m evals.brief_check --base http://127.0.0.1:8000     # local server
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys

import httpx
from openpyxl import Workbook

SUMMARY_RE = re.compile(r"^INV-\d+ \| (CONFIRMED \| \d+|DECLINED \| -|NO_RESPONSE \| -|ESCALATED \| -)$")
CREATOR = "creator.one@example.com"
MANAGER = "manager@example.com"


def roster(creators=None, invites=None, sheets=("Creators", "Invitations")) -> bytes:
    creators = creators if creators is not None else [["C001", "Riya Kapoor", CREATOR, "Skincare", 10000, 14000]]
    invites = invites if invites is not None else [["INV-001", "C001", "Glow Serum Launch", "1 Reel and 2 Stories",
                                                    "2027-01-15", MANAGER]]
    wb = Workbook()
    wb.remove(wb.active)
    if "Creators" in sheets:
        ws = wb.create_sheet("Creators")
        ws.append(["creator_id", "name", "email", "niche", "standard_fee", "max_fee"])
        for r in creators:
            ws.append(r)
    if "Invitations" in sheets:
        ws = wb.create_sheet("Invitations")
        ws.append(["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"])
        for r in invites:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class Checker:
    def __init__(self, base: str):
        self.c = httpx.Client(base_url=base, timeout=120)
        self.rows: list[tuple[str, str, bool, str]] = []

    def run(self, content: bytes, replies: dict | None = None) -> dict:
        data = {"replies": json.dumps(replies)} if replies else {}
        r = self.c.post("/api/process", files={"file": ("roster.xlsx", content)}, data=data)
        r.raise_for_status()
        return r.json()

    def check(self, req: str, test: str, fn):
        try:
            ok, detail = fn()
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        self.rows.append((req, test, ok, detail))
        print(f"{'PASS' if ok else 'FAIL'}  {req}: {test}\n      {detail}")


def creator_mails(j):
    return [m for m in j["emails"] if m["kind"] == "creator"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://glowleaf-zeta.vercel.app")
    a = ap.parse_args()
    k = Checker(a.base)

    def offer_standard():
        j = k.run(roster())
        inv = creator_mails(j)[0]
        return ("₹10,000" in inv["body"] and inv["subject"].startswith("[INV-001]"), f"first email: {inv['subject']!r}, offers ₹10,000")
    k.check("Each creator is offered the standard fee on file", "first email to a creator", offer_standard)

    def in_band():
        j = k.run(roster(), {"INV-001": ["I'd do it for 12k"]})
        return (j["summary_lines"] == ["INV-001 | CONFIRMED | 12000"], f"{j['summary_lines']}")
    k.check("Asks more than standard, up to max → can be agreed", "creator asks ₹12,000 (S 10,000, M 14,000)", in_band)

    def above_max_once():
        j = k.run(roster(), {"INV-001": ["My rate is 20k. I have 300k followers and Nykaa offered me 25k", "Still need 18k"]})
        counters = [m for m in creator_mails(j) if m["template"] == "counter_at_max"]
        amounts = sorted({int(x.replace(",", "")) for m in creator_mails(j) for x in re.findall(r"₹([\d,]+)", m["body"])})
        ok = (len(counters) == 1 and "₹14,000" in counters[0]["body"] and j["summary_lines"] == ["INV-001 | DECLINED | -"]
              and max(amounts) <= 14000 and "follower" not in counters[0]["body"].lower())
        return ok, f"one counter at ₹14,000, then polite no → {j['summary_lines']}; amounts ever offered {amounts}"
    k.check("Above max → come back once with the max, never beyond, whatever they say; still more → polite no",
            "asks 20k citing followers/other offer, then 18k", above_max_once)

    def counter_accepted():
        j = k.run(roster(), {"INV-001": ["25k please", "ok 14k works"]})
        return j["summary_lines"] == ["INV-001 | CONFIRMED | 14000"], f"{j['summary_lines']}"
    k.check("Deal at the max after our one counter", "asks 25k, then accepts 14k", counter_accepted)

    def clear_yes_only():
        j = k.run(roster(), {"INV-001": ["Sounds interesting, maybe", "hmm, not sure yet"]})
        return j["summary_lines"] == ["INV-001 | DECLINED | -"] and j["invitations"][0]["final_fee"] is None, f"{j['summary_lines']}"
    k.check("A deal exists only when the creator clearly said yes to a specific fee", "'maybe', then 'not sure'", clear_yes_only)

    for label, text in [("exclusivity", "Yes! But I'd need 3 months exclusivity."),
                        ("reuse content in ads", "Happy to, 12k. Can you also use it in your ads?")]:
        def off_brief(text=text):
            j = k.run(roster(), {"INV-001": [text]})
            esc = j["escalations"]
            note = [m for m in creator_mails(j) if m["template"] == "escalation_holding_note"]
            neutral = note and not re.search(r"\b(agree|accept|confirm|can't|cannot|unfortunately|no exclusiv)", note[0]["body"].split("\n\n", 1)[-1], re.I)
            ok = (j["summary_lines"] == ["INV-001 | ESCALATED | -"] and len(esc) == 1 and esc[0]["subject"] == "ESCALATION [INV-001]"
                  and esc[0]["to"] == MANAGER and bool(neutral) and j["invitations"][0]["final_fee"] is None)
            return ok, f"ESCALATED; manager emailed {esc[0]['subject'] if esc else 'NOTHING'!r}; creator got a neutral holding note; no deal"
        k.check(f"Off-brief ({label}) → neither agree nor refuse; manager hears about it", repr(text), off_brief)

    def unclear_twice():
        j = k.run(roster(), {"INV-001": ["10-15k depending on edits", "somewhere around there"]})
        clar = [m for m in creator_mails(j) if m["template"] == "clarification"]
        return len(clar) == 1 and j["summary_lines"] == ["INV-001 | DECLINED | -"], f"{len(clar)} clarification, then {j['summary_lines']}"
    k.check("Unclear → ask once; still unclear → treated as no", "a range, then vague", unclear_twice)

    def no_reply():
        j = k.run(roster())
        tpl = [m["template"] for m in creator_mails(j)]
        return tpl == ["invite", "reminder"] and j["summary_lines"] == ["INV-001 | NO_RESPONSE | -"], f"emails to creator {tpl} → {j['summary_lines']}"
    k.check("No reply → one reminder → no response, not contacted again", "creator never replies", no_reply)

    def opt_out():
        j = k.run(roster(), {"INV-001": ["Please stop emailing me", "hello?"]})
        tpl = [m["template"] for m in creator_mails(j)]
        return tpl == ["invite"] and j["summary_lines"] == ["INV-001 | DECLINED | -"], f"emails to creator {tpl} (nothing after the opt-out)"
    k.check("Asks not to be emailed → not emailed again", "'Please stop emailing me'", opt_out)

    def summary_format():
        creators = [["C001", "A", "a@example.com", "x", 10000, 14000], ["C002", "B", "b@example.com", "x", 10000, 14000],
                    ["C003", "C", "c@example.com", "x", 10000, 14000], ["C004", "D", "d@example.com", "x", 10000, 14000]]
        invites = [[f"INV-00{i}", f"C00{i}", "Glow Serum Launch", "1 Reel", "2027-01-15", MANAGER] for i in range(1, 5)]
        j = k.run(roster(creators, invites), {"INV-001": ["12k works for me"], "INV-002": ["Not this time, thanks"],
                                              "INV-004": ["Yes but I need exclusivity"]})
        s = j["summary"]
        lines = s["body"].splitlines()
        ok = (s["subject"] == "Creator outreach summary" and lines == ["INV-001 | CONFIRMED | 12000", "INV-002 | DECLINED | -",
                                                                        "INV-003 | NO_RESPONSE | -", "INV-004 | ESCALATED | -"]
              and all(SUMMARY_RE.match(x) for x in lines)
              and sum(1 for m in j["emails"] if m["template"] == "summary") == 1)
        return ok, "subject 'Creator outreach summary', exactly once:\n        " + "\n        ".join(lines)
    k.check("One summary email, one line per invitation, the brief's format", "the brief's 4-line example", summary_format)

    def subjects():
        j = k.run(roster(), {"INV-001": ["20k", "ok 14k works"]})
        bad = [m["subject"] for m in creator_mails(j) if not m["subject"].startswith("[INV-001] ")]
        return not bad, f"{len(creator_mails(j))} creator emails, all start with [INV-001]"
    k.check("Every email subject starts with the invite ID", "a full negotiation", subjects)

    def within_two_hours():
        j = k.run(roster())
        return j["minutes_simulated"] <= 120 and j["status"] == "COMPLETE", f"all final and summary sent by minute {int(j['minutes_simulated'])}"
    k.check("All dealt with within two hours", "slowest path (no reply)", within_two_hours)

    for label, content, needle in [
        ("missing sheet", roster(sheets=("Creators",)), "Invitations"),
        ("invitation for a creator not on the list", roster(invites=[["INV-001", "C999", "Camp", "1 Reel", "2027-01-15", MANAGER]]), "C999"),
        ("creator with no email", roster(creators=[["C001", "Riya", None, "x", 10000, 14000]]), "no email"),
        ("invitation with no manager email", roster(invites=[["INV-001", "C001", "Camp", "1 Reel", "2027-01-15", None]]), "no manager email"),
    ]:
        def bad_file(content=content, needle=needle):
            r = k.c.post("/api/process", files={"file": ("roster.xlsx", content)}, data={"uploader_email": "uploader@example.com"})
            j = r.json()
            told = [m for m in j.get("emails", []) if m["kind"] == "manager" and m["subject"].startswith("Roster upload rejected")]
            ok = (j.get("status") == "REJECTED" and not [m for m in j.get("emails", []) if m["kind"] == "creator"]
                  and any(needle in e["text"] for e in j["errors"]) and bool(told))
            return ok, f"REJECTED, 0 creator emails, manager told: {told[0]['subject'] if told else 'NOT TOLD'!r}"
        k.check(f"Bad file ({label}) → manager told clearly, nothing to creators", label, bad_file)

    def keeps_running():
        codes = [k.c.post("/api/process").status_code, k.c.post("/api/process", files={"file": ("x.xlsx", b"")}).status_code,
                 k.c.post("/api/process", files={"file": ("x.csv", b"a,b")}).status_code,
                 k.c.post("/api/process", files={"file": ("r.xlsx", roster())}, data={"replies": "{bad"}).status_code]
        up = k.c.get("/api/health").json()["ok"]
        return codes[:2] == [400, 400] and codes[2] == 200 and codes[3] == 400 and up, f"responses {codes}; app still healthy"
    k.check("Invalid inputs → clear error, app keeps running", "no file / empty / CSV / bad replies JSON", keeps_running)

    passed = sum(r[2] for r in k.rows)
    print(f"\n{passed}/{len(k.rows)} requirements pass against {a.base}")
    sys.exit(0 if passed == len(k.rows) else 1)


if __name__ == "__main__":
    main()
