"""Pre-send guard (spec §9.4): the automatic brake. Every email passes this or is blocked.

Knight Capital lesson: machines act at machine speed, so the brake has to be automatic.
A block is logged and leads to an escalation; it is never silently dropped.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from .money import amounts_in_outgoing
from .models import InvitationState

CREATOR_SUBJECT_RE = re.compile(r"^\[INV-\d+\] ")
MANAGER_SUBJECTS = [
    re.compile(r"^ESCALATION \[INV-\d+\]$"),
    re.compile(r"^Creator outreach summary$"),
    re.compile(r"^Roster upload rejected: \d+ problems? found$"),
    re.compile(r"^Roster check: \d+ problems? found$"),
    re.compile(r"^\[INV-\d+\] Late reply after summary$"),
    re.compile(r"^Creator outreach paused: action needed \(run [\w-]+\)$"),
]
# templates that CREATE the final state are allowed on an invite that is (now) final
FINALISING_TEMPLATES = {"confirm", "decline_ack", "polite_final_no", "unclear_close", "escalation_holding_note"}
NO_AMOUNT_TEMPLATES = {"escalation_holding_note", "decline_ack", "polite_final_no", "unclear_close"}
# a holding note must neither agree nor refuse (K4)
COMMITMENT_WORDS = re.compile(
    r"\b(agree[ds]?|agreed|accept(ed|s)?|approved?|yes|deal|confirm(ed)?|we can('t| ?not)|cannot|can'?t|"
    r"not possible|unable|declin\w*|refuse\w*|unfortunately|no exclusivity|no usage|exclusiv\w*|usage rights?|ads?)\b",
    re.IGNORECASE,
)


@dataclass
class OutgoingEmail:
    kind: str                     # creator | manager
    template: str
    to: str
    subject: str
    body: str
    approved_amount: Optional[int] = None
    invite_id: Optional[str] = None


@dataclass
class GuardContext:
    run_status: str
    pause_all_sends: bool
    suppressed: bool
    state: Optional[InvitationState] = None
    run_email_count: int = 0
    max_emails_per_run: int = 300
    max_outbound_per_invite: int = 5


def check(email: OutgoingEmail, ctx: GuardContext) -> Optional[str]:
    """Return None if the email may go out, else the reason it is blocked."""
    if email.kind == "manager":
        if not any(rx.match(email.subject) for rx in MANAGER_SUBJECTS):
            return f"manager subject not in an approved format: {email.subject!r}"
        if ctx.run_email_count >= ctx.max_emails_per_run:
            return "per-run email cap reached"
        return None

    s = ctx.state
    if s is None:
        return "creator email without invitation state"
    if ctx.pause_all_sends:
        return "PAUSE_ALL_SENDS is on"
    if ctx.run_status in ("REJECTED", "PAUSED", "PREFLIGHT"):
        return f"run is {ctx.run_status}; no creator emails"
    if ctx.suppressed or s.opted_out:
        return "recipient asked not to be emailed (suppression list)"
    if email.to.strip().lower() != s.creator_email.strip().lower():
        return "creator emails may only go to the creator email on file"
    if s.is_final and email.template not in FINALISING_TEMPLATES:
        return f"invitation is final ({s.status}); only the closing email may be sent"
    if not CREATOR_SUBJECT_RE.match(email.subject) or not email.subject.startswith(f"[{s.invite_id}] "):
        return f"creator subject must start with [{s.invite_id}]"
    amounts = amounts_in_outgoing(email.subject + "\n" + email.body)
    if email.template in NO_AMOUNT_TEMPLATES:
        if amounts:
            return f"{email.template} must not contain any amount, found {amounts}"
    else:
        if email.approved_amount is None:
            return "no code-approved amount for a template that states a fee"
        if email.approved_amount > s.max_fee:
            return f"approved amount {email.approved_amount} is above max_fee"
        wrong = [a for a in amounts if a != email.approved_amount]
        if wrong or not amounts:
            return f"amounts in email {amounts} do not equal the approved amount {email.approved_amount}"
    if email.template == "escalation_holding_note":
        body_only = email.body.split("\n\n", 1)[-1]
        m = COMMITMENT_WORDS.search(body_only)
        if m:
            return f"holding note contains commitment language: {m.group(0)!r}"
    if ctx.run_email_count >= ctx.max_emails_per_run:
        return "per-run email cap reached"
    return None
