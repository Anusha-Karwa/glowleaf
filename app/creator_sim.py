"""Automatic creators: each creator replies by themselves, according to their demand in the roster.

This plays the OTHER side of the negotiation, for demos and automated tests. It reads only the
creator's demand (and the emails Glowleaf sent them). The negotiating side never sees the demand:
it only receives the creator's reply emails, exactly as it would from a real creator.

Demand values (case-insensitive):
  12000 / 12k / ₹12,000          the creator asks this fee. Above the max: they get the one counter-offer
                                  and reply "Oh no, this is not possible. I want ₹X only."
  20000, min 14000               asks 20000 but accepts a counter-offer of 14000 or more
  yes / accept / standard        says yes to the standard fee
  no / decline / not interested  says no
  no reply / silent / empty      never replies (reminder, then NO_RESPONSE)
  stop / unsubscribe             asks not to be emailed again
  maybe / unclear                stays unclear
  any other text                 sent as the creator's reply, word for word (e.g. "Yes, but I need exclusivity")
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from .money import find_amounts, inr

REPLY_AFTER_MINUTES = 2      # how long a simulated creator takes to answer


@dataclass
class Demand:
    kind: str                 # fee | yes | no | silent | stop | unclear | text
    fee: Optional[int] = None
    min_fee: Optional[int] = None
    text: str = ""


def parse_demand(raw: Optional[str]) -> Optional[Demand]:
    if raw is None:
        return None
    t = str(raw).strip()
    low = t.lower()
    if low in ("", "-", "none", "no reply", "noreply", "no response", "silent", "ghost", "ignore", "no answer"):
        return Demand("silent")
    if re.fullmatch(r"(stop|unsubscribe|opt[ -]?out|do not (email|contact)|don'?t (email|contact)( me)?|stop emailing( me)?)\.?", low):
        return Demand("stop")
    if re.fullmatch(r"(yes|y|accept|accepts|agree|agrees|ok|okay|standard|standard fee|happy)\.?", low):
        return Demand("yes")
    if re.fullmatch(r"(no|n|decline|declines|reject|not interested|pass)\.?", low):
        return Demand("no")
    if re.fullmatch(r"(maybe|unclear|not sure|unsure|undecided)\.?", low):
        return Demand("unclear")
    # a fee, optionally with a minimum they'd accept: "20000, min 14000", "20k (will accept 15k)"
    plain = re.sub(r"(inr|rs\.?|₹|rupees|/-)", " ", low)
    m = re.fullmatch(r"\s*([\d.,]+\s*k?)\s*(?:[,;(/-]?\s*(?:min(?:imum)?|accepts?|will accept|floor|lowest)\s*:?\s*([\d.,]+\s*k?)\s*\)?)?\s*",
                     plain)
    if m:
        fee = _num(m.group(1))
        mn = _num(m.group(2)) if m.group(2) else None
        if fee:
            return Demand("fee", fee=fee, min_fee=mn)
    return Demand("text", text=t)


def _num(s: Optional[str]) -> Optional[int]:
    if not s:
        return None
    s = s.strip().lower().replace(",", "")
    mult = 1000 if s.endswith("k") else 1
    try:
        return int(round(float(s.rstrip("k").strip()) * mult))
    except ValueError:
        return None


def describe(raw: Optional[str]) -> str:
    """Plain-English description of a demand, for the dashboard."""
    d = parse_demand(raw)
    if d is None:
        return ""
    return {
        "fee": lambda: f"wants {inr(d.fee)}" + (f", will accept {inr(d.min_fee)}" if d.min_fee else ", won't go lower"),
        "yes": lambda: "happy with the standard fee",
        "no": lambda: "will say no",
        "silent": lambda: "won't reply",
        "stop": lambda: "will ask not to be emailed",
        "unclear": lambda: "will stay unclear",
        "text": lambda: f'will reply: "{d.text}"',
    }[d.kind]()


def next_reply(raw_demand: Optional[str], last_template: str, last_amount: Optional[int],
               replies_so_far: int) -> Optional[str]:
    """What the creator says in answer to Glowleaf's latest email, or None for no reply."""
    d = parse_demand(raw_demand)
    if d is None or d.kind == "silent":
        return None
    if last_template in ("confirm", "decline_ack", "polite_final_no", "unclear_close", "escalation_holding_note"):
        return None                     # the conversation is over for the creator
    if replies_so_far >= 3:
        return None                     # creators don't write forever
    first_contact = last_template in ("invite", "reminder") and replies_so_far == 0

    if d.kind == "stop":
        return "Please stop emailing me." if first_contact else None
    if d.kind == "no":
        return "Thanks for thinking of me, but not this time." if first_contact else None
    if d.kind == "unclear":
        return ["Hmm, sounds interesting, maybe. Let me see.", "Not sure honestly, it depends."][min(replies_so_far, 1)]
    if d.kind == "yes":
        if last_template in ("invite", "reminder", "clarification", "brief_answer", "counter_at_max"):
            return f"Yes, happy to do it at {inr(last_amount)}." if last_amount else "Yes, happy to do it!"
        return None
    if d.kind == "text":
        if first_contact:
            return d.text
        if last_template == "clarification":
            return d.text
        return None
    # fee demands
    if last_template == "counter_at_max":
        if last_amount and d.min_fee and last_amount >= d.min_fee:
            return f"Ok, {inr(last_amount)} works for me. Let's do it."
        if last_amount and last_amount >= d.fee:
            return f"Ok, {inr(last_amount)} works for me. Let's do it."
        return f"Oh no, this is not possible. I want {inr(d.fee)} only."
    if last_template in ("invite", "reminder", "clarification", "brief_answer"):
        if last_amount and d.fee <= last_amount:
            return f"Yes, happy to do it at {inr(last_amount)}."
        if replies_so_far == 0:
            return f"Thanks for reaching out! My fee for this is {inr(d.fee)}."
        return f"As I said, I'd do it for {inr(d.fee)}."
    return None
