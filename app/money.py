"""Find money amounts in free text.

Used in two places with different needs:
- the rule interpreter, reading what a creator asked for (`find_fee_mentions`);
- the pre-send guard, checking every amount in an email we are about to send (`amounts_in_outgoing`).

Handles ₹ / Rs / INR / rupees, 12k / 12K, 12,000 / 1,20,000, 1.2 lakh, "twelve thousand",
Hinglish "12 hazaar", ranges ("10-15k", "10k to 15k", "between 10 and 15k") and foreign
currency ($, USD, dollars). Numbers about followers, views or reach are not fees.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

WORD_NUMS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "twenty five": 25, "twenty-five": 25, "thirty": 30, "forty": 40, "fifty": 50,
}

_NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_UNIT = r"k\b|K\b|thousand\b|hazaa?r\b|hajar\b|lakhs?\b|lacs?\b|l\b|L\b"
_CUR_PRE = r"₹|rs\.?|inr|\$|usd|us\$|€|eur|£"
_CUR_POST = r"rupees|rs\b|inr\b|/-|dollars|usd\b|bucks"

AMOUNT_RE = re.compile(
    rf"(?P<pre>(?:{_CUR_PRE})\s*)?(?P<num>{_NUM})\s*(?P<unit>{_UNIT})?\s*(?P<post>{_CUR_POST})?",
    re.IGNORECASE,
)
WORD_AMOUNT_RE = re.compile(
    r"\b(?P<word>" + "|".join(sorted((re.escape(w) for w in WORD_NUMS), key=len, reverse=True))
    + r")\s+(?P<unit>thousand|k|lakh|hazaa?r)\b",
    re.IGNORECASE,
)
NON_FEE_AFTER = re.compile(
    r"^\s*\+?\s*(followers?|subs\b|subscribers?|views?|likes?|reach|impressions?|people|"
    r"audience|fans|members|downloads|accounts|plays|saves|comments|engagement)",
    re.IGNORECASE,
)
NON_FEE_BEFORE = re.compile(r"(followers?|views?|reach|audience)\s*(of|:)?\s*$", re.IGNORECASE)
NON_FEE_UNITS_AFTER = re.compile(
    r"^\s*(reels?|stor(y|ies)|posts?|videos?|days?|weeks?|months?|years?|hours?|mins?|minutes?|"
    r"%|percent|st\b|nd\b|rd\b|th\b|am\b|pm\b)",
    re.IGNORECASE,
)
MONTHS = r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
RANGE_RE = re.compile(
    rf"(?:between\s+)?(?P<a>(?:(?:{_CUR_PRE})\s*)?(?:{_NUM})\s*(?:{_UNIT})?)\s*(?:-|–|—|to|and|or|/)\s*"
    rf"(?P<b>(?:(?:{_CUR_PRE})\s*)?(?:{_NUM})\s*(?:{_UNIT})?)",
    re.IGNORECASE,
)


@dataclass
class Amount:
    value: int
    raw: str
    currency: str          # INR | USD | OTHER | UNKNOWN (bare number, no marker)
    start: int
    end: int
    explicit: bool         # had a currency marker or a k / lakh / thousand unit


def _to_number(num: str) -> float:
    return float(num.replace(",", ""))


def _apply_unit(value: float, unit: str | None) -> float:
    if not unit:
        return value
    u = unit.lower()
    if u in {"k", "thousand", "hazar", "hazaar", "hajar"}:
        return value * 1_000
    if u in {"lakh", "lakhs", "lac", "lacs", "l"}:
        return value * 100_000
    return value


def _currency(pre: str | None, post: str | None) -> str:
    marker = ((pre or "") + " " + (post or "")).lower()
    if any(m in marker for m in ("₹", "rs", "inr", "rupee", "/-")):
        return "INR"
    if any(m in marker for m in ("$", "usd", "dollar", "bucks")):
        return "USD"
    if any(m in marker for m in ("€", "eur", "£")):
        return "OTHER"
    return "UNKNOWN"


def find_amounts(text: str) -> list[Amount]:
    """Every money-like amount, in order. Excludes years, dates, counts of reels/days,
    and audience numbers (followers, views)."""
    out: list[Amount] = []
    for m in AMOUNT_RE.finditer(text):
        num, unit = m.group("num"), m.group("unit")
        pre, post = m.group("pre"), m.group("post")
        start, end = m.start(), m.end()
        before = text[max(0, start - 1):start]
        if before and (before.isalnum() or before in "-/") and not pre:
            # part of a token like INV-001, C001, 2026-12-15
            continue
        after = text[end:]
        if re.match(r"^[-/]\d", after) and not pre:
            continue  # a date like 15/12
        if unit and unit.lower() == "l" and not pre:
            unit = None  # a bare "l" is too ambiguous without a currency marker
        value = _apply_unit(_to_number(num), unit)
        explicit = bool(pre or post or unit)
        # audience numbers are not fees
        if NON_FEE_AFTER.match(after) or NON_FEE_BEFORE.search(text[max(0, start - 20):start]):
            continue
        if not explicit:
            if NON_FEE_UNITS_AFTER.match(after):
                continue
            if 1900 <= value <= 2100 and float(num.replace(",", "")) == value:
                continue  # a year
            if re.search(rf"({MONTHS})[a-z]*\.?\s*$", text[max(0, start - 10):start], re.IGNORECASE):
                continue  # "Dec 15"
            if re.match(rf"^\s*({MONTHS})", after, re.IGNORECASE):
                continue  # "15 Dec"
            if value < 500:
                continue  # "3 reels", "2 stories", small counts
        cur = _currency(pre, post)
        out.append(Amount(int(round(value)), text[start:end].strip(), cur, start, end, explicit))
    for m in WORD_AMOUNT_RE.finditer(text):
        value = _apply_unit(WORD_NUMS[m.group("word").lower()], m.group("unit"))
        if NON_FEE_AFTER.match(text[m.end():]):
            continue
        out.append(Amount(int(value), m.group(0), "INR" if "hazar" in m.group("unit").lower() else "UNKNOWN",
                          m.start(), m.end(), True))
    out.sort(key=lambda a: a.start)
    return out


def find_ranges(text: str) -> list[tuple[int, int, str]]:
    """Fee ranges like '10-15k' or 'between 10k and 15k'. The unit of the second side
    applies to the first when the first has none ('10-15k' = 10000..15000)."""
    found = []
    for m in RANGE_RE.finditer(text):
        a_raw, b_raw = m.group("a"), m.group("b")
        a = AMOUNT_RE.fullmatch(a_raw.strip())
        b = AMOUNT_RE.fullmatch(b_raw.strip())
        if not a or not b:
            continue
        b_val = _apply_unit(_to_number(b.group("num")), b.group("unit"))
        a_unit = a.group("unit") or b.group("unit")
        a_val = _apply_unit(_to_number(a.group("num")), a_unit)
        after = text[m.end():]
        if NON_FEE_AFTER.match(after) or NON_FEE_UNITS_AFTER.match(after):
            continue
        if not (b.group("unit") or b.group("pre") or a.group("pre") or b_val >= 1000):
            continue
        if b_val <= a_val or a_val < 500:
            continue
        if re.search(r"\d{4}-\d{2}-\d{2}", m.group(0)):
            continue
        found.append((int(a_val), int(b_val), m.group(0)))
    return found


def amounts_in_outgoing(text: str) -> list[int]:
    """Amounts the pre-send guard must check in an email WE wrote. Templates always print
    money as ₹12,000, so anything explicit, comma-grouped, or a bare 5+ digit number counts."""
    vals = []
    for a in find_amounts(text):
        bare = a.raw.replace(",", "")
        if a.explicit or "," in a.raw or (bare.isdigit() and len(bare) >= 5):
            vals.append(a.value)
    return vals


def inr(amount: int) -> str:
    """₹ with Indian digit grouping: 12000 -> ₹12,000; 150000 -> ₹1,50,000."""
    s = str(int(amount))
    if len(s) <= 3:
        return "₹" + s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return "₹" + ",".join(groups + [tail])
