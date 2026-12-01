"""Typed objects shared by every module. The schema is fixed before the first run (L6):
every node reads `InvitationState` before it runs and writes it back after."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

Status = Literal[
    "INVITED", "AWAITING_REPLY", "NEGOTIATING", "AWAITING_CLARIFICATION",
    "CONFIRMED", "DECLINED", "NO_RESPONSE", "ESCALATED",
]
FINAL_STATUSES = {"CONFIRMED", "DECLINED", "NO_RESPONSE", "ESCALATED"}
WAITING_STATUSES = {"AWAITING_REPLY", "NEGOTIATING", "AWAITING_CLARIFICATION"}

EscalationReason = Literal[
    "off_brief", "interpreter_failure", "sender_mismatch", "unreachable", "cap_reached",
    "guard_block", "system_abort", "system_timeout", "missing_data",
]

OffBriefType = Literal[
    "exclusivity", "content_usage_rights", "deliverable_change", "deadline_change",
    "payment_terms", "other",
]


class OffBriefItem(BaseModel):
    type: OffBriefType
    quote: str


class InvitationState(BaseModel):
    # identity (from the sheet, immutable)
    run_id: str
    invite_id: str
    seq: int                                   # row order in the Invitations sheet
    creator_id: str
    creator_name: str
    creator_email: str
    niche: Optional[str] = None
    campaign: str
    product: Optional[str] = None
    deliverables: str                          # = the brief
    post_deadline: date
    manager_email: str
    standard_fee: int                          # S
    max_fee: int                               # M (never sent to the LLM)

    # negotiation
    status: Status = "INVITED"
    current_offer: Optional[int] = None        # O: last amount WE put on the table
    creator_asked_fee: Optional[int] = None
    counter_used: bool = False
    clarification_used: bool = False
    reminder_sent: bool = False
    reminder_sent_at: Optional[datetime] = None
    brief_question_answered: bool = False
    creator_ever_replied: bool = False
    opted_out: bool = False
    off_brief_requests: list[OffBriefItem] = Field(default_factory=list)
    escalation_reason: Optional[EscalationReason] = None
    escalation_detail: Optional[str] = None
    decline_reason: Optional[str] = None
    final_fee: Optional[int] = None
    is_final: bool = False
    late_reply_forwarded: bool = False
    # test data for the creator simulator only (never shown to the negotiating side or the AI)
    creator_demand: Optional[str] = None

    # bookkeeping / caps
    outbound_count: int = 0
    llm_calls: int = 0
    last_outbound_at: Optional[datetime] = None
    last_inbound_at: Optional[datetime] = None
    thread_message_ids: list[str] = Field(default_factory=list)
    processed_inbound_ids: list[str] = Field(default_factory=list)


class Interpretation(BaseModel):
    """The ONLY thing the model produces. Named, typed fields with verbatim quotes;
    code checks the quotes and decides everything else."""
    intent: Literal["accept", "counter", "decline", "question", "unclear", "auto_reply"]
    opt_out: bool = False
    opt_out_quote: Optional[str] = None
    asked_fee_inr: Optional[int] = None
    fee_is_range: bool = False
    fee_currency: Optional[Literal["INR", "USD", "OTHER"]] = None
    fee_quote: Optional[str] = None
    accepts_current_offer: bool = False
    accept_quote: Optional[str] = None
    off_brief_requests: list[OffBriefItem] = Field(default_factory=list)
    question_topic: Literal["deadline", "deliverables", "campaign", "product", "fee", "other", "none"] = "none"
    confidence: Literal["high", "medium", "low"] = "high"
    notes: Optional[str] = None
    # set by code after quote verification, never by the model
    verification_problem: Optional[str] = None


class SendSpec(BaseModel):
    template: str
    amount: Optional[int] = None               # the ONE code-approved amount for this email
    topic: Optional[str] = None                # brief_answer: which question we answer


class Action(BaseModel):
    """What `policy` decided. Pure data; `engine` turns it into DB writes and emails."""
    rule: str                                  # which row of the decision table fired
    sends: list[SendSpec] = Field(default_factory=list)
    updates: dict = Field(default_factory=dict)
    escalate: Optional[EscalationReason] = None
    escalation_detail: Optional[str] = None
    suppress: bool = False
    note: Optional[str] = None


class Problem(BaseModel):
    severity: Literal["error", "warning"]
    sheet: Optional[str] = None
    row: Optional[int] = None
    column: Optional[str] = None
    message: str
    fix: str = ""

    def line(self) -> str:
        where = []
        if self.sheet:
            where.append(f"sheet '{self.sheet}'")
        if self.row:
            where.append(f"row {self.row}")
        if self.column:
            where.append(f"column '{self.column}'")
        loc = (", ".join(where) + ": ") if where else ""
        fix = f" Fix: {self.fix}" if self.fix else ""
        return f"{loc}{self.message}.{fix}"
