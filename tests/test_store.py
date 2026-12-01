"""Campaigns stored in Postgres (Neon in production). Runs against TEST_DATABASE_URL, or a local
server on port 5433; skipped when neither is reachable."""
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.store import ConflictError, PostgresStore
from tests.conftest import TEMPLATE, make_engine

URL = os.environ.get("TEST_DATABASE_URL", "postgresql://glow@127.0.0.1:5433/postgres")


def _reachable():
    try:
        import psycopg
        psycopg.connect(URL, connect_timeout=2).close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _reachable(), reason="no Postgres available")


@pytest.fixture
def db_url():
    import psycopg
    name = "glowtest_" + uuid.uuid4().hex[:8]
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    yield URL.rsplit("/", 1)[0] + "/" + name
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def client(db_url):
    store = PostgresStore(db_url)
    with TestClient(create_app(make_engine(WORKER_ENABLED=False, CLOCK="manual"), store=store)) as c:
        yield c, store, db_url


def test_full_campaign_is_stored_in_the_database(client):
    c, store, url = client
    assert c.get("/api/config").json()["storage"] == "database"
    j = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}).json()
    cid = j["id"]
    assert "snapshot" not in j and j["view"]["status"] == "PREFLIGHT"
    assert [x["id"] for x in c.get("/api/campaigns").json()["campaigns"]] == [cid]
    c.post("/api/campaign/start", json={"id": cid})
    v = c.post("/api/campaign/reply", json={"id": cid, "invite_id": "INV-001", "text": "I'd do it for 12k"}).json()["view"]
    assert v["summary"]["body"] == "INV-001 | CONFIRMED | 12000"
    # a brand-new app instance (another serverless machine) sees the same campaign
    with TestClient(create_app(make_engine(WORKER_ENABLED=False), store=PostgresStore(url))) as c2:
        got = c2.get(f"/api/campaigns/{cid}").json()["view"]
        assert got["status"] == "COMPLETE" and got["creators"][0]["final_fee"] == 12000
        listed = c2.get("/api/campaigns").json()["campaigns"][0]
        assert listed["status"] == "COMPLETE" and listed["committed"] == 12000
    import psycopg
    with psycopg.connect(url) as db:
        inv = db.execute("SELECT invite_id, status, final_fee FROM campaign_invitations WHERE campaign_id=%s", (cid,)).fetchall()
        mails = db.execute("SELECT template FROM campaign_emails WHERE campaign_id=%s ORDER BY n", (cid,)).fetchall()
        row = db.execute("SELECT status, confirmed, committed_inr, version FROM campaigns WHERE id=%s", (cid,)).fetchone()
    assert inv == [("INV-001", "CONFIRMED", 12000)]
    assert [m[0] for m in mails] == ["invite", "confirm", "summary"]
    assert row == ("COMPLETE", 1, 12000, 3)


def test_advance_to_end_and_delete(client):
    c, store, url = client
    cid = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}).json()["id"]
    c.post("/api/campaign/start", json={"id": cid})
    v = c.post("/api/campaign/advance", json={"id": cid, "to_end": True}).json()["view"]
    assert v["summary"]["body"] == "INV-001 | NO_RESPONSE | -"
    assert c.delete(f"/api/campaigns/{cid}").json()["ok"]
    assert c.get(f"/api/campaigns/{cid}").status_code == 404
    assert c.post("/api/campaign/start", json={"id": cid}).status_code == 404


def test_rejected_roster_is_stored_too(client):
    c, store, url = client
    from openpyxl import Workbook
    import io
    wb = Workbook()
    wb.active.title = "Creators"                     # no Invitations sheet: a whole-file problem
    buf = io.BytesIO()
    wb.save(buf)
    j = c.post("/api/campaign/check", files={"file": ("x.xlsx", buf.getvalue())}).json()
    assert j["view"]["status"] == "REJECTED"
    assert c.get("/api/campaigns").json()["campaigns"][0]["status"] == "REJECTED"


def test_two_actions_at_once_cannot_overwrite_each_other(client):
    c, store, url = client
    cid = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}).json()["id"]
    state, version, view = store.get(cid)
    store.save(cid, state, view, version)                  # someone else saved first
    with pytest.raises(ConflictError):
        store.save(cid, state, view, version)              # stale version is refused


def test_database_refuses_a_fee_above_max(client):
    c, store, url = client
    cid = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}).json()["id"]
    import psycopg
    with psycopg.connect(url) as db, pytest.raises(psycopg.errors.CheckViolation):
        db.execute("UPDATE campaign_invitations SET final_fee = max_fee + 1 WHERE campaign_id=%s", (cid,))


def test_unknown_campaign_and_unreachable_database():
    bad = PostgresStore("postgresql://nobody@127.0.0.1:1/none")
    with TestClient(create_app(make_engine(WORKER_ENABLED=False), store=bad), raise_server_exceptions=False) as c:
        r = c.get("/api/campaigns")
        assert r.status_code == 503 and "database" in r.json()["error"]
        assert c.get("/api/health").json()["ok"]            # the app itself keeps running


def test_opt_out_carries_over_to_every_later_campaign(client):
    c, store, url = client
    cid = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}).json()["id"]
    c.post("/api/campaign/start", json={"id": cid})
    c.post("/api/campaign/reply", json={"id": cid, "invite_id": "INV-001", "text": "Please stop emailing me"})
    assert store.do_not_contact()[0][0] == "riya.kapoor@example.com"
    v = c.post("/api/campaign/check", files={"file": ("again.xlsx", TEMPLATE.read_bytes())}).json()
    assert any("asked not to be emailed" in w["text"] for w in v["view"]["warnings"])
    v = c.post("/api/campaign/start", json={"id": v["id"]}).json()["view"]
    cr = v["creators"][0]
    assert cr["status"] == "DECLINED" and cr["emails_sent"] == 0
    assert not [e for e in v["all_emails"] if e["kind"] == "creator"]


def test_file_with_problems_in_database_mode(client):
    c, store, url = client
    broken = (TEMPLATE.parent / "broken_roster.xlsx").read_bytes()
    j = c.post("/api/campaign/check", files={"file": ("b.xlsx", broken)}).json()
    assert j["view"]["status"] == "PREFLIGHT" and j["view"]["check"]["need_fixing"] == 3
    assert [x["id"] for x in c.get("/api/campaigns").json()["campaigns"]] == [j["id"]]
    v = c.post("/api/campaign/start", json={"id": j["id"]}).json()["view"]
    assert v["status"] == "RUNNING" and v["funnel"]["invited"] == 1
