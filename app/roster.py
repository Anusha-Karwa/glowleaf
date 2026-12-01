"""Roster validation: all-or-nothing, before any send (spec §5).

Collects EVERY problem in one pass so the manager can fix the file in one go. Any blocking
error means the run is rejected: zero creator emails, no invitation threads.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

from openpyxl import load_workbook

from .models import Problem

CREATOR_COLS = ["creator_id", "name", "email", "niche", "standard_fee", "max_fee"]
INVITE_COLS = ["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"]
OPTIONAL_INVITE_COLS = ["product"]
# Optional test data: what each creator will reply with when creators are simulated. It is read by the
# creator simulator only; the negotiating side never sees it (it only sees the creators' emails).
DEMAND_COLS = ["creator_demand", "demand", "creator_ask", "creator_asks", "asked_fee", "ask_fee", "expected_fee",
               "desired_fee", "demand_fee", "fee_demand", "creator_fee_demand", "quoted_fee", "quote", "creator_quote",
               "creator_reply", "reply", "creator_response", "response"]


def _demand(r: dict) -> Optional[str]:
    for k in DEMAND_COLS:
        if k in r and r[k] is not None and _text(r[k]) != "":
            return _text(r[k])
    for k in DEMAND_COLS:
        if k in r:
            return ""          # the column exists but is empty for this row: the creator never replies
    return None
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
INVITE_ID_RE = re.compile(r"^INV-\d+$")
INVITE_ID_PREFERRED_RE = re.compile(r"^INV-\d{3,}$")
DATE_FORMATS = ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%b %d %Y",
                "%B %d %Y", "%Y/%m/%d", "%d-%b-%Y"]


@dataclass
class CreatorRow:
    row: int
    creator_id: str
    name: str
    email: str
    niche: Optional[str]
    standard_fee: Optional[int]
    max_fee: Optional[int]
    demand: Optional[str] = None



@dataclass
class InviteRow:
    row: int
    seq: int
    invite_id: str
    creator_id: str
    campaign: str
    product: Optional[str]
    deliverables: str
    post_deadline: Optional[date]
    manager_email: str
    demand: Optional[str] = None


@dataclass
class RosterResult:
    errors: list[Problem] = field(default_factory=list)
    warnings: list[Problem] = field(default_factory=list)
    creators: dict[str, CreatorRow] = field(default_factory=dict)
    invitations: list[InviteRow] = field(default_factory=list)
    sheets_found: list[str] = field(default_factory=list)
    _creator_rows: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def demand_for(self, inv: "InviteRow") -> Optional[str]:
        """The creator's demand for this invitation: the Invitations sheet wins over the Creators sheet."""
        if inv.demand is not None:
            return inv.demand
        cr = self.creators.get(inv.creator_id)
        return cr.demand if cr else None

    @property
    def has_demands(self) -> bool:
        return any(self.demand_for(i) is not None for i in self.invitations)

    def valid_manager_emails(self) -> list[str]:
        seen: list[str] = []
        for inv in self.invitations:
            e = inv.manager_email.strip().lower()
            if EMAIL_RE.match(e) and e not in seen:
                seen.append(e)
        return seen

    # ---------------------------------------------------------------- partial launch
    def affected_invites(self) -> tuple[dict[str, list[str]], list[str]]:
        """Map each blocking problem to the invitations it affects.

        Returns (skipped: invite label -> problem texts, file_level: problem texts that affect the
        whole file, such as a missing sheet or column, so no partial launch is possible)."""
        by_row = {inv.row: inv for inv in self.invitations}
        creator_at_row = {c.row: c.creator_id for rows in self._creator_rows.values() for c in rows}
        invites_of: dict[str, list[str]] = {}
        for inv in self.invitations:
            invites_of.setdefault(inv.creator_id, []).append(inv.invite_id or f"row {inv.row}")
        skipped: dict[str, list[str]] = {}
        file_level: list[str] = []
        for p in self.errors:
            if p.sheet == "Invitations" and p.row and p.row in by_row:
                inv = by_row[p.row]
                skipped.setdefault(inv.invite_id or f"row {inv.row}", []).append(p.line())
            elif p.sheet == "Creators" and p.row and p.row in creator_at_row:
                for label in invites_of.get(creator_at_row[p.row], []):
                    skipped.setdefault(label, []).append(p.line())
            else:
                file_level.append(p.line())
        # a duplicate invite_id makes both rows ambiguous: skip every row with that ID
        for label in list(skipped):
            for inv in self.invitations:
                if inv.invite_id == label:
                    skipped.setdefault(label, [])
        return skipped, file_level

    def partial_plan(self) -> dict:
        skipped, file_level = self.affected_invites()
        clean = [inv for inv in self.invitations if (inv.invite_id or f"row {inv.row}") not in skipped]
        possible = bool(self.errors) and not file_level and bool(clean)
        why_not = None
        if file_level:
            why_not = "Some problems affect the whole file (for example a missing sheet or column), so it can't be used as it is."
        elif not clean:
            why_not = "Every invitation in the file has a problem."
        return {"possible": possible, "clean": [i.invite_id for i in clean], "skipped": skipped, "why_not": why_not}

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "errors": [p.model_dump() | {"text": p.line()} for p in self.errors],
            "warnings": [p.model_dump() | {"text": p.line()} for p in self.warnings],
            "sheets_found": self.sheets_found,
            "partial": self.partial_plan() if self.errors else None,
        }


def _norm(s: Any) -> str:
    return re.sub(r"\s+", "_", str(s).strip().casefold()) if s is not None else ""


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _parse_fee(v: Any) -> tuple[Optional[int], Optional[str]]:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None, "is missing"
    if isinstance(v, bool):
        return None, "is not a number"
    if isinstance(v, (int, float)):
        val = float(v)
    else:
        s = str(v).strip().replace(",", "").replace("₹", "").replace("INR", "").replace("Rs.", "").replace("Rs", "").strip()
        try:
            val = float(s)
        except ValueError:
            return None, f"is not a number ('{v}')"
    if not val.is_integer():
        return None, f"must be a whole number of rupees ('{v}')"
    if val <= 0:
        return None, f"must be greater than 0 ('{v}')"
    return int(val), None


def _parse_date(v: Any) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    if not s:
        return None
    s = s.split("T")[0].split(" 00:00")[0]
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _read_sheet(ws) -> tuple[list[str], list[tuple[int, dict]]]:
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return [], []
    header = [_norm(h) for h in rows[0]]
    data = []
    for i, r in enumerate(rows[1:], start=2):
        if r is None or all(c is None or (isinstance(c, str) and not c.strip()) for c in r):
            continue  # skip fully blank rows
        data.append((i, {header[j]: r[j] for j in range(min(len(header), len(r))) if header[j]}))
    return header, data


def validate_roster(
    content: bytes,
    suppressed: Iterable[str] = (),
    today: Optional[date] = None,
) -> RosterResult:
    res = RosterResult()
    today = today or date.today()
    suppressed = {s.lower() for s in suppressed}

    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # not an xlsx at all
        res.errors.append(Problem(severity="error", message=f"The file could not be opened as an Excel workbook ({type(exc).__name__})",
                                  fix="Upload the .xlsx roster built from the Glowleaf template."))
        return res

    res.sheets_found = list(wb.sheetnames)
    by_norm = {_norm(n): n for n in wb.sheetnames}
    sheets = {}
    for wanted in ("Creators", "Invitations"):
        actual = by_norm.get(_norm(wanted))
        if actual is None:
            res.errors.append(Problem(
                severity="error", sheet=wanted,
                message=f"Sheet '{wanted}' is missing (sheets found: {', '.join(wb.sheetnames) or 'none'})",
                fix=f"Add a sheet named '{wanted}' with the template's columns."))
        else:
            sheets[wanted] = wb[actual]

    parsed: dict[str, list[tuple[int, dict]]] = {}
    for name, cols in (("Creators", CREATOR_COLS), ("Invitations", INVITE_COLS)):
        if name not in sheets:
            continue
        header, data = _read_sheet(sheets[name])
        missing = [c for c in cols if c not in header]
        for c in missing:
            res.errors.append(Problem(severity="error", sheet=name, row=1, column=c,
                                      message=f"Required column '{c}' is missing",
                                      fix=f"Add a '{c}' column header in row 1."))
        if not data:
            res.errors.append(Problem(severity="error", sheet=name,
                                      message="The sheet has no data rows",
                                      fix=f"Add at least one row under the header in '{name}'."))
        if not missing:
            parsed[name] = data

    # ---- Creators
    creator_rows: dict[str, list[CreatorRow]] = {}
    for rownum, r in parsed.get("Creators", []):
        cid = _text(r.get("creator_id"))
        std, std_err = _parse_fee(r.get("standard_fee"))
        mx, mx_err = _parse_fee(r.get("max_fee"))
        cr = CreatorRow(rownum, cid, _text(r.get("name")), _text(r.get("email")).lower(),
                        _text(r.get("niche")) or None, std, mx, _demand(r))
        if not cid:
            res.errors.append(Problem(severity="error", sheet="Creators", row=rownum, column="creator_id",
                                      message="creator_id is empty", fix="Give every creator an ID like C001."))
            continue
        creator_rows.setdefault(cid, []).append(cr)
        cr._std_err, cr._mx_err = std_err, mx_err  # type: ignore[attr-defined]

    res._creator_rows = creator_rows
    referenced = {_text(r.get("creator_id")) for _, r in parsed.get("Invitations", [])}
    for cid, rows in creator_rows.items():
        first = rows[0]
        if len(rows) > 1:
            sig = {(c.name, c.email, c.standard_fee, c.max_fee) for c in rows}
            if len(sig) > 1:
                res.errors.append(Problem(
                    severity="error", sheet="Creators", row=rows[1].row, column="creator_id",
                    message=f"creator_id {cid} appears {len(rows)} times with different details (rows {', '.join(str(c.row) for c in rows)})",
                    fix="Keep one row per creator."))
            else:
                res.warnings.append(Problem(severity="warning", sheet="Creators", row=rows[1].row, column="creator_id",
                                            message=f"creator_id {cid} is listed twice with identical details; the duplicate is ignored"))
        c = first
        is_ref = cid in referenced
        for col, err in (("standard_fee", c._std_err), ("max_fee", c._mx_err)):  # type: ignore[attr-defined]
            if err:
                res.errors.append(Problem(severity="error", sheet="Creators", row=c.row, column=col,
                                          message=f"{col} for {cid} {err}",
                                          fix=f"Enter {col} as a whole number of rupees, e.g. 10000."))
        if c.standard_fee and c.max_fee and c.standard_fee > c.max_fee:
            res.errors.append(Problem(severity="error", sheet="Creators", row=c.row, column="standard_fee",
                                      message=f"standard_fee ({c.standard_fee}) is higher than max_fee ({c.max_fee}) for {cid}",
                                      fix="The standard fee must be at or below the approved maximum."))
        if c.standard_fee and c.max_fee and c.max_fee > 2 * c.standard_fee:
            res.warnings.append(Problem(severity="warning", sheet="Creators", row=c.row, column="max_fee",
                                        message=f"max_fee for {cid} is more than twice the standard fee ({c.standard_fee} → {c.max_fee}); please double-check"))
        email_ok = bool(c.email) and bool(EMAIL_RE.match(c.email))
        if not email_ok:
            msg = f"Creator {cid} ({c.name or 'no name'}) has {'no email' if not c.email else f'an invalid email ({c.email})'}"
            if is_ref:
                res.errors.append(Problem(severity="error", sheet="Creators", row=c.row, column="email",
                                          message=msg, fix="Add a valid email address for this creator."))
            else:
                res.warnings.append(Problem(severity="warning", sheet="Creators", row=c.row, column="email",
                                            message=msg + " (not invited in this campaign, so this does not block the upload)"))
        if not c.name:
            res.warnings.append(Problem(severity="warning", sheet="Creators", row=c.row, column="name",
                                        message=f"Creator {cid} has no name; emails will greet them as 'there'"))
        if is_ref and c.email in suppressed:
            res.warnings.append(Problem(severity="warning", sheet="Creators", row=c.row, column="email",
                                        message=f"Creator {cid} asked not to be emailed again; they will not be contacted and will show as DECLINED"))
        if not is_ref:
            res.warnings.append(Problem(severity="warning", sheet="Creators", row=c.row,
                                        message=f"Creator {cid} has no invitation in this file"))
        res.creators[cid] = c

    # ---- Invitations
    seen_ids: dict[str, int] = {}
    creator_invites: dict[str, list[str]] = {}
    for seq, (rownum, r) in enumerate(parsed.get("Invitations", [])):
        inv = InviteRow(
            row=rownum, seq=seq, invite_id=_text(r.get("invite_id")), creator_id=_text(r.get("creator_id")),
            campaign=_text(r.get("campaign")), product=_text(r.get("product")) or None,
            deliverables=_text(r.get("deliverables")), post_deadline=_parse_date(r.get("post_deadline")),
            manager_email=_text(r.get("manager_email")).lower(), demand=_demand(r),
        )
        label = inv.invite_id or f"row {rownum}"
        if not inv.invite_id:
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="invite_id",
                                      message="invite_id is empty", fix="Give every invitation an ID like INV-001."))
        elif inv.invite_id in seen_ids:
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="invite_id",
                                      message=f"invite_id {inv.invite_id} is used twice (rows {seen_ids[inv.invite_id]} and {rownum})",
                                      fix="Every invitation needs its own ID."))
        elif not INVITE_ID_RE.match(inv.invite_id):
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="invite_id",
                                      message=f"invite_id '{inv.invite_id}' is not in the form INV-<number>",
                                      fix="Use IDs like INV-001; email subjects and the summary depend on it."))
        elif not INVITE_ID_PREFERRED_RE.match(inv.invite_id):
            res.warnings.append(Problem(severity="warning", sheet="Invitations", row=rownum, column="invite_id",
                                        message=f"invite_id '{inv.invite_id}' has fewer than 3 digits; it is accepted"))
        if inv.invite_id:
            seen_ids.setdefault(inv.invite_id, rownum)
        if not inv.creator_id:
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="creator_id",
                                      message=f"Invitation {label} has no creator_id", fix="Add the creator's ID from the Creators sheet."))
        elif inv.creator_id not in creator_rows and "Creators" in parsed:
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="creator_id",
                                      message=f"Invitation {label} is for creator {inv.creator_id}, who is not on the Creators sheet",
                                      fix=f"Add {inv.creator_id} to the Creators sheet or correct the ID."))
        else:
            creator_invites.setdefault(inv.creator_id, []).append(label)
        if not inv.manager_email:
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="manager_email",
                                      message=f"Invitation {label} has no manager email",
                                      fix="Add the email of the brand manager to report to."))
        elif not EMAIL_RE.match(inv.manager_email):
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="manager_email",
                                      message=f"Invitation {label} has an invalid manager email ({inv.manager_email})",
                                      fix="Correct the manager's email address."))
        if not inv.campaign:
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="campaign",
                                      message=f"Invitation {label} has no campaign", fix="Add the campaign / product name."))
        if not inv.deliverables:
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="deliverables",
                                      message=f"Invitation {label} has no deliverables (this is the brief)",
                                      fix="Describe what the creator must post, e.g. '1 Reel and 2 Stories'."))
        raw_deadline = r.get("post_deadline")
        if inv.post_deadline is None:
            what = "is missing" if raw_deadline in (None, "") else f"could not be read ('{raw_deadline}')"
            res.errors.append(Problem(severity="error", sheet="Invitations", row=rownum, column="post_deadline",
                                      message=f"post_deadline for {label} {what}",
                                      fix="Use a date like 2026-12-15."))
        else:
            if inv.post_deadline < today:
                res.warnings.append(Problem(severity="warning", sheet="Invitations", row=rownum, column="post_deadline",
                                            message=f"post_deadline for {label} ({inv.post_deadline}) is already past"))
            elif inv.post_deadline < today + timedelta(days=2):
                res.warnings.append(Problem(severity="warning", sheet="Invitations", row=rownum, column="post_deadline",
                                            message=f"post_deadline for {label} ({inv.post_deadline}) is less than 48 hours away"))
        res.invitations.append(inv)

    for cid, labels in creator_invites.items():
        if len(labels) > 1:
            res.warnings.append(Problem(severity="warning", sheet="Invitations",
                                        message=f"Creator {cid} is invited {len(labels)} times ({', '.join(labels)}); each gets its own thread"))
    return res


def rejection_recipients(res: RosterResult, uploader_email: str, fallback: str) -> list[str]:
    """Who hears that the file was rejected: valid managers in the file, else the uploader,
    else the configured fallback."""
    managers = res.valid_manager_emails()
    if managers:
        return managers
    if uploader_email and EMAIL_RE.match(uploader_email.strip().lower()):
        return [uploader_email.strip().lower()]
    return [fallback] if fallback else []
