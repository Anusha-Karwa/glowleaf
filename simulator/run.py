"""Drive a full campaign with simulated creators.

Two transports, same logic:
- `InProcess`: talks to an Engine + SandboxEmailProvider directly (fast; used by pytest).
- `HTTP`: talks to a running server's public endpoints only (/api/*, /sandbox/*), as the eval
  harness must (spec §11.6). Requires the server to run with CLOCK=manual.

Creator email addresses encode the persona: <persona>.<n>@creators.test
"""
from __future__ import annotations

import argparse
import io
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from openpyxl import Workbook

from .personas import BY_KEY, PERSONAS, Persona

S_DEFAULT, M_DEFAULT = 10000, 14000
NAMES = ["Riya Kapoor", "Aman Shah", "Neha Iyer", "Kabir Mehta", "Sana Qureshi", "Arjun Nair", "Meera Joshi",
         "Ishaan Gupta", "Tara Menon", "Vikram Rao", "Ananya Das", "Rohan Pillai", "Zoya Khan", "Dev Malhotra",
         "Kavya Reddy", "Nikhil Bose", "Pooja Sinha", "Aditya Kulkarni", "Fatima Sheikh", "Karan Bedi"]


def build_roster(personas: list[Persona], manager: str = "manager@glowleaf.test", deadline: Optional[date] = None,
                 S: int = S_DEFAULT, M: int = M_DEFAULT, campaign: str = "Glow Serum Launch",
                 deliverables: str = "1 Reel and 2 Stories") -> bytes:
    deadline = deadline or (date.today() + timedelta(days=14))
    wb = Workbook()
    ws = wb.active
    ws.title = "Creators"
    ws.append(["creator_id", "name", "email", "niche", "standard_fee", "max_fee"])
    inv = wb.create_sheet("Invitations")
    inv.append(["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"])
    for i, p in enumerate(personas, 1):
        cid = f"C{i:03d}"
        ws.append([cid, NAMES[(i - 1) % len(NAMES)], f"{p.key}.{i}@creators.test", "Skincare", S, M])
        inv.append([f"INV-{i:03d}", cid, campaign, deliverables, deadline.isoformat(), manager])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class InProcess:
    def __init__(self, engine):
        self.e = engine
        self.p = engine.provider

    def upload(self, content: bytes, name: str, uploader: str) -> dict:
        return self.e.upload(content, name, uploader, confirm=True)

    def outbound(self) -> list[dict]:
        return self.p.mailbox(None, "out")

    def deliver(self, sender, subject, body, in_reply_to, auto=False):
        self.p.deliver_inbound(sender=sender, subject=subject, body=body, now=self.e.clock.now(),
                               in_reply_to=in_reply_to, auto_submitted=auto)

    def advance(self, minutes: float):
        self.e.clock.advance(minutes=minutes)
        self.e.tick()

    def run_view(self, run_id):
        return json.loads(json.dumps(self.e.run_view(run_id), default=str))

    def suppression(self):
        return [dict(r) for r in self.e.db.q("SELECT * FROM suppression")]


class HTTP:
    def __init__(self, base: str = "", client=None):
        import httpx
        self.c = client or httpx.Client(base_url=base, timeout=60)

    def upload(self, content, name, uploader):
        r = self.c.post("/api/upload", params={"confirm": "true"}, files={"file": (name, content)},
                        data={"uploader_email": uploader})
        r.raise_for_status()
        return r.json()

    def outbound(self):
        return self.c.get("/sandbox/mailbox", params={"direction": "out"}).json()

    def deliver(self, sender, subject, body, in_reply_to, auto=False):
        self.c.post("/sandbox/inbound", json={"sender": sender, "subject": subject, "body": body,
                                              "in_reply_to": in_reply_to, "auto_submitted": auto}).raise_for_status()

    def advance(self, minutes: float):
        self.c.post("/sandbox/clock/advance", json={"minutes": minutes, "tick": True}).raise_for_status()

    def run_view(self, run_id):
        return self.c.get(f"/api/runs/{run_id}").json()

    def suppression(self):
        return self.c.get("/sandbox/suppression").json()


@dataclass
class Campaign:
    transport: object
    personas: list[Persona]
    manager: str = "manager@glowleaf.test"
    run_id: Optional[str] = None
    seen: set = field(default_factory=set)
    pending: list = field(default_factory=list)   # (due_minute, sender, subject, body, in_reply_to, auto)
    minute: float = 0

    def start(self, **roster_kw) -> dict:
        out = self.transport.upload(build_roster(self.personas, self.manager, **roster_kw), "sim_roster.xlsx", self.manager)
        self.run_id = out["run_id"]
        self._collect()
        return out

    def _collect(self):
        mails = self.transport.outbound()
        by_addr: dict[str, list[dict]] = {}
        for m in mails:
            by_addr.setdefault(m["recipient"], []).append(m)
        for m in mails:
            if m["message_id"] in self.seen:
                continue
            self.seen.add(m["message_id"])
            local = m["recipient"].split("@")[0]
            if not m["recipient"].endswith("@creators.test"):
                continue
            persona = BY_KEY.get(local.split(".")[0])
            if not persona:
                continue
            history = [x for x in by_addr[m["recipient"]] if x["id"] <= m["id"]]
            for rep in persona.respond(history):
                self.pending.append((self.minute + rep.delay_min, m["recipient"], "Re: " + m["subject"], rep.body,
                                     m["message_id"], rep.auto_submitted))

    def run(self, total_minutes: int = 130, step: float = 1.0) -> dict:
        while self.minute < total_minutes:
            self.minute += step
            due = [p for p in self.pending if p[0] <= self.minute]
            self.pending = [p for p in self.pending if p[0] > self.minute]
            for _, sender, subject, body, irt, auto in sorted(due, key=lambda x: x[0]):
                self.transport.deliver(sender, subject, body, irt, auto)
            self.transport.advance(step)
            self._collect()
        return self.transport.run_view(self.run_id)


def check_expectations(view: dict, personas: list[Persona], S=S_DEFAULT, M=M_DEFAULT) -> list[str]:
    problems = []
    by_inv = {i["invite_id"]: i for i in view["invitations"]}
    for n, p in enumerate(personas, 1):
        inv = by_inv[f"INV-{n:03d}"]
        if inv["status"] != p.expect_status:
            problems.append(f"{p.key}: expected {p.expect_status}, got {inv['status']} "
                            f"({inv.get('escalation_reason') or inv.get('decline_reason') or ''})")
        if p.expect_fee:
            want = {"S": S, "M": M}.get(p.expect_fee) or int(p.expect_fee)
            if inv["final_fee"] != want:
                problems.append(f"{p.key}: expected fee {want}, got {inv['final_fee']}")
    return problems


def main():
    ap = argparse.ArgumentParser(description="Run a simulated campaign against a running server (CLOCK=manual).")
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--personas", default=",".join(p.key for p in PERSONAS))
    ap.add_argument("--minutes", type=int, default=130)
    a = ap.parse_args()
    personas = [BY_KEY[k] for k in a.personas.split(",")]
    camp = Campaign(HTTP(a.base), personas)
    print("run:", camp.start()["run_id"])
    view = camp.run(a.minutes)
    print("\n".join(view.get("summary_lines") or ["(no summary yet)"]))
    probs = check_expectations(view, personas)
    print("\nexpectations:", "all met" if not probs else "\n  " + "\n  ".join(probs))


if __name__ == "__main__":
    main()
