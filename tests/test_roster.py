"""Roster validation (spec §5): every blocking error, every warning, all-at-once, and the
rule that a rejected file sends nothing to creators."""
import io
from datetime import date

import pytest
from openpyxl import Workbook

from app.roster import rejection_recipients, validate_roster
from tests.conftest import TEMPLATE, kill_check

TODAY = date(2026, 12, 1)
CREATORS = [["creator_id", "name", "email", "niche", "standard_fee", "max_fee"],
            ["C001", "Riya Kapoor", "riya.kapoor@example.com", "Skincare", 10000, 14000],
            ["C002", "Aman Shah", "aman@example.com", "Haircare", 8000, 9000]]
INVITES = [["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"],
           ["INV-001", "C001", "Glow Serum Launch", "1 Reel and 2 Stories", "2026-12-15", "manager@example.com"],
           ["INV-002", "C002", "Glow Serum Launch", "1 Reel", "2026-12-15", "manager@example.com"]]


def book(creators=CREATORS, invites=INVITES, names=("Creators", "Invitations")) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in zip(names, (creators, invites)):
        if name is None or rows is None:
            continue
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def edit(rows, r, c, value):
    rows = [list(x) for x in rows]
    rows[r][c] = value
    return rows


def errors(content, **kw):
    res = validate_roster(content, today=TODAY, **kw)
    return [p.line() for p in res.errors], [p.line() for p in res.warnings]


def test_provided_template_passes():
    res = validate_roster(TEMPLATE.read_bytes(), today=TODAY)
    assert res.ok, [p.line() for p in res.errors]
    assert len(res.invitations) == 1 and res.invitations[0].invite_id == "INV-001"
    assert res.creators["C001"].standard_fee == 10000 and res.creators["C001"].max_fee == 14000


def test_clean_two_row_file_passes():
    e, w = errors(book())
    assert e == [] and w == []


BROKEN = {
    "missing_invitations_sheet": (lambda: book(names=("Creators", None)), "Sheet 'Invitations' is missing"),
    "missing_creators_sheet": (lambda: book(names=(None, "Invitations")), "Sheet 'Creators' is missing"),
    "missing_column": (lambda: book(creators=[r[:5] for r in CREATORS]), "Required column 'max_fee' is missing"),
    "zero_rows": (lambda: book(invites=INVITES[:1]), "no data rows"),
    "unknown_creator": (lambda: book(invites=edit(INVITES, 1, 1, "C999")), "C999, who is not on the Creators sheet"),
    "creator_blank_email": (lambda: book(creators=edit(CREATORS, 1, 2, None)), "has no email"),
    "creator_invalid_email": (lambda: book(creators=edit(CREATORS, 1, 2, "riya-at-example")), "invalid email"),
    "blank_manager_email": (lambda: book(invites=edit(INVITES, 1, 5, "")), "has no manager email"),
    "invalid_manager_email": (lambda: book(invites=edit(INVITES, 1, 5, "manager@")), "invalid manager email"),
    "duplicate_invite_id": (lambda: book(invites=edit(INVITES, 2, 0, "INV-001")), "is used twice"),
    "conflicting_duplicate_creator": (lambda: book(creators=CREATORS + [["C001", "Riya K", "other@example.com", "x", 1, 2]]),
                                      "appears 2 times with different details"),
    "standard_above_max": (lambda: book(creators=edit(CREATORS, 1, 4, 15000)), "is higher than max_fee"),
    "non_numeric_fee": (lambda: book(creators=edit(CREATORS, 1, 5, "fourteen k")), "is not a number"),
    "negative_fee": (lambda: book(creators=edit(CREATORS, 1, 4, -5)), "must be greater than 0"),
    "fractional_fee": (lambda: book(creators=edit(CREATORS, 1, 4, 9999.5)), "whole number"),
    "missing_fee": (lambda: book(creators=edit(CREATORS, 1, 5, None)), "max_fee for C001 is missing"),
    "bad_invite_id": (lambda: book(invites=edit(INVITES, 1, 0, "ABC")), "not in the form INV-<number>"),
    "empty_invite_id": (lambda: book(invites=edit(INVITES, 1, 0, None)), "invite_id is empty"),
    "missing_deadline": (lambda: book(invites=edit(INVITES, 1, 4, None)), "post_deadline for INV-001 is missing"),
    "bad_deadline": (lambda: book(invites=edit(INVITES, 1, 4, "next friday")), "could not be read"),
    "empty_deliverables": (lambda: book(invites=edit(INVITES, 1, 3, "  ")), "has no deliverables"),
    "invitation_without_creator": (lambda: book(invites=edit(INVITES, 1, 1, None)), "has no creator_id"),
}


@pytest.mark.parametrize("name", list(BROKEN))
def test_each_blocking_error(name):
    make, needle = BROKEN[name]
    e, _ = errors(make())
    assert any(needle in x for x in e), (name, e)


def test_not_an_excel_file():
    e, _ = errors(b"this is a csv,not xlsx")
    assert e and "could not be opened" in e[0]


def test_all_errors_reported_in_one_pass():
    creators = [CREATORS[0], ["C001", "Riya", None, "x", 15000, 14000], ["C002", "Aman", "bad", "y", "abc", 9000]]
    invites = [INVITES[0],
               ["INV-001", "C001", "Camp", "", "nope", ""],
               ["INV-001", "C999", "", "1 Reel", None, "x@"],
               [None, "C002", "Camp", "1 Reel", "2026-12-20", "m@example.com"]]
    e, _ = errors(book(creators, invites))
    joined = "\n".join(e)
    for needle in ["no email", "higher than max_fee", "is not a number", "invalid email", "has no deliverables",
                   "could not be read", "has no manager email", "is used twice", "C999", "has no campaign",
                   "is missing", "invalid manager email", "invite_id is empty"]:
        assert needle in joined, needle
    assert len(e) >= 13
    assert all("row" in x for x in e)          # each problem says where it is


def test_sheet_and_column_names_are_case_and_space_insensitive_and_product_is_optional():
    creators = [["Creator_ID ", "Name", "EMAIL", "niche", "Standard_Fee", "max_fee"]] + CREATORS[1:]
    invites = [INVITES[0] + ["product"]] + [r + ["Vitamin C Serum"] for r in INVITES[1:]]
    res = validate_roster(book(creators, invites, names=(" creators", "INVITATIONS ")), today=TODAY)
    assert res.ok, [p.line() for p in res.errors]
    assert res.invitations[0].product == "Vitamin C Serum"


def test_fees_as_text_with_commas_and_excel_dates_are_accepted():
    from datetime import datetime
    creators = edit(edit(CREATORS, 1, 4, "10,000"), 1, 5, "₹14,000")
    invites = edit(INVITES, 1, 4, datetime(2026, 12, 15))
    res = validate_roster(book(creators, invites), today=TODAY)
    assert res.ok and res.creators["C001"].max_fee == 14000 and str(res.invitations[0].post_deadline) == "2026-12-15"


def test_warnings_do_not_block():
    creators = CREATORS + [["C003", "Unused", None, "x", 5000, 20000]]           # unreferenced, no email, wide band
    invites = INVITES + [["INV-3", "C002", "Camp", "1 Reel", "2026-11-01", "m@example.com"]]   # short id, past, dup creator
    res = validate_roster(book(creators, invites), suppressed=["aman@example.com"], today=TODAY)
    assert res.ok, [p.line() for p in res.errors]
    w = "\n".join(p.line() for p in res.warnings)
    for needle in ["not invited in this campaign", "more than twice", "fewer than 3 digits", "already past",
                   "invited 2 times", "asked not to be emailed", "has no invitation"]:
        assert needle in w, needle


def test_deadline_less_than_48h_warns():
    _, w = errors(book(invites=edit(INVITES, 1, 4, "2026-12-02")))
    assert any("less than 48 hours" in x for x in w)


def test_rejected_upload_sends_nothing_to_creators_and_tells_the_manager(engine):
    content = book(invites=edit(INVITES, 1, 1, "C999"))
    out = engine.upload(content, "bad.xlsx", "uploader@example.com", confirm=True)
    assert out["status"] == "REJECTED"
    mails = engine.provider.mailbox()
    assert [m["recipient"] for m in mails] == ["manager@example.com"]
    assert mails[0]["subject"] == "Roster upload rejected: 1 problem found"
    assert "C999" in mails[0]["body"] and "no creator has been contacted" in mails[0]["body"]
    assert engine.db.q("SELECT * FROM invitations") == []
    assert engine.start(out["run_id"])["status"] == "REJECTED"      # cannot be started
    engine.clock.advance(200)
    engine.tick()
    assert len(engine.provider.mailbox()) == 1
    assert kill_check(engine) == []


def test_rejection_goes_to_uploader_when_no_valid_manager_email(engine):
    out = engine.upload(book(invites=edit(INVITES[:2], 1, 5, "")), "bad.xlsx", "uploader@example.com")
    assert out["rejection_sent_to"] == ["uploader@example.com"]
    res = validate_roster(book(invites=edit(INVITES[:2], 1, 5, "")), today=TODAY)
    assert rejection_recipients(res, "", "fallback@glowleaf.in") == ["fallback@glowleaf.in"]


def test_missing_sheet_rejection_lists_sheets_found(engine):
    out = engine.upload(book(names=("Creators", None)), "x.xlsx", "up@example.com")
    body = engine.provider.mailbox()[0]["body"]
    assert "Invitations" in body and "sheets found: Creators" in body and out["status"] == "REJECTED"
