"""Clean a creator's reply before anything reads it (L4: garbage in, garbage out).

Strips HTML, quoted earlier messages (Gmail "On ... wrote:", Outlook "From:/Sent:" blocks,
"-----Original Message-----", '>' lines), signatures, mobile footers and legal disclaimers.
Also `redact()` removes emails and phone numbers before text is sent to an LLM (L8: send less).
"""
from __future__ import annotations

import html as html_lib
import re

MAX_CHARS = 6000  # ~1,500 tokens

ON_WROTE_RE = re.compile(r"^[ \t>]*On\s[^\n]{0,200}(?:\n[^\n]{0,200})?\bwrote:[ \t]*$", re.IGNORECASE | re.MULTILINE)
QUOTE_LINE_STARTS = [
    re.compile(r"^\s*-{2,}\s*(Original Message|Forwarded message)\s*-{2,}", re.IGNORECASE),
    re.compile(r"^\s*_{5,}\s*$"),
    re.compile(r"^\s*From:\s.*$", re.IGNORECASE),
    re.compile(r"^\s*\d{1,2}/\d{1,2}/\d{2,4}.{0,40}<[^>]+@[^>]+>.*$"),
    re.compile(r"^\s*Le\s.{0,120}a écrit\s*:\s*$", re.IGNORECASE),
]
FOOTER_STARTS = [
    re.compile(r"^\s*(sent from my|get outlook for|sent via|sent from mail for|sent from yahoo)", re.IGNORECASE),
    re.compile(r"^\s*(disclaimer|confidentiality notice|this e-?mail (and any|is confidential|may contain)|"
               r"the information contained in this)", re.IGNORECASE),
    re.compile(r"^\s*(--|—|__)\s*$"),
    re.compile(r"^\s*to unsubscribe from this group", re.IGNORECASE),
]
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)|(?<!\d)\+\d{1,3}[\s-]?\d[\d\s-]{7,}\d")
URL_RE = re.compile(r"https?://\S+")


def strip_html(text: str) -> str:
    if not re.search(r"<(html|body|div|p|br|span|table|img|blockquote)\b", text, re.IGNORECASE):
        return text
    t = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", text)
    t = re.sub(r"(?is)<blockquote\b.*?</blockquote>", "\n", t)            # quoted reply
    t = re.sub(r'(?is)<div[^>]*class="?gmail_quote.*', "\n", t)           # gmail quote to end
    t = re.sub(r'(?is)<div[^>]*id="?(divRplyFwdMsg|appendonsend).*', "\n", t)  # outlook
    t = re.sub(r"(?is)<img\b[^>]*>", " ", t)                               # tracking pixels
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    return t


def clean_reply(text: str) -> str:
    """Return only what the creator wrote in this message."""
    if not text:
        return ""
    t = html_lib.unescape(strip_html(text)).replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    m = ON_WROTE_RE.search(t)
    if m:
        t = t[:m.start()]
    kept: list[str] = []
    for line in t.split("\n"):
        if any(rx.match(line) for rx in QUOTE_LINE_STARTS) or any(rx.match(line) for rx in FOOTER_STARTS):
            break
        if line.lstrip().startswith(">"):
            continue
        kept.append(line)
    out = "\n".join(kept)
    out = re.sub(r"[ \t]+", " ", out)
    out = re.sub(r"\n\s*\n+", "\n\n", out).strip()
    return out[:MAX_CHARS]


def redact(text: str) -> str:
    """Remove personal contact details before any LLM call or trace."""
    t = EMAIL_RE.sub("[EMAIL]", text)
    t = PHONE_RE.sub("[PHONE]", t)
    t = URL_RE.sub("[LINK]", t)
    return t


def normalise(text: str) -> str:
    """For quote verification: case-folded, whitespace-collapsed, smart quotes flattened."""
    t = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = t.replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", t).strip().casefold()
