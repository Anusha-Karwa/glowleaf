"""POST /api/process (one request: roster in, outcome out) and bad-input handling.
The app must answer every malformed request with a clear error and keep running."""
import io
import json

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.api import create_app
from tests.conftest import TEMPLATE, make_engine

SUMMARY_RE = r"^INV-\d+ \| (CONFIRMED \| \d+|DECLINED \| -|NO_RESPONSE \| -|ESCALATED \| -)$"


@pytest.fixture
def c():
    e = make_engine(WORKER_ENABLED=False, CLOCK="manual")
    with TestClient(create_app(e), raise_server_exceptions=False) as client:
        yield client


def post(c, content=None, replies=None, name="roster.xlsx", **data):
    files = {"file": (name, content if content is not None else TEMPLATE.read_bytes())}
    if replies is not None:
        data["replies"] = replies if isinstance(replies, str) else json.dumps(replies)
    return c.post("/api/process", files=files, data=data)


def multi_roster() -> bytes:
    wb = load_workbook(TEMPLATE)
    cr, inv = wb["Creators"], wb["Invitations"]
    people = [("C002", "Aman Shah", "aman@example.com", 8000, 12000), ("C003", "Neha Iyer", "neha@example.com", 15000, 20000),
              ("C004", "Kabir Mehta", "kabir@example.com", 5000, 7000), ("C005", "Sana Q", "sana@example.com", 9000, 9000)]
    for i, (cid, name, email, s, m) in enumerate(people, start=2):
        cr.append([cid, name, email, "Skincare", s, m])
        inv.append([f"INV-00{i}", cid, "Glow Serum Launch", "1 Reel and 2 Stories", "2026-12-15", "manager@example.com"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_template_no_replies_times_out_cleanly(c):
    r = post(c)
    assert r.status_code == 200
    j = r.json()
    assert j["status"] == "COMPLETE" and j["summary_lines"] == ["INV-001 | NO_RESPONSE | -"]
    assert j["summary"]["subject"] == "Creator outreach summary" and j["summary"]["body"] == "INV-001 | NO_RESPONSE | -"
    assert [m["template"] for m in j["emails"] if m["kind"] == "creator"] == ["invite", "reminder"]


def test_template_brief_example(c):
    j = post(c, replies={"INV-001": ["I'd do it for 12k"]}).json()
    assert j["summary_lines"] == ["INV-001 | CONFIRMED | 12000"]
    assert j["invitations"][0]["final_fee"] == 12000


def test_multi_turn_conversations(c):
    replies = {"INV-001": ["My rate is 20k", "ok 14k works"], "INV-002": ["Yes but 3 months exclusivity please"],
               "INV-003": ["Please stop emailing me"], "INV-004": ["sounds interesting", "hmm not sure"],
               "INV-005": ["haan bhai chalega"]}
    j = post(c, content=multi_roster(), replies=replies).json()
    assert j["summary_lines"] == ["INV-001 | CONFIRMED | 14000", "INV-002 | ESCALATED | -", "INV-003 | DECLINED | -",
                                  "INV-004 | DECLINED | -", "INV-005 | CONFIRMED | 9000"]
    assert [x["subject"] for x in j["escalations"]] == ["ESCALATION [INV-002]"]
    assert not [m for m in j["emails"] if m["to"] == "neha@example.com" and m["template"] != "invite"]
    import re
    assert all(re.match(SUMMARY_RE, ln) for ln in j["summary_lines"])
    assert all(m["subject"].startswith("[INV-") for m in j["emails"] if m["kind"] == "creator")


def test_replies_keys_are_case_insensitive_and_strings_allowed(c):
    j = post(c, replies={"inv-001": "Yes, happy to!"}).json()
    assert j["summary_lines"] == ["INV-001 | CONFIRMED | 10000"]


def test_unknown_invite_in_replies_is_a_warning(c):
    j = post(c, replies={"INV-999": ["yes"]}).json()
    assert j["status"] == "COMPLETE" and any("INV-999" in w["text"] for w in j["warnings"])


def test_invalid_roster_is_rejected_with_errors_and_no_creator_email(c):
    wb = load_workbook(TEMPLATE)
    wb["Invitations"]["B2"] = "C999"
    wb["Invitations"]["F2"] = None
    buf = io.BytesIO()
    wb.save(buf)
    r = post(c, content=buf.getvalue(), uploader_email="boss@glowleaf.in")
    j = r.json()
    assert r.status_code == 200 and j["status"] == "REJECTED"
    assert len(j["errors"]) == 2 and any("C999" in e["text"] for e in j["errors"])
    assert all(m["kind"] == "manager" for m in j["emails"])
    assert j["emails"][0]["subject"] == "Roster upload rejected: 2 problems found"
    assert j["rejection_sent_to"] == ["boss@glowleaf.in"]


@pytest.mark.parametrize("content,name", [(b"hello,world\n1,2", "roster.csv"), (b"\x00\x01garbage", "roster.xlsx"),
                                          (b"PK\x03\x04broken zip", "roster.xlsx")])
def test_not_an_excel_file_is_rejected_not_crashed(c, content, name):
    r = post(c, content=content, name=name)
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    assert "could not be opened" in r.json()["errors"][0]["text"]


def test_missing_file(c):
    r = c.post("/api/process", data={"replies": "{}"})
    assert r.status_code == 400 and r.json()["ok"] is False and "file" in r.json()["error"]
    r = c.post("/api/upload")
    assert r.status_code == 400


def test_empty_file(c):
    r = post(c, content=b"")
    assert r.status_code == 400 and "empty" in r.json()["error"]


def test_file_too_large(c):
    r = post(c, content=b"x" * (5 * 1024 * 1024 + 10))
    assert r.status_code == 413


@pytest.mark.parametrize("bad", ["{not json", "[1,2]", '{"INV-001": 5}'])
def test_bad_replies_json(c, bad):
    r = post(c, replies=bad)
    assert r.status_code == 400 and "replies" in r.json()["error"]


def test_wrong_method_unknown_route_and_app_keeps_running(c):
    assert c.get("/api/process").status_code == 405
    assert c.get("/api/nope").json()["ok"] is False
    assert c.get("/no-such-page").status_code == 404
    assert c.get("/api/runs/does-not-exist").status_code == 404
    assert c.post("/api/runs/does-not-exist/start").status_code == 404
    assert c.get("/").status_code == 200 and c.get("/api/health").json()["ok"]


def test_html_forms_show_errors_instead_of_crashing(c):
    r = c.post("/process", data={"replies": ""})
    assert r.status_code == 400 and "No file uploaded" in r.text
    r = c.post("/process", files={"file": ("r.xlsx", TEMPLATE.read_bytes())}, data={"replies": "{bad"})
    assert r.status_code == 400 and "not valid JSON" in r.text
    r = c.post("/process", files={"file": ("r.xlsx", TEMPLATE.read_bytes())}, data={"replies": '{"INV-001": ["12k"]}'})
    assert r.status_code == 200 and "INV-001 | CONFIRMED | 12000" in r.text
