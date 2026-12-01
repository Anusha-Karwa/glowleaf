"""Deterministic email templates (spec §10). The model writes none of them; every amount is
filled from the invitation state by code. Creator subjects start with [INV-xxx]; the two
manager subjects named in the brief are used verbatim (D5)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from .models import InvitationState
from .money import inr

SIGNATURE = "Warm regards,\nThe Glowleaf Brand Team"
HOLDING_NOTE_BODY = ("Thanks for getting back to us. I've passed your message to our brand manager, "
                     "who will get back to you directly.")


@dataclass
class Rendered:
    subject: str
    body: str


def _d(d: date) -> str:
    return d.strftime("%d %b %Y").lstrip("0")


def _hi(s: InvitationState) -> str:
    first = (s.creator_name or "").split(" ")[0] or "there"
    return f"Hi {first},"


def _brief(s: InvitationState) -> str:
    product = f" ({s.product})" if s.product else ""
    return (f"Campaign: {s.campaign}{product}\n"
            f"Deliverables: {s.deliverables}\n"
            f"Posting deadline: {_d(s.post_deadline)}")


def render_creator(template: str, s: InvitationState, amount: Optional[int], topic: Optional[str] = None) -> Rendered:
    tag = f"[{s.invite_id}]"
    subj = f"{tag} Glowleaf x {s.creator_name or 'you'}: {s.campaign}"
    if template == "invite":
        body = (f"{_hi(s)}\n\nWe'd love to have you on board for Glowleaf's {s.campaign} campaign.\n\n{_brief(s)}\n"
                f"Fee: {inr(amount)}\n\n"
                f"Could you reply with a yes if this works for you? If you usually charge a different fee, just tell us the amount.\n\n{SIGNATURE}")
        return Rendered(subj, body)
    if template == "reminder":
        body = (f"{_hi(s)}\n\nJust a gentle nudge on our collaboration offer for {s.campaign}.\n\n{_brief(s)}\n"
                f"Fee on offer: {inr(amount)}\n\nA quick yes, or your fee, is all we need.\n\n{SIGNATURE}")
        return Rendered(f"{tag} Reminder: {s.campaign}", body)
    if template == "confirm":
        body = (f"{_hi(s)}\n\nWonderful, it's a deal!\n\nConfirmed: {inr(amount)} for {s.deliverables}, "
                f"posting by {_d(s.post_deadline)}.\n\nOur team will share the product, brief notes and posting "
                f"guidelines shortly. If anything above doesn't match your understanding, please reply to this email.\n\n{SIGNATURE}")
        return Rendered(f"{tag} Confirmed: {s.campaign}", body)
    if template == "counter_at_max":
        body = (f"{_hi(s)}\n\nThank you for coming back to us. The best we can do for this campaign is {inr(amount)} "
                f"for {s.deliverables}, posting by {_d(s.post_deadline)}.\n\n"
                f"If that works for you, just reply with a yes and we'll lock it in.\n\n{SIGNATURE}")
        return Rendered(f"{tag} Our best offer: {s.campaign}", body)
    if template == "polite_final_no":
        body = (f"{_hi(s)}\n\nThank you for considering this. Unfortunately we can't go beyond our last offer for this "
                f"campaign, so we'll leave it here this time. We'd genuinely love to work with you on a future "
                f"campaign.\n\n{SIGNATURE}")
        return Rendered(f"{tag} Thank you: {s.campaign}", body)
    if template == "clarification":
        body = (f"{_hi(s)}\n\nThanks for your reply! We just want to be sure we've understood you correctly.\n\n"
                f"Are you happy to do {s.deliverables} for {inr(amount)}, posting by {_d(s.post_deadline)}?\n\n"
                f"Please reply \"Yes at {inr(amount)}\", or tell us the single fee you'd like.\n\n{SIGNATURE}")
        return Rendered(f"{tag} Quick check: {s.campaign}", body)
    if template == "brief_answer":
        answers = {
            "deadline": f"The posting deadline is {_d(s.post_deadline)}.",
            "deliverables": f"The deliverables are: {s.deliverables}.",
            "campaign": f"The campaign is {s.campaign}" + (f", featuring {s.product}." if s.product else "."),
            "product": (f"The product is {s.product}." if s.product else f"The product is the one featured in {s.campaign}."),
        }
        body = (f"{_hi(s)}\n\nGreat question. {answers.get(topic or '', '')}\n\n{_brief(s)}\n"
                f"Fee on offer: {inr(amount)}\n\nCould you let us know if you're in? A yes, or your fee, is all we need.\n\n{SIGNATURE}")
        return Rendered(f"{tag} Re: {s.campaign}", body)
    if template == "escalation_holding_note":
        return Rendered(f"{tag} Re: {s.campaign}", f"{_hi(s)}\n\n{HOLDING_NOTE_BODY}\n\n{SIGNATURE}")
    if template == "decline_ack":
        body = (f"{_hi(s)}\n\nThanks for letting us know, we completely understand. "
                f"We hope to work together on a future campaign.\n\n{SIGNATURE}")
        return Rendered(f"{tag} Thank you: {s.campaign}", body)
    if template == "unclear_close":
        body = (f"{_hi(s)}\n\nThanks for your messages. As we couldn't confirm the details this time, we'll leave this "
                f"campaign here. We'd love to work with you on a future one.\n\n{SIGNATURE}")
        return Rendered(f"{tag} Thank you: {s.campaign}", body)
    raise ValueError(f"unknown creator template {template}")


# ------------------------------------------------------------------ manager-facing
def render_escalation(s: InvitationState, reason: str, detail: str, creator_text: str, thread_excerpt: str) -> Rendered:
    why = {
        "off_brief": "The creator asked for something the brief does not cover. The system has neither agreed nor refused.",
        "interpreter_failure": "The system could not read this reply reliably, so it did not act on it.",
        "sender_mismatch": "A reply came from an address that is not the creator's email on file. The system did not act on it.",
        "unreachable": "The creator's email address could not be reached.",
        "cap_reached": "This thread hit a safety limit on the number of emails or reading attempts.",
        "guard_block": "The safety check blocked an outgoing email for this thread.",
        "system_abort": "The inbox could not be read, so the system stopped before finishing this thread.",
        "system_timeout": "A reply arrived but could not be processed before the deadline.",
        "missing_data": "The roster row for this invitation had missing or invalid data, so the creator was not contacted.",
    }.get(reason, reason)
    options = {
        "off_brief": "- Agree to the request (and the fee), and reply to the creator yourself\n"
                     "- Offer the original brief only\n- Decline the collaboration",
    }.get(reason, "- Reply to the creator directly to agree terms\n- Or let this invitation lapse")
    fee_status = (f"Standard fee: {inr(s.standard_fee)} | Approved max: {inr(s.max_fee)} | "
                  f"Creator asked: {inr(s.creator_asked_fee) if s.creator_asked_fee else '-'} | "
                  f"Last offer from us: {inr(s.current_offer) if s.current_offer else '-'} | "
                  f"Counter-offer used: {'yes' if s.counter_used else 'no'}")
    body = (f"This invitation needs your decision.\n\n"
            f"Invitation: {s.invite_id}\nCreator: {s.creator_name} ({s.creator_id})\nCampaign: {s.campaign}\n"
            f"Brief: {s.deliverables}, posting by {_d(s.post_deadline)}\n\n"
            f"Why it needs you: {why}\nDetail: {detail}\n\n"
            f"The creator wrote:\n{_quote(creator_text) or '  (no message text)'}\n\n"
            f"What the system has sent so far:\n{thread_excerpt or '  (nothing)'}\n\n"
            f"Fee status: {fee_status}\n\n"
            f"Options:\n{options}\n\n"
            f"The system will not contact this creator again about this invitation; it is now yours.")
    return Rendered(f"ESCALATION [{s.invite_id}]", body)


def _quote(text: str) -> str:
    return "\n".join("> " + line for line in (text or "").strip().splitlines())


def summary_lines(states: list[InvitationState]) -> list[str]:
    out = []
    for s in sorted(states, key=lambda x: x.seq):
        fee = str(s.final_fee) if s.status == "CONFIRMED" and s.final_fee is not None else "-"
        out.append(f"{s.invite_id} | {s.status} | {fee}")
    return out


def render_summary(states: list[InvitationState], notes: Optional[list[str]] = None) -> Rendered:
    body = "\n".join(summary_lines(states))
    if notes:
        body += "\n\nNotes:\n" + "\n".join(notes)
    return Rendered("Creator outreach summary", body)


def render_rejection(problems: list[str], filename: str) -> Rendered:
    n = len(problems)
    items = "\n".join(f"{i}. {p}" for i, p in enumerate(problems, 1))
    body = (f"The roster '{filename}' was not processed and no creator has been contacted.\n\n"
            f"Please fix the following and upload it again:\n\n{items}\n")
    return Rendered(f"Roster upload rejected: {n} problem{'s' if n != 1 else ''} found", body)


def render_partial_check(problems: list[str], filename: str, ready: list[str], skipped: list[str]) -> Rendered:
    """The manager is told clearly what's wrong; only complete invitations can be launched."""
    n = len(problems)
    items = "\n".join(f"{i}. {p}" for i, p in enumerate(problems, 1))
    body = (f"The roster '{filename}' has {n} problem{'s' if n != 1 else ''}. No creator has been contacted.\n\n"
            f"These invitations have missing or invalid data and will NOT be contacted: {', '.join(skipped)}.\n"
            f"These {len(ready)} are complete and ready for you to launch from the dashboard: {', '.join(ready)}.\n\n"
            f"To include the skipped ones, fix the following and upload them again:\n\n{items}\n")
    return Rendered(f"Roster check: {n} problem{'s' if n != 1 else ''} found", body)


def render_late_reply(s: InvitationState, text: str) -> Rendered:
    body = (f"{s.creator_name} ({s.creator_id}) replied after invitation {s.invite_id} was closed as {s.status}.\n"
            f"The system has not replied to them.\n\nThey wrote:\n{_quote(text)}")
    return Rendered(f"[{s.invite_id}] Late reply after summary", body)


def render_system_alert(run_id: str, message: str) -> Rendered:
    return Rendered(f"Creator outreach paused: action needed (run {run_id})",
                    f"{message}\n\nNo creator emails will be sent until this is fixed. "
                    f"You will still receive the summary at the deadline.")
