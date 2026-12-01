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


def test_dashboard_page_assets_and_samples():
    c, e = client()
    with c:
        home = c.get("/")
        assert home.status_code == 200 and "Glowleaf" in home.text and "/static/app.js" in home.text
        assert c.get("/static/app.js").status_code == 200 and c.get("/static/styles.css").status_code == 200
        for n in ("sample_roster.xlsx", "demo_roster_20.xlsx", "broken_roster.xlsx"):
            r = c.get(f"/samples/{n}")
            assert r.status_code == 200 and r.content[:2] == b"PK"
        assert c.get("/samples/../app/api.py").status_code == 404
        assert c.get("/static/..%2Fapi.py").status_code == 404


def test_campaign_flow_through_the_dashboard_api():
    c, e = client()
    with c:
        r = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}, data={"uploader_email": "m@example.com"})
        j = r.json()
        v = j["view"]
        assert v["status"] == "PREFLIGHT" and v["preview"]["budget_min"] == 10000 and v["creators"][0]["name"] == "Riya Kapoor"
        assert v["inbox"] == []                                   # nothing sent before launch
        j = c.post("/api/campaign/start", json={"snapshot": j["snapshot"]}).json()
        assert j["view"]["status"] == "RUNNING" and j["view"]["creators"][0]["status"] == "AWAITING_REPLY"
        j = c.post("/api/campaign/reply", json={"snapshot": j["snapshot"], "invite_id": "INV-001", "text": "I'd do it for 12k"}).json()
        v = j["view"]
        cr = v["creators"][0]
        assert cr["status"] == "CONFIRMED" and cr["final_fee"] == 12000 and v["status"] == "COMPLETE"
        assert v["summary"]["body"] == "INV-001 | CONFIRMED | 12000"
        texts = [m.get("text", "") for m in cr["thread"] if m["kind"] == "decision"]
        assert any("within the approved maximum" in t for t in texts)
        assert [m["kind"] for m in cr["thread"]][:2] == ["out", "decision"] or "out" in [m["kind"] for m in cr["thread"]]
        assert v["budget"]["committed"] == 12000 and v["budget"]["above_max"] == 0


def test_campaign_advance_reaches_the_end_and_explains_timeouts():
    c, e = client()
    with c:
        j = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}).json()
        j = c.post("/api/campaign/start", json={"snapshot": j["snapshot"]}).json()
        j = c.post("/api/campaign/advance", json={"snapshot": j["snapshot"], "minutes": 40}).json()
        assert j["view"]["creators"][0]["reminder_sent"] and j["view"]["minute"] == 40
        j = c.post("/api/campaign/advance", json={"snapshot": j["snapshot"], "to_end": True}).json()
        v = j["view"]
        assert v["status"] == "COMPLETE" and v["summary"]["body"] == "INV-001 | NO_RESPONSE | -"
        assert any("No reply 35 minutes after the reminder" in a["text"] for a in v["activity"])


def test_file_with_problems_in_the_dashboard_launches_only_complete_rows():
    c, e = client()
    with c:
        broken = (TEMPLATE.parent / "broken_roster.xlsx").read_bytes()
        v = c.post("/api/campaign/check", files={"file": ("b.xlsx", broken)}).json()["view"]
        assert v["status"] == "PREFLIGHT"
        assert v["check"]["ready"] == 1 and v["check"]["need_fixing"] == 3 and v["check"]["problem_count"] == 4
        assert [g["invite_id"] for g in v["check"]["problems"]] == ["INV-002", "INV-003", "INV-004"]
        assert v["inbox"][0]["subject"] == "Roster check: 4 problems found"           # manager told clearly
        assert not [m for m in v["all_emails"] if m["kind"] == "creator"]               # nothing to creators yet


def test_campaign_api_rejects_bad_requests_cleanly():
    c, e = client()
    with c:
        assert c.post("/api/campaign/start", json={"snapshot": "nonsense"}).status_code == 400
        assert c.post("/api/campaign/start", content=b"not json", headers={"content-type": "application/json"}).status_code == 400
        j = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}).json()
        snap = j["snapshot"]
        tampered = snap[:-6] + ("A" if snap[-6] != "A" else "B") + snap[-5:]
        r = c.post("/api/campaign/start", json={"snapshot": tampered})
        assert r.status_code == 400 and "integrity" in r.json()["error"]
        r = c.post("/api/campaign/reply", json={"snapshot": snap, "invite_id": "INV-001", "text": "yes"})
        assert r.status_code == 400 and "Start outreach" in r.json()["error"]
        j = c.post("/api/campaign/start", json={"snapshot": snap}).json()
        assert c.post("/api/campaign/start", json={"snapshot": j["snapshot"]}).status_code == 400   # can't launch twice
        assert c.post("/api/campaign/reply", json={"snapshot": j["snapshot"], "invite_id": "INV-001", "text": ""}).status_code == 400
        assert c.post("/api/campaign/reply", json={"snapshot": j["snapshot"], "invite_id": "INV-999", "text": "hi"}).status_code == 400
        assert c.post("/api/campaign/advance", json={"snapshot": j["snapshot"], "minutes": "abc"}).status_code == 400
        assert c.get("/api/health").json()["ok"]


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


def test_dashboard_page_has_config_built_in_and_cacheable_assets():
    from fastapi.testclient import TestClient
    from app.api import create_app
    c = TestClient(create_app(store=None))
    r = c.get("/")
    assert "window.__GL_CONFIG__=" in r.text and "/static/app.js?v=" in r.text and "s-maxage" in r.headers["cache-control"]
    js = c.get("/static/app.js")
    assert js.status_code == 200 and "immutable" in js.headers["cache-control"]


def test_every_page_the_dashboard_routes_to_is_defined():
    """Guards against a page's code going missing (the router would fail silently in the browser)."""
    import re
    from pathlib import Path
    js = Path(__file__).resolve().parent.parent.joinpath("app/static/app.js").read_text()
    called = set(re.findall(r"\b(render[A-Z]\w*|draw[A-Z]\w*|checkSample|checkFile|stepper)\(", js))
    defined = set(re.findall(r"^(?:async )?function (\w+)\(", js, re.M))
    assert {"renderNew", "renderHome", "renderCampaigns", "renderHow", "renderCampaign"} <= called
    assert called <= defined, f"called but not defined: {called - defined}"
