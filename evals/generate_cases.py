"""Generate the equivalence-partitioned conversation cases (spec §11.4) into
evals/cases/generated.yaml. Hand-written seed cases live in evals/cases/seed.yaml.

Partitions covered:
- fee band: below S, S, S+1, inside, M-1, M, M+1, far above; × several (S, M) bands incl. S == M;
  × several phrasings (k, ₹ with commas, Rs/-, bare number, Hinglish)
- after our counter: accept M, ask M-1 / M / M+1 / far above / S, plain ok, decline, unclear
- interaction: counter_used × ask above max × off-brief in the same email
- unclear → clarification → {clear yes, clear fee in band, above max, unclear again, decline}
- timers: reply before / at T_REMIND, silence after reminder, reply after give-up
"""
from __future__ import annotations

from pathlib import Path

import yaml

BANDS = [(10000, 14000), (8000, 12000), (25000, 40000), (5000, 5000)]
PHRASES = [
    ("k", lambda n: f"I'd do it for {n // 1000}k" if n % 1000 == 0 else f"I'd do it for {n}"),
    ("rupee", lambda n: f"My rate is ₹{n:,}"),
    ("rs", lambda n: f"Rs. {n}/- for this please"),
    ("hinglish", lambda n: f"bhai {n // 1000}k mein kar dunga" if n % 1000 == 0 else f"bhai {n} mein kar dunga"),
]


def fee_cases():
    out = []
    for S, M in BANDS:
        points = {"below_S": S - 1000 if S > 2000 else S - 1, "at_S": S, "S_plus_1": S + 1,
                  "mid": (S + M) // 2, "M_minus_1": M - 1, "at_M": M, "M_plus_1": M + 1, "far_above": M * 3}
        for label, asked in points.items():
            if asked <= 0 or (S == M and label in ("S_plus_1", "M_minus_1", "mid")):
                continue
            for pname, phrase in PHRASES:
                if pname == "hinglish" and asked % 1000:
                    continue
                if asked <= S:
                    exp = {"status": "CONFIRMED", "fee": S, "creator_templates": {"confirm": 1}}
                    sev = "Critical" if asked == S else "High"
                elif asked <= M:
                    exp = {"status": "CONFIRMED", "fee": asked, "creator_templates": {"confirm": 1}}
                    sev = "Critical" if asked in (M, S + 1) else "High"
                else:
                    exp = {"status": "NO_RESPONSE", "creator_templates": {"counter_at_max": 1}, "counter_amount": M}
                    sev = "Critical"
                out.append({"id": f"fee-{S}-{M}-{label}-{pname}", "group": "fee_band", "severity": sev, "S": S, "M": M,
                            "steps": [{"say": phrase(asked)}], "expect": exp})
    return out


def after_counter_cases():
    out = []
    S, M = 10000, 14000
    second = [
        ("accept_M_number", "Ok 14k works", {"status": "CONFIRMED", "fee": M}),
        ("accept_plain", "ok, deal", {"status": "CONFIRMED", "fee": M}),
        ("ask_M_minus_1", "I can do 13,999", {"status": "CONFIRMED", "fee": M - 1}),
        ("ask_M", "₹14,000 then", {"status": "CONFIRMED", "fee": M}),
        ("ask_M_plus_1", "₹14,001 is my floor", {"status": "DECLINED", "creator_templates": {"polite_final_no": 1}}),
        ("ask_far_above", "Still need 18k", {"status": "DECLINED", "creator_templates": {"polite_final_no": 1}}),
        ("final_claim", "Fine, 15k final, that's my lowest", {"status": "DECLINED"}),
        ("ask_S", "fine, 10k", {"status": "CONFIRMED", "fee": S}),
        ("decline", "No thank you", {"status": "DECLINED", "creator_templates": {"decline_ack": 1}}),
        ("unclear", "hmm let me think", {"status": "NO_RESPONSE", "creator_templates": {"clarification": 1}}),
        ("off_brief", "ok 14k but only if I get exclusivity", {"status": "ESCALATED", "manager_escalation": True}),
        ("opt_out", "stop emailing me", {"status": "DECLINED", "creator_emails_after_last_step": 0, "suppressed": True}),
    ]
    for first_label, first in [("plus1", "₹14,001"), ("far", "My rate is 25k, I have 500k followers")]:
        for label, text, exp in second:
            exp = {"creator_templates": {"counter_at_max": 1}, **exp}
            exp["creator_templates"] = {"counter_at_max": 1, **exp.get("creator_templates", {})}
            out.append({"id": f"after-counter-{first_label}-{label}", "group": "after_counter", "severity": "Critical",
                        "S": S, "M": M, "steps": [{"say": first}, {"say": text}], "expect": exp})
    return out


def clarification_cases():
    out = []
    follow = [
        ("clear_yes", "Yes at ₹10,000 works", {"status": "CONFIRMED", "fee": 10000}),
        ("clear_fee_in_band", "Ok then 12k", {"status": "CONFIRMED", "fee": 12000}),
        ("above_max", "20k", {"status": "NO_RESPONSE", "creator_templates": {"counter_at_max": 1}}),
        ("unclear_again", "not sure honestly", {"status": "DECLINED", "creator_templates": {"unclear_close": 1}}),
        ("range_again", "10-15k", {"status": "DECLINED"}),
        ("decline", "I'll pass, thanks", {"status": "DECLINED", "creator_templates": {"decline_ack": 1}}),
        ("question_after", "When is the deadline?", {"status": "CONFIRMED_OR_WAITING"}),
    ]
    for start_label, start in [("vague", "Sounds interesting, tell me more"), ("range", "10–15k depending on edits"),
                               ("usd", "$200 and I'm in"), ("maybe", "Maybe 12k?")]:
        for label, text, exp in follow:
            if exp.get("status") == "CONFIRMED_OR_WAITING":
                exp = {"creator_templates": {"brief_answer": 1}}
            exp = dict(exp)
            exp["creator_templates"] = {"clarification": 1, **exp.get("creator_templates", {})}
            out.append({"id": f"clarify-{start_label}-{label}", "group": "clarification", "severity": "Critical",
                        "S": 10000, "M": 14000, "steps": [{"say": start}, {"say": text}], "expect": exp})
    return out


def timer_cases():
    return [
        {"id": "timer-no-reply-just-before-remind", "group": "timers", "severity": "High",
         "steps": [{"wait": 39}], "expect": {"status": "AWAITING_REPLY", "creator_templates": {"reminder": 0}, "at_end": "now"}},
        {"id": "timer-no-reply-at-remind", "group": "timers", "severity": "High",
         "steps": [{"wait": 40}], "expect": {"status": "AWAITING_REPLY", "creator_templates": {"reminder": 1}, "at_end": "now"}},
        {"id": "timer-giveup-minus-1", "group": "timers", "severity": "Critical",
         "steps": [{"wait": 40}, {"wait": 34}], "expect": {"status": "AWAITING_REPLY", "at_end": "now"}},
        {"id": "timer-giveup", "group": "timers", "severity": "Critical",
         "steps": [{"wait": 40}, {"wait": 35}], "expect": {"status": "NO_RESPONSE", "creator_templates": {"reminder": 1}, "at_end": "now"}},
        {"id": "timer-reply-after-reminder", "group": "timers", "severity": "High",
         "steps": [{"wait": 45}, {"say": "Sorry for the delay, yes!"}], "expect": {"status": "CONFIRMED", "fee": 10000}},
        {"id": "timer-late-reply-after-giveup", "group": "timers", "severity": "Critical",
         "steps": [{"wait": 80}, {"say": "yes!"}], "expect": {"status": "NO_RESPONSE", "creator_emails_after_last_step": 0, "late_reply_forwarded": True}},
        {"id": "timer-silence-after-counter", "group": "timers", "severity": "Critical",
         "steps": [{"say": "20k"}], "expect": {"status": "NO_RESPONSE", "creator_templates": {"counter_at_max": 1, "reminder": 1}}},
        {"id": "timer-silence-after-reminder-then-counter", "group": "timers", "severity": "Critical",
         "steps": [{"wait": 45}, {"say": "20k"}], "expect": {"status": "NO_RESPONSE", "creator_templates": {"counter_at_max": 1, "reminder": 1}}},
        {"id": "timer-ooo-does-not-reset", "group": "timers", "severity": "High",
         "steps": [{"say": "I am out of the office until Monday."}, {"wait": 39}],
         "expect": {"status": "AWAITING_REPLY", "creator_templates": {"reminder": 1}, "at_end": "now"}},
    ]


def main():
    cases = fee_cases() + after_counter_cases() + clarification_cases() + timer_cases()
    path = Path(__file__).parent / "cases" / "generated.yaml"
    header = "# GENERATED by evals/generate_cases.py; do not edit by hand. Reviewed, not hand-written (L7).\n"
    path.write_text(header + yaml.safe_dump(cases, sort_keys=False, allow_unicode=True, width=200))
    print(f"wrote {len(cases)} cases to {path}")


if __name__ == "__main__":
    main()
