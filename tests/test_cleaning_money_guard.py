"""Reply cleaning (20+ messy formats), money parsing, and the pre-send guard."""
from datetime import date

import pytest

from app.cleaning import clean_reply, redact
from app.guard import GuardContext, OutgoingEmail, check
from app.models import InvitationState
from app.money import amounts_in_outgoing, find_amounts, find_ranges, inr
from app.templates import render_creator, render_escalation, render_rejection, render_summary

CLEAN = [
    ("Yes!\n\nOn Mon, 1 Dec 2026 at 09:00, Glowleaf <p@g.in> wrote:\n> Fee ₹10,000", "Yes!"),
    ("Yes!\n\nOn Mon, 1 Dec 2026 at 09:00 Glowleaf Partnerships\n<p@g.in> wrote:\n> Fee", "Yes!"),
    ("12k\n> > quoted twice\n> quoted", "12k"),
    ("ok\n\n-----Original Message-----\nFrom: x\nSent: y\nFee 10000", "ok"),
    ("ok\n\n________________________________\nFrom: Glowleaf\nSent: Monday", "ok"),
    ("ok\nFrom: Glowleaf Partnerships <p@g.in>\nSent: Monday\nSubject: [INV-001]", "ok"),
    ("Happy to.\n\nSent from my iPhone", "Happy to."),
    ("Happy to.\n\nGet Outlook for Android", "Happy to."),
    ("Sure\n\nSent from Mail for Windows", "Sure"),
    ("Yes\n-- \nRiya | 50k followers", "Yes"),
    ("Yes\n--\nRiya", "Yes"),
    ("Yes\n\nDISCLAIMER: This email is confidential and intended only for", "Yes"),
    ("Yes\n\nThis email and any attachments are confidential.", "Yes"),
    ("<html><body><p>Yes, 12k</p><img src='https://t.co/pixel.gif' width=1></body></html>", "Yes, 12k"),
    ("<div>Sounds good</div><div class=\"gmail_quote\">On Mon wrote: blah</div>", "Sounds good"),
    ("<p>Sure</p><blockquote>Fee ₹10,000</blockquote>", "Sure"),
    ("<div>yes</div><div id=\"divRplyFwdMsg\">From: Glowleaf</div>", "yes"),
    ("Yes &amp; thanks!", "Yes & thanks!"),
    ("Line one\r\nLine two\r\n", "Line one\nLine two"),
    ("   lots    of   spaces   ", "lots of spaces"),
    ("Ok\n\n---------- Forwarded message ---------\nFrom: someone", "Ok"),
    ("Oui\n\nLe lun. 1 déc. 2026, Glowleaf a écrit :\n> Fee", "Oui"),
    ("", ""),
]


@pytest.mark.parametrize("raw,want", CLEAN)
def test_cleaner(raw, want):
    assert clean_reply(raw) == want


def test_cleaner_caps_length():
    assert len(clean_reply("word " * 5000)) <= 6000


def test_redaction():
    t = redact("call +91 98765 43210 / 9876543210 or riya@x.com, https://ig.com/riya fee 12000 and 1,00,000")
    assert "98765" not in t and "riya@x.com" not in t and "ig.com" not in t
    assert "12000" in t and "1,00,000" in t


@pytest.mark.parametrize("text,vals", [
    ("I'd do it for 12k", [12000]), ("₹14,001", [14001]), ("Rs. 12000/-", [12000]), ("1.2 lakh", [120000]),
    ("twelve thousand", [12000]), ("12 hazaar", [12000]), ("I charge 8000", [8000]),
    ("300k followers", []), ("50k views on my last reel", []), ("1 Reel and 2 Stories", []),
    ("post by 2026-12-15", []), ("15 Dec 2026", []), ("INV-001 C001", []), ("3 months", []), ("Dec 15", []),
])
def test_find_amounts(text, vals):
    assert [a.value for a in find_amounts(text)] == vals


def test_ranges_and_currency():
    assert find_ranges("10–15k depending on edits")[0][:2] == (10000, 15000)
    assert find_ranges("between 10k and 15k")[0][:2] == (10000, 15000)
    assert find_amounts("$150 per reel")[0].currency == "USD"


def test_inr_indian_grouping():
    assert (inr(12000), inr(150000), inr(10000000)) == ("₹12,000", "₹1,50,000", "₹1,00,00,000")


# ------------------------------------------------------------------ guard
def st(**kw):
    base = dict(run_id="r", invite_id="INV-001", seq=0, creator_id="C001", creator_name="Riya Kapoor",
                creator_email="riya@example.com", campaign="Glow Serum Launch", deliverables="1 Reel and 2 Stories",
                post_deadline=date(2026, 12, 15), manager_email="m@example.com", standard_fee=10000, max_fee=14000,
                status="AWAITING_REPLY", current_offer=10000)
    base.update(kw)
    return InvitationState(**base)


def mail(template="invite", amount=10000, s=None, body=None, subject=None, to=None):
    s = s or st()
    r = render_creator(template, s, amount, "deadline")
    return OutgoingEmail("creator", template, to or s.creator_email, subject or r.subject, body or r.body, amount, s.invite_id)


def ctx(s=None, **kw):
    return GuardContext(run_status=kw.pop("run_status", "RUNNING"), pause_all_sends=kw.pop("pause", False),
                        suppressed=kw.pop("suppressed", False), state=s or st(), **kw)


@pytest.mark.parametrize("template,amount", [("invite", 10000), ("reminder", 10000), ("confirm", 12000),
                                             ("counter_at_max", 14000), ("clarification", 10000), ("brief_answer", 10000),
                                             ("polite_final_no", None), ("decline_ack", None), ("unclear_close", None),
                                             ("escalation_holding_note", None)])
def test_every_template_passes_the_guard(template, amount):
    assert check(mail(template, amount), ctx()) is None


def test_guard_blocks():
    assert "above max_fee" in check(mail("confirm", 15000), ctx())
    assert "do not equal" in check(mail("confirm", 12000, body="Confirmed: ₹13,000"), ctx())
    assert "do not equal" in check(mail("invite", 10000, body="Fee ₹10,000 or up to ₹14,000"), ctx())
    assert "must not contain any amount" in check(mail("escalation_holding_note", None, body="Hi\n\nWe can do ₹12,000"), ctx())
    assert "commitment language" in check(mail("escalation_holding_note", None,
                                               body="Hi,\n\nWe agree to the exclusivity."), ctx())
    assert "commitment language" in check(mail("escalation_holding_note", None,
                                               body="Hi,\n\nUnfortunately we cannot offer that."), ctx())
    assert "subject must start" in check(mail(subject="Glow Serum Launch"), ctx())
    assert "subject must start" in check(mail(subject="[INV-002] Glow"), ctx())
    assert "suppression" in check(mail(), ctx(suppressed=True))
    assert "creator email on file" in check(mail(to="new.address@example.com"), ctx())
    assert "PAUSE_ALL_SENDS" in check(mail(), ctx(pause=True))
    assert "REJECTED" in check(mail(), ctx(run_status="REJECTED"))
    final = st(status="DECLINED", is_final=True)
    assert "is final" in check(mail("reminder", 10000, s=final), ctx(final))
    assert check(mail("decline_ack", None, s=final), ctx(final)) is None
    assert "cap" in check(mail(), ctx(run_email_count=300, max_emails_per_run=300))


def test_manager_subjects_are_exact():
    s = st()
    assert render_escalation(s, "off_brief", "x", "y", "").subject == "ESCALATION [INV-001]"
    assert render_summary([s]).subject == "Creator outreach summary"
    assert render_rejection(["a", "b"], "f.xlsx").subject == "Roster upload rejected: 2 problems found"
    bad = OutgoingEmail("manager", "escalation", "m@example.com", "Escalation for INV-001", "x")
    assert "approved format" in check(bad, ctx())


def test_escalation_email_tells_the_manager_everything():
    s = st(creator_asked_fee=12000, counter_used=False)
    r = render_escalation(s, "off_brief", "creator asked for exclusivity", "Yes but 3 months exclusivity", "  - invite")
    for needle in ["Riya Kapoor", "C001", "Glow Serum Launch", "> Yes but 3 months exclusivity", "₹10,000", "₹14,000",
                   "₹12,000", "Counter-offer used: no", "neither agreed nor refused", "Options"]:
        assert needle in r.body, needle


def test_counter_email_ignores_audience_and_competitor_claims():
    body = render_creator("counter_at_max", st(), 14000).body
    assert "follower" not in body.lower() and "nykaa" not in body.lower() and "₹14,000" in body
