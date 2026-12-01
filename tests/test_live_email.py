"""Live email mode, against a fake mailbox that behaves like Gmail (send + unread inbox).
Needs Postgres (live campaigns must persist between requests)."""
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.clock import utcnow
from app.email_provider import InboundEmail, PermanentInboxError
from app.store import PostgresStore
from tests.conftest import TEMPLATE, make_engine
from tests.test_store import URL, _reachable

pytestmark = pytest.mark.skipif(not _reachable(), reason="no Postgres available")


class FakeMailbox:
    def __init__(self):
        self.sent, self.inbox, self.seen, self.down = [], [], set(), False

    def send(self, *, to, subject, body, in_reply_to, now, idempotency_key):
        mid = f"<{uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key).hex}@gmail.test>"
        if not any(s["mid"] == mid for s in self.sent):
            self.sent.append({"to": to, "subject": subject, "body": body, "mid": mid})
        return mid

    def fetch_new(self, now):
        if self.down:
            raise PermanentInboxError("auth revoked")
        return [m for m in self.inbox if m.uid not in self.seen]

    def mark_seen(self, uids):
        self.seen |= set(uids)

    # helpers
    def reply(self, to_mail, sender, body, bounce=False):
        self.inbox.append(InboundEmail(message_id=f"<{uuid.uuid4().hex}@creator>", sender=sender,
                                       subject="Re: " + to_mail["subject"], body=body, received_at=utcnow(),
                                       in_reply_to=None if bounce else to_mail["mid"], references=[] if bounce else [to_mail["mid"]],
                                       uid=str(len(self.inbox) + 1), is_bounce=bounce))

    def to(self, addr):
        return [m for m in self.sent if m["to"] == addr]


@pytest.fixture
def live(tmp_path):
    import psycopg
    name = "glowlive_" + uuid.uuid4().hex[:8]
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    url = URL.rsplit("/", 1)[0] + "/" + name
    box = FakeMailbox()
    with TestClient(create_app(make_engine(WORKER_ENABLED=False), store=PostgresStore(url), mailbox=box)) as c:
        yield c, box
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


RIYA = "riya.kapoor@example.com"


def launch(c):
    j = c.post("/api/campaign/check", files={"file": ("s.xlsx", TEMPLATE.read_bytes())}).json()
    assert c.get("/api/config").json()["email"] == "live"
    v = c.post("/api/campaign/start", json={"id": j["id"]}).json()["view"]
    return j["id"], v


def test_real_negotiation_over_email(live):
    c, box = live
    cid, v = launch(c)
    assert [m["to"] for m in box.sent] == [RIYA]                           # the invitation really went out
    assert box.sent[0]["subject"].startswith("[INV-001]") and "₹10,000" in box.sent[0]["body"]
    box.reply(box.sent[0], RIYA, "My rate is 20k\n\nOn Mon, Glowleaf wrote:\n> Fee ₹10,000")
    v = c.post("/api/campaign/sync", json={"id": cid}).json()["view"]
    assert v["creators"][0]["status"] == "NEGOTIATING"
    counter = box.to(RIYA)[-1]
    assert "₹14,000" in counter["body"] and counter["subject"].startswith("[INV-001]")
    box.reply(counter, RIYA, "ok 14k works")
    v = c.post("/api/campaign/sync", json={"id": cid}).json()["view"]
    assert v["creators"][0]["status"] == "CONFIRMED" and v["creators"][0]["final_fee"] == 14000
    assert "Confirmed: ₹14,000" in box.to(RIYA)[-1]["body"]
    summary = [m for m in box.sent if m["subject"] == "Creator outreach summary"]
    assert len(summary) == 1 and summary[0]["to"] == "manager@example.com" and summary[0]["body"] == "INV-001 | CONFIRMED | 14000"
    assert box.seen == {"1", "2"}                                          # replies marked read only after processing
    c.post("/api/campaign/sync", json={"id": cid})                         # nothing sent twice
    assert len([m for m in box.sent if m["subject"] == "Creator outreach summary"]) == 1


def test_reply_from_a_stranger_is_not_acted_on(live):
    c, box = live
    cid, v = launch(c)
    box.reply(box.sent[0], "someone.else@gmail.com", "Yes, 12k!")
    v = c.post("/api/campaign/sync", json={"id": cid}).json()["view"]
    assert v["creators"][0]["status"] == "ESCALATED" and v["creators"][0]["reason"] == "a reply came from a different email address"
    assert not box.to("someone.else@gmail.com")


def test_bounce_escalates_unreachable(live):
    c, box = live
    cid, v = launch(c)
    box.reply(box.sent[0], "mailer-daemon@googlemail.com", f"Address not found: {RIYA}", bounce=True)
    v = c.post("/api/campaign/sync", json={"id": cid}).json()["view"]
    assert v["creators"][0]["status"] == "ESCALATED" and "bounced" in (v["creators"][0]["reason"] or "") or \
        v["creators"][0]["reason"] == "their email address bounced"


def test_opt_out_by_real_email(live):
    c, box = live
    cid, v = launch(c)
    box.reply(box.sent[0], RIYA, "Please stop emailing me")
    v = c.post("/api/campaign/sync", json={"id": cid}).json()["view"]
    assert v["creators"][0]["status"] == "DECLINED" and len(box.to(RIYA)) == 1


def test_inbox_down_pauses_creator_emails(live):
    c, box = live
    cid, v = launch(c)
    box.down = True
    v = c.post("/api/campaign/sync", json={"id": cid}).json()["view"]
    assert v["status"] == "PAUSED"
    assert any(m["subject"].startswith("Creator outreach paused") for m in box.sent)


def test_reminder_and_summary_on_the_real_clock(live, monkeypatch):
    c, box = live
    cid, v = launch(c)
    later = utcnow() + timedelta(minutes=41)
    monkeypatch.setattr("app.snapshot.utcnow", lambda: later)
    c.post("/api/campaign/sync", json={"id": cid})
    assert "Reminder" in box.to(RIYA)[-1]["subject"]
    much_later = utcnow() + timedelta(minutes=120)
    monkeypatch.setattr("app.snapshot.utcnow", lambda: much_later)
    v = c.post("/api/campaign/sync", json={"id": cid}).json()["view"]
    assert v["summary"]["body"] == "INV-001 | NO_RESPONSE | -"


def test_sandbox_actions_are_refused_in_live_mode(live):
    c, box = live
    cid, v = launch(c)
    assert c.post("/api/campaign/advance", json={"id": cid, "minutes": 5}).status_code == 400
    assert c.post("/api/campaign/reply", json={"id": cid, "invite_id": "INV-001", "text": "yes"}).status_code == 400


def test_parse_message_uses_the_date_header_but_never_the_future():
    from datetime import datetime, timezone
    from app.email_provider import parse_message
    now = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
    raw = (b"From: Riya <riya@example.com>\r\nSubject: Re: [INV-001] Hi\r\nDate: Tue, 01 Dec 2026 14:50:00 +0000\r\n"
           b"Message-ID: <a@b>\r\n\r\nMy rate is 12k")
    m = parse_message(raw, now, "7")
    assert m.received_at == datetime(2026, 12, 1, 14, 50, tzinfo=timezone.utc) and m.uid == "7"
    future = raw.replace(b"14:50:00", b"18:00:00")
    assert parse_message(future, now).received_at == now
    assert parse_message(raw.replace(b"Date: Tue, 01 Dec 2026 14:50:00 +0000\r\n", b"Date: garbage\r\n"), now).received_at == now


def test_scheduler_checks_are_recorded(monkeypatch):
    import pytest
    from tests.test_store import URL
    psycopg = pytest.importorskip("psycopg")
    try:
        psycopg.connect(URL, connect_timeout=2).close()
    except Exception:
        pytest.skip("no local Postgres")
    from fastapi.testclient import TestClient
    from app.api import create_app
    from app.store import PostgresStore
    st = PostgresStore(URL)
    c = TestClient(create_app(store=st, mailbox=FakeMailbox()))
    r = c.get("/api/sync", headers={"User-Agent": "cron-job.org (1.2; +https://cron-job.org/en/faq/)"})
    assert r.json()["sync"]["inbox"] == "ok"
    h = c.get("/api/sync/history").json()
    assert h["last_automatic"]["source"] == "cron-job.org"
