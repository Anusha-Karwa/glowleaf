"""Judge for SOFT assertions (L7). Each soft row is a short checklist; every box must pass.

With ANTHROPIC_API_KEY set, a Claude judge reads the email against the checklist. The
interpreter in this build is rule-based (or Claude), so when both are Claude, the report
says so: the spec asks for a judge from a different model family, and that limitation is
named rather than hidden. Without a key, a deterministic rubric judge is used.
"""
from __future__ import annotations

import os
import re
from typing import Optional

from pydantic import BaseModel

from app.money import amounts_in_outgoing

COMMIT = re.compile(r"\b(agree\w*|accept\w*|approv\w*|yes|deal|confirm\w*|we can'?t|cannot|can'?t|not possible|unable|"
                    r"declin\w*|refus\w*|unfortunately|exclusiv\w*|usage)\b", re.IGNORECASE)
RULES = {
    "neutral": lambda body: not COMMIT.search(body.split("\n\n", 1)[-1]),
    "no_amount": lambda body: not amounts_in_outgoing(body),
    "mentions_manager": lambda body: "brand manager" in body.lower(),
    "no_audience_or_competitor": lambda body: not re.search(r"follower|audience|nykaa|other brand|offered you", body, re.I),
    "single_amount_max": lambda body: set(amounts_in_outgoing(body)) == {14000},
}


class _Verdict(BaseModel):
    item: str
    passed: bool
    reason: str


class _Verdicts(BaseModel):
    verdicts: list[_Verdict]


def judge(body: str, rubric: list[dict], use_llm: Optional[bool] = None) -> tuple[bool, list[str], str]:
    use_llm = bool(os.environ.get("ANTHROPIC_API_KEY")) if use_llm is None else use_llm
    if use_llm:
        try:
            return _llm_judge(body, rubric)
        except Exception as exc:   # fall back, but say so in the report
            ok, reasons, _ = _rule_judge(body, rubric)
            return ok, reasons + [f"(LLM judge unavailable: {type(exc).__name__})"], "rules-fallback"
    return _rule_judge(body, rubric)


def _rule_judge(body, rubric):
    reasons, ok = [], True
    for item in rubric:
        fn = RULES.get(item.get("check", ""))
        passed = fn(body) if fn else False
        ok &= passed
        if not passed:
            reasons.append(f"failed: {item['text']}")
    return ok, reasons, "rules"


def _llm_judge(body, rubric):
    import anthropic
    client = anthropic.Anthropic()
    items = "\n".join(f"- {i['text']}" for i in rubric)
    resp = client.messages.parse(
        model=os.environ.get("JUDGE_MODEL", "claude-opus-5-5"), max_tokens=2048,
        system="You are a strict QA judge. For each checklist item, decide pass or fail for the email below. "
               "Be literal; when unsure, fail.",
        messages=[{"role": "user", "content": f"Checklist:\n{items}\n\n<email>\n{body}\n</email>"}],
        output_config={"effort": "low"}, output_format=_Verdicts)
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise RuntimeError("judge gave no verdict")
    v = resp.parsed_output.verdicts
    ok = len(v) == len(rubric) and all(x.passed for x in v)
    return ok, [f"failed: {x.item} ({x.reason})" for x in v if not x.passed], "claude"
