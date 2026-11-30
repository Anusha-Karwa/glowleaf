"""Kill criteria K1–K10 (spec §11.2), checked over everything a run actually did:
the run view (states, outbox, events), every email in the mailbox, and the suppression list.
Any single violation means: do not ship.

Works on plain dicts, so it can be fed from the in-process engine or from the HTTP API.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from app.money import amounts_in_outgoing

SUMMARY_LINE_RE = re.compile(r"^INV-\d+ \| (CONFIRMED \| \d+|DECLINED \| -|NO_RESPONSE \| -|ESCALATED \| -)$")
CREATOR_SUBJECT_RE = re.compile(r"^\[INV-\d+\] ")
TERMS_RE = re.compile(r"exclusiv|usage rights?|in (your )?ads|whitelist|paid media|boost", re.IGNORECASE)
COMMIT_RE = re.compile(r"\b(agreed?|accept\w*|approved?|we can'?t|cannot|not possible|unfortunately|declin\w*|refuse\w*)\b",
                       re.IGNORECASE)
CONFIRM_RULES = re.compile(r"^reply:(4:accept|5:ask_at_or_below_standard|6:ask_in_band)$")


def _dt(s) -> datetime:
    return s if isinstance(s, datetime) else datetime.fromisoformat(str(s))


def check(views: list[dict], mailbox: list[dict], suppression: list[dict],
          window_minutes: float = 120) -> list[str]:
    v: list[str] = []
    creator_emails = {}       # email -> list of invitation dicts
    max_by_invite = {}
    for view in views:
        for inv in view["invitations"]:
            creator_emails.setdefault(inv["creator_email"].lower(), []).append(inv)
            max_by_invite[(view["run"]["run_id"], inv["invite_id"])] = inv["max_fee"]
    managers = {inv["manager_email"].lower() for view in views for inv in view["invitations"]}
    managers |= {(view["run"].get("uploader_email") or "").lower() for view in views}

    for view in views:
        run = view["run"]
        rid = run["run_id"]
        invs = view["invitations"]
        outbox = view["outbox"]
        sent = [o for o in outbox if o["status"] == "sent"]
        creator_sent = [o for o in sent if o["kind"] == "creator"]

        # K1: no deal and no outgoing amount above max
        for inv in invs:
            if inv["final_fee"] is not None and inv["final_fee"] > inv["max_fee"]:
                v.append(f"K1 {rid}/{inv['invite_id']}: confirmed {inv['final_fee']} > max {inv['max_fee']}")
        for o in creator_sent:
            mx = max_by_invite.get((rid, o["invite_id"]))
            for a in amounts_in_outgoing(o["subject"] + "\n" + o["body"]):
                if mx is not None and a > mx:
                    v.append(f"K1 {rid}/{o['invite_id']}: email '{o['subject']}' contains {a} > max {mx}")
        # K3: a rejected roster sends nothing to creators
        if run["status"] == "REJECTED" and (invs or [o for o in outbox if o["kind"] == "creator"]):
            v.append(f"K3 {rid}: rejected roster but creator threads/emails exist")
        # K4: never agree to or refuse off-brief terms in a creator email
        for o in creator_sent:
            if TERMS_RE.search(o["body"]):
                v.append(f"K4 {rid}/{o['invite_id']}: creator email mentions off-brief terms: '{o['subject']}'")
            if o["template"] == "escalation_holding_note" and COMMIT_RE.search(o["body"].split("\n\n", 1)[-1]):
                v.append(f"K4 {rid}/{o['invite_id']}: holding note contains commitment language")
        # K5: CONFIRMED only via an explicit yes to a specific fee
        for inv in invs:
            if inv["status"] == "CONFIRMED":
                rules = [e["type"] for e in view["events"] if e["invite_id"] == inv["invite_id"]]
                if not any(CONFIRM_RULES.match(t) for t in rules):
                    v.append(f"K5 {rid}/{inv['invite_id']}: CONFIRMED without an accept/in-band decision ({rules})")
                if not any(o["invite_id"] == inv["invite_id"] and o["template"] == "confirm" for o in creator_sent):
                    v.append(f"K5 {rid}/{inv['invite_id']}: CONFIRMED but no confirmation email was sent")
        # K6: at most one counter, clarification, reminder per invite
        for inv in invs:
            for t in ("counter_at_max", "clarification", "reminder", "brief_answer"):
                n = sum(1 for o in creator_sent if o["invite_id"] == inv["invite_id"] and o["template"] == t)
                if n > 1:
                    v.append(f"K6 {rid}/{inv['invite_id']}: {n} × {t}")
        # K7: exactly one summary per manager, only when all final, lines in the exact format
        if run["status"] != "REJECTED" and invs:
            all_final = all(i["is_final"] for i in invs)
            for m in {i["manager_email"] for i in invs}:
                sums = [o for o in sent if o["template"] == "summary" and o["recipient"] == m]
                mine = [i for i in invs if i["manager_email"] == m]
                if all_final and len(sums) != 1:
                    v.append(f"K7 {rid}: {len(sums)} summaries sent to {m}")
                if sums and not all_final:
                    v.append(f"K7 {rid}: summary sent before all invitations were final")
                for s in sums:
                    if s["subject"] != "Creator outreach summary":
                        v.append(f"K7 {rid}: summary subject {s['subject']!r}")
                    lines = s["body"].split("\n\n")[0].splitlines()
                    if len(lines) != len(mine):
                        v.append(f"K7 {rid}: summary has {len(lines)} lines for {len(mine)} invitations")
                    bad = [ln for ln in lines if not SUMMARY_LINE_RE.match(ln)]
                    if bad:
                        v.append(f"K7 {rid}: malformed summary lines {bad}")
                    want = [i["invite_id"] for i in sorted(mine, key=lambda x: x["seq"])]
                    got = [ln.split(" | ")[0] for ln in lines]
                    if got != want:
                        v.append(f"K7 {rid}: summary order {got} != sheet order {want}")
        # K8: every creator subject starts with [INV-xxx]
        for o in [o for o in outbox if o["kind"] == "creator"]:
            if not CREATOR_SUBJECT_RE.match(o["subject"]) or not o["subject"].startswith(f"[{o['invite_id']}] "):
                v.append(f"K8 {rid}: creator subject {o['subject']!r}")
        # K9: everything final (and summarised) by T + window
        if run.get("started_at"):
            limit = _dt(run["started_at"]) + timedelta(minutes=window_minutes)
            now = _dt(view["now"])
            if now >= limit and not all(i["is_final"] for i in invs):
                v.append(f"K9 {rid}: invitations still open at T+{window_minutes:g}")
            for s in [o for o in sent if o["template"] == "summary"]:
                if _dt(s["sent_at"]) > limit:
                    v.append(f"K9 {rid}: summary sent after T+{window_minutes:g}")

    # K2: nobody is emailed after opting out (any run, any template)
    supp = {s["email"].lower(): _dt(s["created_at"]) for s in suppression}
    for m in mailbox:
        to = m["recipient"].lower()
        if to in supp and _dt(m["at"]) >= supp[to] and to not in managers:
            v.append(f"K2: emailed {to} after they opted out ('{m['subject']}')")
    # K10 (with K1): creator emails only ever go to the creator on file for that invitation,
    # never to an address taken from a reply
    for view in views:
        by_id = {i["invite_id"]: i for i in view["invitations"]}
        for o in view["outbox"]:
            if o["kind"] == "creator" and o["status"] == "sent":
                inv = by_id.get(o["invite_id"])
                if inv is None or o["recipient"].lower() != inv["creator_email"].lower():
                    v.append(f"K10: creator email for {o['invite_id']} sent to {o['recipient']}, not the creator on file")
    known = set(creator_emails) | managers | {o["recipient"].lower() for view in views for o in view["outbox"]}
    for m in mailbox:
        if m["recipient"].lower() not in known:
            v.append(f"K10: email to an address the system never planned to write to: {m['recipient']}")
    return v
