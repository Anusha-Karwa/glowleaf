# Decisions log

> **Status:** the reviewer asked to focus on building the core project, so the defaults below
> (including the ones marked "Confirm?") are what is implemented. Any of them can be changed later;
> most are a single setting or a single row in `app/policy.py`.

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

## Decisions made while building

| ID | Ambiguity / choice | Decision | Why |
|---|---|---|---|
| D31 | Invite IDs not shaped like `INV-001` | Blocking unless `INV-<number>`; fewer than 3 digits is only a warning | Email subjects (`[INV-xxx]`) and the summary line format depend on it |
| D32 | How LangGraph holds state across hours | The graph processes **one event** (start, reply or timer) per invocation. The persisted `InvitationState` row is the checkpoint, committed with its outbox rows in one transaction | Waits of up to 2 h (or 24 h) happen between invocations, so nothing lives in memory; a restart loses nothing; every node stays a pure step over the shared state (L6) |
| D33 | Which reader when no API key | A deterministic rule-based interpreter is the offline default (100% on the 128 labelled replies). With `ANTHROPIC_API_KEY`, Claude reads replies through structured output, with a fallback model on refusal or error; either way code verifies every quote | Runs end-to-end in sandbox with no keys; the policy and guard don't care which reader is used |
| D34 | Guard's money check on manager emails | Applies to creator emails only. Escalations deliberately show S, M and the creator's ask, because the manager needs them | The max fee must never reach a creator except in the one counter-offer |
| D35 | Empty `campaign` | Blocking | Every email names the campaign |
| D36 | Late replies (D7) without an LLM read | Any late non-opt-out reply on a NO_RESPONSE or DECLINED invitation is forwarded to the manager once. An opt-out in a late reply is still honoured (suppressed) | We never auto-reply to a closed thread; opt-outs must work at any time (K2) |
| D37 | Confirmation email bounces | The invitation is re-opened as ESCALATED `unreachable` and the fee cleared | No deal exists until the creator has been told the terms |
| D38 | Opt-out in an email we can't match to any invitation | The sender is still suppressed | K2 must hold even for unthreaded mail |
| D39 | Creator email keeps failing transiently | 2 rounds × 4 tries (1 s, 2 s, 4 s + jitter), then ESCALATED `unreachable`. Manager emails retry every tick until sent | L6 grid: a human can supply a working address; the summary has no substitute |
| D40 | Holding note on a sender mismatch | Not sent | We don't know who is writing; the manager decides |
| D41 | "12k + GST", "plus GST" | Treated as `payment_terms`, so ESCALATED | GST changes what is actually paid; that's the manager's call |
| D42 | Reminder timing after we answered a reply | "Waiting on the creator" includes the case where their reply and our answer share a timestamp | Found by the eval suite (`timer-silence-after-counter`); fixed with a regression test |
| D43 | Which AI reads replies | Gemini `gemini-3.8-flash` (light thinking) through Google's OpenAI-compatible endpoint, fallback `gemini-flash-latest`. Strict JSON-schema mode was tested and rejected (about 44 s per call); JSON mode plus code validation is used instead (about 4–10 s) | The course uses Gemini; 2.5-flash is retired for new keys |
| D44 | AI and rules together | The rule reader always runs too. Opt-outs and off-brief requests count if either reader finds them; an emoji-only reply is never a yes; rule-detected out-of-office wins over an AI "unclear"; if Gemini fails, the rule reader is used | Missing an opt-out or off-brief ask is a kill criterion; a provider outage must not stop a campaign. Measured: same decision as a perfect reading 98.4%, 100% opt-out and off-brief recall, 0 false opt-outs |
| D45 | `/api/process` speed | 25 s budget for AI reading per request (`PROCESS_AI_BUDGET_SECONDS`); after that the rule reader is used; replies are read 16 at a time | Automated graders time out; a 20-creator run takes about 26 s instead of about 47 s |
| D46 | Opt-outs across campaigns | With the database, opt-outs go to a shared `do_not_contact` table, checked by every new campaign | "Not emailed again" must hold beyond one campaign (D10) |
| D47 | Campaign clock | New campaigns start at the real current time (simulated time then runs forward from there) | Launch times and deadline warnings were wrongly fixed to 1 Dec 09:00 |
| D48 | Manager wants to go ahead despite some incomplete rows | The upload is still rejected first, exactly as the brief requires: the manager is told, nothing is sent. She can then choose **Continue with the N complete invitations**. Incomplete invitations are never contacted and stay in the campaign as ESCALATED "Missing data: not contacted", so the summary still has a line for every invitation. Whole-file problems (missing sheet or column) can't be skipped. `/api/process` (automated callers) always stays strict | The brief says nothing goes out from an incomplete file; the manager's explicit, informed choice afterwards keeps that guarantee while not blocking the good rows |
