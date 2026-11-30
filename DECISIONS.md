# Decisions log

Each entry: the ambiguity, the default taken, why, and whether it needs the reviewer's confirmation.
Defaults D1–D11 come from the build spec §3.3. D12 onward were found while designing Phase 0.

## Defaults from the spec (adopted as written)

| ID | Ambiguity | Default | Confirm? |
|---|---|---|---|
| D1 | "Clearly said yes to a specific fee" | Unconditional yes to our latest email naming one amount O counts as yes to O. A yes naming a different number is a counter. A firm in-band price ("I'll do it for ₹12,000") creates the deal (matches `INV-001 \| CONFIRMED \| 12000` with S=10k, M=14k). A conditional yes is never a deal. | — |
| D2 | Creator asks below S | Confirm at S (what we offered); never exploit a typo. Configurable. | — |
| D3 | Silence mid-negotiation | One reminder per invitation **in total**. If already used, or `T_HARD` arrives → NO_RESPONSE. | — |
| D4 | Several manager emails in one file | Valid. Each manager gets their own summary and escalations for their invites only. | — |
| D5 | Subject-format conflict | `ESCALATION [INV-004]` and `Creator outreach summary` used **verbatim**. All creator emails start `[INV-xxx]`. Rejection email: `Roster upload rejected: <n> problem(s) found`. | **Yes (Q1)** |
| D6 | Holding note on escalation | ON, neutral, no fee, no agreement, no refusal; guard-enforced. | — |
| D7 | Late reply after final/summary | Never auto-reply to creator. A late yes from a NO_RESPONSE creator is forwarded as `[INV-xxx] Late reply after summary`. `LATE_REPLY_FORWARD` flag. | **Yes (Q3)** |
| D8 | Summary body | Lines only. Optional `Notes:` block behind a flag, OFF. | — |
| D9 | Same creator in two invites | Allowed; separate threads keyed by invite ID. | — |
| D10 | Suppressed creator in new upload | Not emailed; DECLINED from the start; warning, not blocking. | — |
| D11 | Escalation follow-through | v1: system stops touching the thread; manager takes over by hand. | — |

## New ambiguities found in Phase 0

| ID | Ambiguity | Default taken | Why | Confirm? |
|---|---|---|---|---|
| D12 | Rule priority: spec lists sender-mismatch (14), interpreter failure (13) and auto-reply (12) after opt-out (1). | Evaluate 14 → 13 → 1 → 12 → 2 → … | An opt-out from a spoofed address can't be trusted. A failed interpretation has no fields to act on. An auto-reply can't carry an opt-out. | — |
| D13 | Brief says "a creator with no email" blocks. Spec §5 blocks only creators **referenced by an invitation**. | Block only if referenced; an unreferenced creator with no email is a **warning**. | The Creators sheet is Glowleaf's master list. Blocking a campaign over a creator who isn't in it hurts speed for no safety gain. | **Yes (Q4)** |
| D14 | "Within two hours of the upload" vs spec's pre-flight "Start outreach" click. | The clock starts at **Start outreach**. Upload-to-start time is logged and reported. API `?confirm=true` makes them the same moment. | Creators aren't contacted until the manager confirms; the 2h promise is about the outreach. | **Yes (Q2)** |
| D15 | "If the brief doesn't mention it": how does code know the brief covers exclusivity/usage? | Deterministic keyword check on `deliverables` (+ `campaign`, optional `notes` column) for exclusivity / usage / whitelisting / paid ads / boosting terms. If the brief mentions the term, it is **still escalated** in v1, because the brief never states the *terms* (duration, fee) we could agree to. | Safer: "covered" ≠ "we know what to agree". Only escalation can never break K4. | **Yes (Q5)** |
| D16 | Off-brief type `payment_terms` ("50% advance", "pay in 7 days"). | Escalate. | It is a non-fee commercial term the brief doesn't cover. | — |
| D17 | Accept + off-brief in same email ("Yes at 12k, and I'll need 3 months exclusivity"). | Escalate. No confirm. | A conditional yes is never a deal (D1). | — |
| D18 | Opt-out + off-brief in same email. | Opt-out wins: suppress, send nothing, DECLINED. Exclusivity ask is noted in the summary audit log only. | The creator asked for no more email; there's no deal to decide. | — |
| D19 | Creator asks "what's the max you can pay?" | Treated as unanswerable question → clarification restating O. Never reveals M. | M only appears through a legitimate row-7 counter. | — |
| D20 | Non-INR amounts ("$150") or ranges ("10–15k"). | `unclear` → clarification. | We can't confirm a specific INR fee. | — |
| D21 | Accept naming a fee **above** M ("Yes, 16k"). | Treated as a counter at 16k (row 7/8). | D1: a yes naming a different number is a counter. | — |
| D22 | Accept of our counter at M after the counter ("ok 14k works"). | Confirm at M. | Row 4; fee resolves to O=M. | — |
| D23 | Reminder near the hard deadline. | No reminder is sent if `T_HARD` would arrive before the creator could reasonably reply (< 10 scaled min left). | A reminder that can't change the outcome is noise. | — |
| D24 | Bounce on the invite email. | ESCALATED `unreachable`. | Spec retry table. Human may have a correct address. | — |
| D25 | Status `INVITED` vs `AWAITING_REPLY` | `INVITED` = outbox queued, not yet confirmed sent; `AWAITING_REPLY` = sent. | Distinguishes "not delivered yet" for crash recovery and dashboard. | — |
| D26 | Inbox read failure mid-run (spec: abort and pause sends). What do remaining invites become? | Run status `PAUSED`; manager alerted; on recovery the run resumes. If still paused at `T_HARD`, all non-final invites → ESCALATED `system_abort` and the summary still goes out by 120 min. | Keeps "hear back once" and K9 true even in failure. | **Yes (Q6)** |
| D27 | Unclear-close email after second unclear reply. | Reuse `polite_final_no` wording without fee language ("we'll leave it here for this campaign"). | Spec lists no dedicated template; this one already exists and is guard-safe. | — |
| D28 | Hinglish / code-mixed replies. | Supported in interpreter + eval set (≥ 20% of labelled set). Emails stay in English. | Spec §11.5 persona; brand tone. | — |
| D29 | Retention: spec says raw emails ~90 days; L10 DPDP baseline says activity logs ≥ 1 year. | Raw email bodies 90 days. Redacted activity/audit logs (ids, statuses, amounts, timestamps, prompt version) 1 year. Suppression list kept indefinitely (needed to honour the opt-out). | Both rules met: content is short-lived, proof is long-lived. | — |
| D30 | Disagreement-score source | Manager's 10% CONFIRMED audit + every resolved escalation, captured on the dashboard as a corrected label. | L9: the score needs a steady stream of human verdicts. | **Yes (Q11)** |
