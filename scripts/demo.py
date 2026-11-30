"""One-command demo (spec Phase 9): the provided template plus a 20-creator demo roster,
a compressed 2-hour run with simulated creators, a printed timeline of every email, the
final summary and the escalation emails.

    python -m scripts.demo            # writes demo_output/ and prints the story
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("GLOWLEAF_NO_APP", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.clock import ManualClock  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import DB  # noqa: E402
from app.email_provider import SandboxEmailProvider  # noqa: E402
from app.engine import Engine  # noqa: E402
from app.interpreter import make_interpreter  # noqa: E402
from evals.kill_criteria import check  # noqa: E402
from simulator.personas import PERSONAS  # noqa: E402
from simulator.run import Campaign, InProcess, build_roster, check_expectations  # noqa: E402

OUT = ROOT / "demo_output"


def bar(t):
    print("\n" + "=" * 78 + f"\n{t}\n" + "=" * 78)


def main():
    OUT.mkdir(exist_ok=True)
    db_path = OUT / "demo.db"
    for p in OUT.glob("demo.db*"):
        p.unlink()
    s = Settings.from_env()
    s.SEND_RETRY_DELAYS = "0,0,0"
    db = DB(str(db_path))
    e = Engine(s, db, SandboxEmailProvider(db, s.EMAIL_FROM_ADDRESS), make_interpreter(s), ManualClock(),
               sleep=lambda _: None)
    print(f"Interpreter: {e.interpreter.name}   (set ANTHROPIC_API_KEY in .env to use Claude)")

    bar("1. The provided template (Glowleaf_Input_Template.xlsx)")
    out = e.upload((ROOT / "data/Glowleaf_Input_Template.xlsx").read_bytes(), "Glowleaf_Input_Template.xlsx",
                   "manager@example.com", confirm=True)
    riya = e.provider.mailbox("riya.kapoor@example.com")[0]
    print(f"→ creator  {riya['subject']}\n{riya['body']}\n")
    e.clock.advance(6)
    e.provider.deliver_inbound(sender="riya.kapoor@example.com", subject="Re: " + riya["subject"],
                               body="Hi! I'd do it for 12k.", now=e.clock.now(), in_reply_to=riya["message_id"])
    print("← Riya: Hi! I'd do it for 12k.\n")
    e.tick()
    for m in e.provider.mailbox()[1:]:
        print(f"→ {m['recipient']:<26} {m['subject']}\n{m['body']}\n")

    bar("2. A broken roster (an invitation for a creator who isn't on the list)")
    import io
    from openpyxl import load_workbook
    wb = load_workbook(ROOT / "data/Glowleaf_Input_Template.xlsx")
    wb["Invitations"]["B2"] = "C999"
    wb["Creators"]["C2"] = None
    buf = io.BytesIO()
    wb.save(buf)
    bad = e.upload(buf.getvalue(), "broken.xlsx", "manager@example.com", confirm=True)
    m = e.provider.mailbox("manager@example.com")[-1]
    print(f"status: {bad['status']}; creator emails sent for this file: 0\n→ manager  {m['subject']}\n{m['body']}")

    bar(f"3. Demo campaign: {len(PERSONAS)} simulated creators, 2 hours compressed")
    (ROOT / "data/demo_roster_20.xlsx").write_bytes(build_roster(PERSONAS, "brand.manager@glowleaf.test"))
    camp = Campaign(InProcess(e), PERSONAS, manager="brand.manager@glowleaf.test")
    camp.start()
    view = camp.run(130)
    start = view["run"]["started_at"]
    print(f"started {start[11:16]}  ·  completed {view['run']['completed_at'][11:16]}\n\nTimeline of every email:")
    persona_of = {f"INV-{i:03d}": p.key for i, p in enumerate(PERSONAS, 1)}
    for o in view["outbox"]:
        who = "manager" if o["kind"] == "manager" else persona_of.get(o["invite_id"], "")
        amt = f" ₹{o['approved_amount']:,}" if o["approved_amount"] else ""
        print(f"  {o['sent_at'][11:16] if o['sent_at'] else '--:--'}  {o['status']:<6} → {who:<13} {o['subject']}{amt}")

    bar("Creator outreach summary (the one email the manager reads)")
    summ = [o for o in view["outbox"] if o["template"] == "summary"][0]
    print(summ["body"])
    bar("Escalation emails")
    for o in [o for o in view["outbox"] if o["template"] == "escalation"]:
        print(f"Subject: {o['subject']}\n{o['body']}\n" + "-" * 78)

    bar("Checks")
    probs = check_expectations(view, PERSONAS)
    supp = [dict(r) for r in db.q("SELECT * FROM suppression")]
    import json
    views = [json.loads(json.dumps(e.run_view(r["run_id"]), default=str)) for r in db.q("SELECT run_id FROM runs")]
    kills = check(views, e.provider.mailbox(), supp)
    print("Persona expectations:", "all met" if not probs else probs)
    print("Kill criteria K1–K10:", "all pass" if not kills else kills)
    (OUT / "summary.txt").write_text(summ["body"] + "\n")
    print(f"\nDemo database: {db_path}  (open the dashboard with DATABASE_PATH={db_path.relative_to(ROOT)})")
    print("Demo roster for manual upload: data/demo_roster_20.xlsx")


if __name__ == "__main__":
    main()
