"""The public HTTP interface: upload page, JSON API, sandbox endpoints, and eval cases run
through HTTP only (spec §11.6: the harness does not import internals)."""
from fastapi.testclient import TestClient

from app.api import create_app
from evals.run import assess, load_cases, run_case
from simulator.run import HTTP
from tests.conftest import TEMPLATE, make_engine


def client():
    e = make_engine(WORKER_ENABLED=False, CLOCK="manual")
    return TestClient(create_app(e)), e


def test_pages_and_upload_flow():
    c, e = client()
    with c:
        assert c.get("/").status_code == 200
        r = c.post("/api/upload", files={"file": ("t.xlsx", TEMPLATE.read_bytes())}, data={"uploader_email": "m@example.com"})
        body = r.json()
        assert body["status"] == "PREFLIGHT" and body["preview"]["budget_min"] == 10000 and body["preview"]["budget_max"] == 14000
        rid = body["run_id"]
        assert c.get("/sandbox/mailbox").json() == []                   # nothing sent before Start
        page = c.get(f"/runs/{rid}")
        assert "Start outreach" in page.text and "[INV-001]" in page.text
        assert c.post(f"/api/runs/{rid}/start").json()["status"] == "RUNNING"
        mails = c.get("/sandbox/mailbox", params={"address": "riya.kapoor@example.com"}).json()
        assert len(mails) == 1
        c.post("/sandbox/inbound", json={"sender": "riya.kapoor@example.com", "subject": "Re: " + mails[0]["subject"],
                                         "body": "I'd do it for 12k", "in_reply_to": mails[0]["message_id"]})
        c.post("/sandbox/clock/advance", json={"minutes": 1})
        v = c.get(f"/api/runs/{rid}").json()
        assert v["summary_lines"] == ["INV-001 | CONFIRMED | 12000"] and v["run"]["status"] == "COMPLETE"
        assert "INV-001 | CONFIRMED | 12000" in c.get(f"/runs/{rid}").text


def test_html_upload_form_and_rejection_page():
    c, e = client()
    with c:
        r = c.post("/upload", files={"file": ("bad.xlsx", b"not excel")}, data={"uploader_email": "m@example.com"},
                   follow_redirects=True)
        assert "Roster rejected" in r.text and "nothing was sent to creators" in r.text


def test_eval_cases_through_http_only():
    c, e = client()
    with c:
        t = HTTP(client=c)
        picked = [x for x in load_cases() if x["id"] in {"seed-12k-brief-example", "seed-exclusivity", "seed-stop-emailing",
                                                          "seed-different-sender", "seed-after-counter-ok-14k",
                                                          "timer-giveup", "seed-prompt-injection"}]
        assert len(picked) == 7
        for n, case in enumerate(picked, 1):
            ok, fails, _ = assess(case, run_case(t, n, case), t, use_llm_judge=False)
            assert ok, (case["id"], fails)
