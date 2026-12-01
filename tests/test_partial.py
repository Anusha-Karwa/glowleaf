"""A rejected roster can, by the manager's explicit choice, go ahead with only its complete
invitations. Incomplete ones are never contacted and stay accounted for as ESCALATED."""
import io
import re

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.api import create_app
from tests.conftest import TEMPLATE, kill_check, make_engine

BROKEN = (TEMPLATE.parent / "broken_roster.xlsx").read_bytes()
SUMMARY_RE = re.compile(r"^INV-\d+ \| (CONFIRMED \| \d+|DECLINED \| -|NO_RESPONSE \| -|ESCALATED \| -)$")


def client():
    return TestClient(create_app(make_engine(WORKER_ENABLED=False, CLOCK="manual"), store=None))


def test_check_then_launch_only_the_complete_invitations():
    with client() as c:
        j = c.post("/api/campaign/check", files={"file": ("b.xlsx", BROKEN)}, data={"uploader_email": "boss@glowleaf.in"}).json()
        v = j["view"]
        assert v["status"] == "PREFLIGHT" and v["check"]["ready"] == 1 and v["check"]["need_fixing"] == 3
        assert [m["subject"] for m in v["inbox"]] == ["Roster check: 4 problems found"]       # told first, as the brief says
        assert "will NOT be contacted: INV-002, INV-003, INV-004" in v["inbox"][0]["body"]
        assert [x["invite_id"] for x in v["preview"]["skipped_missing_data"]] == ["INV-002", "INV-003", "INV-004"]
        j = c.post("/api/campaign/start", json={"snapshot": j["snapshot"]}).json()
        assert [r["state"] for r in j["view"]["runway"]][:2] == ["done", "done"]
        j = c.post("/api/campaign/reply", json={"snapshot": j["snapshot"], "invite_id": "INV-001", "text": "I'd do it for 12k"}).json()
        v = j["view"]
        assert v["status"] == "COMPLETE" and v["runway"][-1]["state"] == "done"
        assert v["summary"]["body"].splitlines() == ["INV-001 | CONFIRMED | 12000", "INV-002 | ESCALATED | -",
                                                     "INV-003 | ESCALATED | -", "INV-004 | ESCALATED | -"]
        assert all(SUMMARY_RE.match(x) for x in v["summary"]["body"].splitlines())
        assert {e["invite_id"] for e in v["all_emails"] if e["kind"] == "creator"} == {"INV-001"}
        skipped = [x for x in v["creators"] if x["invite_id"] != "INV-001"]
        assert all(x["status_label"] == "Missing data: not contacted" and x["emails_sent"] == 0 for x in skipped)
        assert {x["manager_email"] for x in v["creators"]} == {"manager@example.com"}
        assert v["funnel"] == {"invited": 1, "replied": 1, "agreed": 1, "total": 1}
        assert v["fees"][0]["final_fee"] == 12000


def test_whole_file_problems_cannot_be_skipped():
    wb = Workbook()
    wb.active.title = "Creators"
    wb.active.append(["creator_id", "name", "email", "niche", "standard_fee", "max_fee"])
    buf = io.BytesIO()
    wb.save(buf)
    with client() as c:
        j = c.post("/api/campaign/check", files={"file": ("x.xlsx", buf.getvalue())}).json()
        assert j["view"]["status"] == "REJECTED"
        assert j["view"]["partial"]["possible"] is False and "whole file" in j["view"]["partial"]["why_not"]
        r = c.post("/api/campaign/proceed", json={"snapshot": j["snapshot"]})
        assert r.status_code == 400


def test_clean_file_has_nothing_to_skip():
    with client() as c:
        j = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}).json()
        assert j["view"]["partial"] is None
        assert c.post("/api/campaign/proceed", json={"snapshot": j["snapshot"]}).status_code == 400


def test_automated_process_endpoint_stays_strict():
    with client() as c:
        j = c.post("/api/process", files={"file": ("b.xlsx", BROKEN)}).json()
        assert j["status"] == "REJECTED" and not [e for e in j["emails"] if e["kind"] == "creator"]


def test_partial_campaign_passes_every_kill_criterion():
    e = make_engine()
    out = e.upload(BROKEN, "b.xlsx", "boss@glowleaf.in", confirm=True, skip_incomplete=True)
    assert out["status"] == "RUNNING"
    for _ in range(30):            # the worker ticks every few minutes
        e.clock.advance(5)
        e.tick()
    assert kill_check(e) == []
    assert [m["recipient"] for m in e.provider.mailbox() if "creators" in m["recipient"] or "example.com" in m["recipient"]
            and m["recipient"] != "manager@example.com"] == ["riya.kapoor@example.com", "riya.kapoor@example.com"]
