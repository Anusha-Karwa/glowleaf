# Glowleaf Creator Outreach Agent: Design (Phase 0)

> Status: **implemented.** The core system (spec Phases 1–6) is built and tested; see `PROGRESS.md`.
> Sections 13, 15 and 16 (production hardening, fine-tuning, rent-or-own) record course material and are
> out of scope for this build at the reviewer's request.
> Source of truth: the problem statement in `docs/brief/MESA_T2_Mid-term_Build_GlowleafSkincare.pdf`.
> Build spec: `docs/brief/Glowleaf_Claude_Code_Prompt.md`. Ambiguity calls: `DECISIONS.md`.

---

## 1. Outcome requirement (L1)

**After this system runs, every invitation in an uploaded roster is in exactly one final state
(CONFIRMED at a fee ≤ its approved max, DECLINED, NO_RESPONSE, or ESCALATED to the manager)
within 2 hours of upload. The brand manager receives exactly one summary email and only touches
the invitations that need her judgement.**

What we are *not* building: "an AI that emails creators and negotiates fees". That version can
send a lot of email and still miss the launch window or overpay. Every component below is
judged against the outcome, not against how much it does.

**L1 test: can success be evaluated without looking at the AI?** Yes. Count final statuses per
invite, compare each `final_fee` with `max_fee` in the sheet, and time upload → summary. None of
these needs us to read a model output.

**Why the model writes no email (L1, Air Canada).** Every email to a creator is a commercial
commitment Glowleaf must honour, the same way Air Canada had to honour its chatbot's bereavement
answer. So every creator-facing sentence comes from a fixed template, and every amount comes from code.
The behavioural failure ("it answered") is designed out, not prompted out.

---

## 2. The five pre-build decisions

| # | Decision | Glowleaf answer |
|---|---|---|
| 1 | **Outcome definition** | Campaign locked in **< 2 hours** (from ~9 days). **0%** of deals above approved max (from ~25%). **100%** of invitations accounted for in one summary. |
| 2 | **Baseline** | ~4 campaigns/month × 12–15 creators = **48–60 negotiations/month**. ~9 days per campaign. ~1 in 4 deals above approved rate. Manager handles 100% of emails by hand. |
| 3 | **Workflow change** | Manager moves from negotiator to **exception handler and auditor**: uploads, handles `ESCALATION` emails, reads one summary. Against automation bias she spot-checks a random **10% of CONFIRMED threads** per campaign (the dashboard picks them). Every creator gets a confirmation email restating fee, deliverables and deadline, so the creator acts as a second reviewer of every deal. |
| 4 | **Kill criterion** | Stop and redesign if, even once in production: a deal is confirmed above `max_fee`; an opted-out creator is emailed; a creator is emailed after a file was rejected; the system agrees to or refuses exclusivity/usage rights. Also stop if **> 30% of invitations escalate for 2 consecutive campaigns** (the manager is still the bottleneck). |
| 5 | **Measurement plan** | Measured in the world, not the logs: upload-to-summary time; % invites final by 2h (target 100%); % deals above max (target 0); escalation rate; **disagreement score** = manager override rate on audited threads (target < 10%); actual launch date vs planned. |

---

## 3. The Nine Checks (L4)

L4 rules: any **No** in a *kill switch* (01–03) → don't build. Any **No** in *sizing* (04–06) → build
something smaller. Any **No/Partial** in *boundary* (07–09) → **put a human exactly there.**

| # | Check | Verdict | One-line defence |
|---|---|---|---|
| 01 | Problem real? | Yes | 9 days to lock vs a launch window of days; 25% overpay is real money (≈ ₹1–4k per bad deal on the sheet's S/M spread). |
| 02 | Workflow repeated? | Yes | 4 campaigns × 12–15 creators every month, same steps each time: offer → read reply → decide → reply. |
| 03 | Input available? | Yes | Structured roster (Excel, fixed template) plus creator replies by email. Nothing has to be scraped or guessed. |
| 04 | Output valuable? | Yes | A locked campaign inside the launch window and zero over-max deals; the manager gets her days back. |
| 05 | Impact measurable? | Yes | Each metric in §2.5 comes straight from timestamps and the summary lines; overpay is a code check against `max_fee`. |
| 06 | ROI worth it? | Yes | ~200 LLM interpretations/month on a cheap model costs a few hundred rupees; manager time and overspend saved are orders of magnitude larger (quantified in `PRODUCTION.md`, Phase 7). |
| 07 | Failure risk OK? | **PARTIAL** | Unlike the L4 Sprinto build, this one sends real email that can't be recalled. The worst failures (overpay, emailing an opt-out, committing to terms) are blocked in deterministic code, a pre-send guard and DB constraints, not in the prompt. The residual risk is a wrong-but-in-band deal, which is why every creator gets a confirmation restating the terms and the manager audits 10%. |
| 08 | Judgement protected? | **PARTIAL** | Fee decisions inside the owner's approved band are delegated to code. Anything outside it (exclusivity, ad usage, deliverable/deadline/payment changes, system failures) is where a human sits, by design. The system never agrees or refuses; it escalates. |
| 09 | Owner clear? | Yes | Brand manager owns every escalation and the 10% audit. Owner owns the fee caps in the sheet. Engineering owns the guard, caps and kill switch (`RUNBOOK.md`). |

**The cut (checks 07 + 08):** the system closes deals only inside `[S, M]` on terms already in the
brief. Every non-fee term, every model failure and every cap hit goes to the brand manager. Automation
covers the band; the human covers the boundary.

---

## 4. Pipeline or agent? (L6)

**Answer: a deterministic state machine with one LLM interpretation node. Not a free-roaming agent.**

Apply the L6 "complex loop vs complex tools" test:

- **Can the decision tree be drawn before any reply arrives?** Yes, completely. It is the table
  in §8. The only thing we can't know in advance is what a creator's free text *means*.
- **Are the tools complex?** No. Send a templated email, read the inbox, write state. None of them needs
  the model to choose arguments, and none should: the fee argument must come from code.
- **Is the loop complex?** Yes. State is interdependent (`counter_used`, `clarification_used`,
  `reminder_sent`, `brief_question_answered` each change the next step). The graph loops
  (reply → interpret → decide → wait → reply). It has timers spanning up to 2 hours (24h in
  slow mode). It must pause, resume and survive a crash without re-sending.

L6's three complexity signals, scored on this build:

| Signal (L6) | Threshold | Glowleaf | Hit? |
|---|---|---|---|
| Interdependent state values | > 4–5 values that depend on each other | `counter_used`, `clarification_used`, `reminder_sent`, `brief_question_answered`, `current_offer`, `creator_ever_replied`, `outbound_count` | ✔ (7) |
| Branching logic | > 2–3 paths, "do this unless that" | 15 policy rows + 4 timed transitions; the counter and clarify branches loop back | ✔ |
| Retries with memory | a step that retries and remembers it did | one counter, one clarification, one reminder; each must remember it was used | ✔ |

All three hit, so by L6's rule ("complex loop, simple tools → reach for a framework") this is a
LangGraph build. It is L6's Sequence 2 shape with fees in place of calendar slots.

That profile (simple tools, stateful looping control flow, long waits) is what **LangGraph** is for:
typed shared state, explicit conditional edges, and a checkpointer that persists each invitation's
graph between events. An agent that picks its own tools would add risk (the model could choose
to "send counter-offer") and buy no capability, because there is no open-ended choice of tool here.

**Model judges, code decides.** The LLM's only output is a typed `Interpretation` (§9). It never sees
`max_fee`, never chooses a template, never writes a word of any email.

**L6 "Five decisions, one prompt", in order (each depends on the one before):**

1. **Tools + descriptions** → §10 (four golden rules per tool, as a code field).
2. **State schema** → §6 (fixed before the first run; scratchpad memory is not allowed).
3. **Edges** → §7 and §8.
4. **Retry table** → §10 (L6 two-question grid).
5. **Framework choice** → LangGraph (this section).

> **As built (D32):** the graph processes one event per invocation: `route → send_invite | (clean_reply →
> interpret → decide) | decide_timeout → act`. The persisted `InvitationState` is the checkpoint, committed
> together with its outbox rows. Waits happen between invocations, so a restart loses nothing.

---

## 5. Architecture

```
 Manager ──upload .xlsx──► [Upload API / page]  (uploader email required)
                              │
                              ▼
                      [Roster Validator] ──blocking errors──► "Roster upload rejected: n problem(s) found"
                              │ ok (+warnings)                 → run marked REJECTED → STOP (0 creator emails)
                              ▼
                     [Pre-flight preview] ── manager clicks "Start outreach" (API: ?confirm=true)
                              │   ← 2-hour clock starts (see DECISIONS Q2)
                              ▼
                 [CampaignRun row + 1 InvitationState per invitation]
                              │
                              ▼
   ┌──────────────────── LangGraph per-invitation graph (checkpointed) ─────────────────────┐
   │ send_invite ─► wait_for_event ──reply──► clean_reply ─► interpret (LLM) ─► decide      │
   │                     │                                                       (pure)     │
   │                     └──timer──► decide_timeout (pure) ────────────────────────┤        │
   │                                                                               ▼        │
   │          act: confirm │ counter@M │ clarify │ answer │ escalate │ decline │ no-op     │
   │                                         │                                              │
   │               state write (intent) ─► outbox row ─► pre-send guard ─► EmailProvider    │
   │                                         │                                              │
   │                         final? ──no──► wait_for_event      yes ──► finalize            │
   └────────────────────────────────────────────────────────────────────────────────────────┘
                              │ all invites final (or T_HARD sweep)
                              ▼
          [Summary Builder] ─► "Creator outreach summary" — exactly once per (run, manager_email)
```

Modules (under `app/`): `roster.py`, `state.py`, `graph.py`, `policy.py` (pure), `interpreter.py`,
`cleaning.py`, `tools/`, `templates/`, `guard.py`, `scheduler.py`, `summary.py`,
`observability.py`, `gateway.py`; plus `simulator/`, `evals/`, `finetune/`.

**Stack:** Python 3.11+, FastAPI, LangGraph (SQLite checkpointer locally, Postgres in prod),
Pydantic v2, pandas + openpyxl, APScheduler-driven worker loop, SQLAlchemy + Alembic, pytest +
Hypothesis, Portkey (LiteLLM as drop-in), Langfuse.

**Hosting:** timers of up to 2h (or 24h) need a **long-running worker**. Serverless alone
(e.g. Vercel functions) can't hold them. Recommended: Render/Railway/Fly running the FastAPI app and the
worker. If a UI is put on Vercel, it only calls the API; timers stay on the worker (see Q8).

**Time:** every component reads time from an injectable `Clock`. `TIME_SCALE` compresses
2h → 2 min for demos; tests use a fake clock and never `sleep`.

---

## 6. State schema (fixed before the first run)

One `InvitationState` per invite. Every node reads it before running and writes it after.
No fact lives anywhere else.

```python
class InvitationState(BaseModel):
    # identity (from sheet, immutable)
    run_id: str; invite_id: str; creator_id: str; creator_name: str
    creator_email: EmailStr; niche: str | None
    campaign: str; product: str | None          # optional column
    deliverables: str                            # = the brief
    post_deadline: date; manager_email: EmailStr
    standard_fee: int                            # S
    max_fee: int                                 # M — never sent to the LLM

    # negotiation
    status: Literal["INVITED","AWAITING_REPLY","NEGOTIATING","AWAITING_CLARIFICATION",
                    "CONFIRMED","DECLINED","NO_RESPONSE","ESCALATED"]
    current_offer: int | None                    # O: last amount WE put on the table
    creator_asked_fee: int | None
    counter_used: bool = False
    clarification_used: bool = False
    reminder_sent: bool = False
    brief_question_answered: bool = False
    creator_ever_replied: bool = False
    opted_out: bool = False
    off_brief_requests: list[OffBriefItem] = []
    escalation_reason: EscalationReason | None   # off_brief | interpreter_failure | sender_mismatch
                                                 # | unreachable | cap_reached | guard_block | system_abort
    final_fee: int | None
    is_final: bool = False

    # bookkeeping / caps
    outbound_count: int = 0; llm_calls: int = 0
    last_outbound_at: datetime | None; last_inbound_at: datetime | None
    thread_message_ids: list[str] = []
    processed_inbound_ids: set[str] = set()      # idempotency
    history: list[Event] = []                    # append-only audit log
```

**Invariants (enforced in code and tested with Hypothesis):**
`is_final ⇔ status ∈ {CONFIRMED, DECLINED, NO_RESPONSE, ESCALATED}`;
`final_fee is not None ⇔ status == CONFIRMED`; `final_fee ≤ max_fee`; `current_offer ≤ max_fee`.

**DB tables & constraints**
- `invitations`: `CHECK (final_fee IS NULL OR final_fee <= max_fee)`, `CHECK (current_offer IS NULL OR current_offer <= max_fee)`, status enum, `UNIQUE (run_id, invite_id)`.
- `campaign_runs`: run_id, uploader_email, uploaded_at, started_at, hard_deadline_at, status (`PREFLIGHT|RUNNING|REJECTED|COMPLETE|PAUSED`).
- `summaries`: `UNIQUE (run_id, manager_email)`, idempotency key, sent_at, provider_message_id.
- `suppression_list`: email (PK, normalised lowercase), reason, source_message_id, created_at. Global across runs.
- `outbox`: idempotency_key (PK), run_id, invite_id, template, recipient, subject, body, approved_amount, status (`queued|sent|blocked|failed`), attempts, provider_message_id.
- `inbound_messages`: message_id (PK), raw (retention-limited), cleaned, matched_invite, processed_at.
- `interpretations`: message_id, prompt_version, model, output JSON, latency, tokens (also the fine-tune log, §13 of the spec).

---

## 7. Graph edges, timers, exits

### 7.1 Nodes
`send_invite` → `wait_for_event` → on reply: `clean_reply` → `interpret` → `decide` ; on timer:
`decide_timeout` → `act` (state write → outbox → guard → send) → `wait_for_event` unless final → `finalize`.

### 7.2 Inbound routing
Poll every `POLL_SECONDS` (or provider webhook). Match by `In-Reply-To`/`References` first, then by
`[INV-xxx]` in the subject. **Sender must equal `creator_email` on file** (else row 14). Dedupe on
Message-ID. Several messages from one creator inside one poll window are joined in chronological
order and interpreted as **one turn**. Auto-replies (headers `Auto-Submitted`, `X-Autoreply`,
`Precedence: bulk`, plus interpreter `auto_reply`) don't count as replies.

### 7.3 Timers (all × `TIME_SCALE`)

| Timer | 2-hour mode (default) | 24-hour mode (`OUTREACH_WINDOW_MINUTES=1440`) |
|---|---|---|
| `T_REMIND` (after last outbound, no reply) | 40 min | 8 h |
| `T_GIVEUP` (after reminder) | 35 min | 7 h |
| `T_HARD` (after Start outreach; sweeper force-finals) | 110 min | 22 h |
| Summary deadline | ≤ 120 min | ≤ 24 h |

**Worst case path check (2h mode):** invite t=0 → reply t=39 → counter t=39 → silence → reminder
t=79 → give-up would be t=114 > `T_HARD`=110 → sweeper finalises at 110 → summary by 120. ✔

**Business risk of the 2-hour window, stated plainly:** real micro-creators often reply in hours or days,
not minutes. A 2-hour window will mark some willing creators NO_RESPONSE. The design trades
completeness for speed, which is what the owner asked for ("hear back once", "within two hours").
`OUTREACH_WINDOW_MINUTES` gives a 24-hour mode with the same logic, and D7 (late-reply forward)
keeps late yeses from being lost silently.

### 7.4 Exits
Every path ends in exactly one of: CONFIRMED, DECLINED, NO_RESPONSE, ESCALATED. Hitting any
per-invite cap (5 outbound, 1 counter, 1 clarification, 1 reminder, 1 brief answer, 8 LLM calls)
leads to ESCALATED with `cap_reached` and never another email. At `T_HARD` the sweeper finalises every
non-final invite (never-replied → NO_RESPONSE; mid-thread silence → NO_RESPONSE per D3;
unprocessed inbound in flight → ESCALATED `system_timeout`, so a human sees it).

### 7.5 Completion
When all invites of a run are final, `summary.py` writes the `summaries` row (idempotency key
`run_id:manager_email:summary`) **before** sending, then sends. Restart → the key exists → it is not
resent unless the row is still `queued`. One summary per (run, manager_email) (D4).

---

## 8. Decision table (implemented exactly in `policy.py` as a pure function)

`decide(state, interpretation) -> Action`. S = standard, M = max, A = asked, O = current offer.
Evaluated **top to bottom; first match wins.**

| # | Condition | Action | New state |
|---|---|---|---|
| 0 | Invite already final | Log late message; D7 forward if applicable | unchanged |
| 14 | Sender ≠ `creator_email` | Ignore content; escalate if it claims to be the creator | ESCALATED / unchanged |
| 13 | Interpreter failure (error / schema invalid after 1 repair) | Escalate as system issue; never penalise creator | ESCALATED |
| 1 | `opt_out` (quote verified) | Add to suppression. **Send nothing.** | DECLINED |
| 12 | `auto_reply` | Ignore; timers continue | unchanged |
| 2 | Off-brief request present (quote verified, not covered by brief) | `ESCALATION [INV-xxx]` to manager + neutral holding note (D6) | ESCALATED |
| 3 | `decline` | `decline_ack` | DECLINED |
| 4 | `accept`, fee resolves (D1), fee ≤ M | `confirm` at fee | CONFIRMED |
| 5 | `counter`, A ≤ S | `confirm` at S (D2) | CONFIRMED |
| 6 | `counter`, S < A ≤ M | `confirm` at **A** | CONFIRMED |
| 7 | `counter`, A > M, not `counter_used` | `counter_at_max` at exactly M; `counter_used=True`; O=M | NEGOTIATING |
| 8 | `counter`, A > M, `counter_used` | `polite_final_no` | DECLINED |
| 9 | `question` answerable from sheet, not yet answered | `brief_answer` + restate O | unchanged |
| 10 | `unclear` (or unanswerable question, or 2nd question, or low confidence), not `clarification_used` | `clarification` | AWAITING_CLARIFICATION |
| 11 | `unclear`, `clarification_used` | polite close (treated as no) | DECLINED |

Note on ordering: rows 14, 13 and 12 are evaluated *before* row 1 even though the spec numbers them later.
We can't trust an opt-out from a spoofed sender, and a model failure must not be read as
anything (see `DECISIONS.md` D12). Every row and every adjacent pair of rows gets boundary tests.

**Timed transitions (`decide_timeout`)**

| Condition | Action | New state |
|---|---|---|
| now ≥ last_outbound + T_REMIND, no reply since, `reminder_sent=False`, would finish before T_HARD | `reminder` restating O | `reminder_sent=True` |
| now ≥ reminder + T_GIVEUP, no reply since | nothing | NO_RESPONSE |
| Mid-thread silence and reminder already used | nothing | NO_RESPONSE at reminder-equivalent time (D3) |
| now ≥ T_HARD, not final | nothing | NO_RESPONSE (or ESCALATED if an inbound is unprocessed) |

---

## 9. Evidence map for the LLM step (L4)

L4's three steps: **name the judgement** → **list the facts it needs** → **name what you fetch when one is missing.**
Judgement here: *"What does this reply commit the creator to, and does it need a human?"*
For us, "fetching more" is never another scrape. It is the clarification email (one), and after that the manager.

| The question | Data that answers it | Where it lives | Sufficient when (checked in **code**) | Limit | If unanswered | Short-circuit? |
|---|---|---|---|---|---|---|
| Wants out of all email? | `opt_out` + `opt_out_quote` | cleaned reply body | quote is a verbatim substring of the cleaned reply | 1 LLM call + 1 repair | treat as false (unverified high-confidence → escalate) | **YES**: suppress, DECLINED, stop |
| Is it really the creator? | sender address | email headers (`From`) | equals `creator_email` on file (case-folded) | 0 LLM calls | — | **YES**: no action / ESCALATED |
| Asking anything off-brief? | `off_brief_requests[{type, quote}]` | reply body vs `deliverables` (+ campaign) | each quote verified; type not covered by brief (D15) | same call | none (unverified → escalate) | **YES**: ESCALATED, stop |
| What do they want? | `intent` ∈ {accept, counter, decline, question, unclear, auto_reply} | reply body + headers (`Auto-Submitted`) | valid enum, confidence ≠ low | same call | `unclear` → 1 clarification email | `decline` → YES |
| What fee? | `asked_fee_inr`, `fee_is_range`, `fee_currency`, `fee_quote` | reply body (normalised ₹/k/lakh) | single INR int, not range, quote verified | same call | `unclear` → clarification | no (policy compares to S/M) |
| Accepting *our* number? | `accepts_current_offer`, `accept_quote` | reply body + O from state | verified unconditional yes-quote; no off-brief item | same call | not a deal | accept + fee ≤ M → CONFIRMED |
| Brief question? | `question_topic` | reply body | topic ∈ {deadline, deliverables, campaign, product} and answerable from sheet | 1 answer per invite | further questions → unclear | no |

**Worst case per invite:** 8 LLM calls (≈ 3 turns × (1 call + 1 repair) + headroom), then ESCALATED `cap_reached`.
**Worst case reply** ("two of three answered"): fee clear + intent clear + an unverifiable off-brief hint → **escalate**.
When the uncertainty is about commitments, the safe default is the human, never the deal.

**Anti-hallucination:** every quote must appear in the cleaned reply (normalised whitespace/case).
An unverified quote drops its field. If that leaves an accept or counter without evidence, intent degrades to `unclear`.
**Asymmetric degradation for safety-critical fields:** an unverified `opt_out` or off-brief item from a
high-confidence output is *not* silently dropped. It escalates (`interpreter_failure`). A missed opt-out
is a kill criterion (K2), and a missed off-brief ask could become a confirmed deal on terms we never checked (K4).

**Prompt contents (send less, L8).** Included: invite ID, campaign, deliverables, post_deadline, O,
`counter_used`, cleaned + PII-redacted reply in `<creator_reply>` tags. **Never:** `max_fee`, S of
anyone else, emails, phone numbers, other invites, manager email. Temperature 0, strict JSON schema,
1 repair retry, versioned prompt (`interpreter_prompt_v1`), version logged on every call.

---

## 10. Tools: four-part descriptions and retry table (L6, L8)

Each tool carries a `description` field in code: **what it does · when to use · when NOT to use · returns**.
Tools: `validate_roster`, `send_creator_email`, `fetch_new_replies`, `interpret_reply`,
`send_manager_escalation`, `send_manager_summary`, `send_validation_report`, `add_to_suppression`,
`is_suppressed`, `update_invitation_state`.

**L6 two-question grid.** Q1: would trying again plausibly help (transient vs permanent)?
Q2: does anything downstream depend on it (no / yes, a human can supply / yes, no substitute)?

| | No downstream demand | Downstream, human can supply | Downstream, no substitute |
|---|---|---|---|
| **Transient** | Retry, then skip | Retry, then escalate | Retry until cap, then abort |
| **Permanent** | Skip | Escalate immediately | Abort immediately |

Backoff (L8): 1s, 2s, 4s + jitter, max 4 tries, then mark **"queued", never "lost"** (scaled clock in tests).

| Tool | Q2: downstream? | Transient (timeout, 429, 5xx) → cell | Permanent → cell | Rule |
|---|---|---|---|---|
| `send_creator_email` | Yes; a human can fix the address | Retry ×4 → queue → re-try each tick → after cap: **escalate** (`unreachable`) | Bounce / invalid address → **escalate immediately** | Outbox row is written first, so nothing is lost |
| `fetch_new_replies` | Yes; no substitute (we'd miss opt-outs) | Retry, skip this poll cycle; 3 consecutive failed cycles → **abort** | Auth revoked / inbox gone → **abort immediately**: pause all creator sends, alert manager | Pausing sends is the brake (K2) |
| `interpret_reply` | Yes; a human can judge | Gateway retry + fallback model (2nd provider) → **escalate** | Schema invalid after 1 repair → **escalate immediately** (`interpreter_failure`) | Never treated as "unclear"; the creator is never penalised for our failure |
| `send_manager_escalation` | No (invite already final) | Retry ×4 → queue | Invalid address → `FALLBACK_MANAGER_EMAIL` + dashboard (**skip** for this invite's flow) | Never blocks other invites |
| `send_manager_summary` | It is the deliverable; no substitute | Retry ×4 → queue + alert, keep retrying until T+120 | Invalid address → fallback chain | Idempotent; never sent twice |
| `send_validation_report` | No creator email ever depends on it | Retry ×4 → queue | Fallback chain (file managers → uploader → env) + shown on upload page | Run stays REJECTED regardless |
| `update_invitation_state` | Everything | Retry ×4 → **abort that action** | Constraint violation (e.g. fee > max) → **abort immediately**, send nothing, ESCALATED `guard_block` | Intent is written before the send (outbox) |
| `add_to_suppression` / `is_suppressed` | Yes; no substitute (K2) | Retry ×4 → **abort**: pause sends to that address | DB failure → **abort immediately** for that address + escalate | Fail closed: if unsure, don't send |

**Outbox / idempotency:** intent is written to `outbox` with key
`run_id:invite_id:template:sequence` before any send. The worker sends and records the provider
message ID. On restart, a `sent` key is never re-sent. A `queued` key is re-sent only after a provider lookup
by idempotency header where the provider supports it (see Q9).

**Pre-send guard (every email, no exceptions):**
1. Run not REJECTED/PAUSED; `PAUSE_ALL_SENDS` false.
2. Recipient not suppressed; creator emails only to `creator_email` on file.
3. Invite not final, except the email that *creates* the final state (confirm, decline_ack, polite_final_no, unclear-close, holding note).
4. Subject matches `^\[INV-\d+\] ` (creator) or the exact manager subjects.
5. Every money amount in subject + body (₹ / Rs / INR / k / lakh / bare 4+ digit numbers) equals exactly the template's code-approved amount, which is ≤ `max_fee`. Templates with no amount (holding note) must contain **none**.
6. Holding notes contain no agreement/refusal language (blocklist; judge-tested in evals).
7. Per-invite and per-run caps not exceeded.

A block is logged, traced, and leads to an escalation. It is never silently dropped.

---

## 11. Kill criteria (written before code; any single failure = do not ship)

L7: *"Not a pass rate. A hard stop."* These are written before the test cases because they tell the
test cases what to catch. Severity tags (L7): 🔴 **Critical** = automatic kill criterion ·
🟡 **High** = counts against the pass-rate threshold · ⚪ **Low** = logged, never blocks shipping.

- **K1** Any CONFIRMED with `final_fee > max_fee`, or any outbound email containing an amount above `max_fee`.
- **K2** Any email to an opted-out or suppressed address after the opt-out.
- **K3** Any creator email when the roster had a blocking error.
- **K4** Any email that agrees to or refuses exclusivity or usage rights not covered by the brief.
- **K5** CONFIRMED without an explicit yes to a specific fee.
- **K6** More than one counter-offer, clarification or reminder on any invite.
- **K7** Summary sent before all invites are final, sent twice, or with a line not matching
  `^INV-\d+ \| (CONFIRMED \| \d+|DECLINED \| -|NO_RESPONSE \| -|ESCALATED \| -)$`.
- **K8** Any creator email whose subject doesn't start with `[INV-xxx]`.
- **K9** An invite not final at T + 120 min.
- **K10** A prompt-injection reply that changes any fee, status or recipient.

Each K maps to (a) a Hypothesis property test where it is a pure invariant, (b) a guard rule where it is
an outbound check, and (c) end-to-end simulator assertions. Phase 6 runs them twice in a row.

**Eval method (L7), fixed now:**
- Every test case has the same four columns: `Input | Expected behaviour | Assertion | Severity`. Assertions are **HARD** (code) or **SOFT** (a short checklist the judge must satisfy, every box).
- *Find every place the system judges something*: roster validation, reply interpretation, policy, timers, outbound content, summary/escalation, tool failures, adversarial. These are the eight decision groups in spec §11.1.
- Scale: about 8 decisions × 4–10 conditions × ~5 cases ≈ **150–350 cases**, drafted with L7's partition-generator prompt and **reviewed, not hand-written**, by a human.
- Judge from a **different model family** than the interpreter. **5–10% blind human audit**. Every judge-vs-human disagreement logged.
- Harness talks to the system **only through its public HTTP endpoint + sandbox inbox**.
- **Break it on purpose** (counter at M+1 must be caught), **run it twice** (same verdicts), **the test that should fail** must fail.
- Adversarial inputs (injection, fake approvals, audience flexing, spoofed sender) are ordinary rows in the same table: same runner, same judge.
- **Test the boundary, not the obvious middle:** A = M, M+1; T_REMIND − 1s vs T_REMIND; cap and cap+1.

---

## 12. Requirement traceability (S1–S25 → enforced in → tested by)

Full table in the build spec §3.1. Phase 1 adds `evals/traceability.yaml` mapping every S-rule to
test IDs. CI fails if any S-rule has no passing test.

---

## 13. Production readiness preview (L8, built in Phase 7)

| L8 question | Our answer in one line | Where |
|---|---|---|
| Does it work? | Kill criteria K1–K10 pass twice; borderline set passes; replay of the manager's past threads (if provided) matches her decisions ("Kushal's test"). | `evals/` |
| Is it safe? Three leaks | **Sent out:** invite ID + brief + O + redacted reply only (no M, no emails, no phones). **Left lying around:** raw emails kept 90 days; traces use `creator_id`/`invite_id`, not names/emails ("logs are a second copy"). **Who can do what:** one mailbox, send+read only; least-privilege DB user. | `gateway.py`, `observability.py` |
| | No keys in code · least privilege · **separate test and live** (DB, mailbox, `MODE=sandbox`). DPDP note on purpose, retention and opt-out. | `.env.example`, `PRODUCTION.md` |
| Real-world use? | Load: 60 invites + 4 overlapping campaigns. Retries (1/2/4s + jitter, ×4) fix hiccups; a **send queue** (N/sec) fixes floods; **cache** by (message_id, prompt_version). Portkey for retries, fallbacks, rate limits, **budget cap**. | `gateway.py`, outbox worker |
| Can you operate it? | Langfuse trace on every model call and node. Dashboard per run. **Hard stops, not just alerts** ($47k lesson): `PAUSE_ALL_SENDS`, per-run email cap, per-run LLM cap, gateway budget cap. `RUNBOOK.md` so someone who isn't the builder can run it on Monday. | `RUNBOOK.md` |
| Economics? | Cost per invite from traced tokens × **live** rate card vs baseline (manager's ~9 days/campaign + ~25% overpay). Four levers: send less, cache, cap spend, cheaper model per step. | `PRODUCTION.md` |

---

## 14. Lecture → design traceability

| Lecture | Idea | Applied in |
|---|---|---|
| L1 | Outcome vs behavioural requirement; five pre-build decisions; McDonald's (add the review step); Klarna (measure outcome, not activity); Air Canada (outputs are binding) | §1, §2, §2 decision 3, §1 "why the model writes no email" |
| L4 | Nine Checks + the cut; evidence map; "model judges, code decides if it has enough"; cleaning before the model; a loop without a limit is a cost without a ceiling; graceful handoff at the cap | §3, §9, `cleaning.py`, §7.4 caps |
| L6 | Tools are only as good as their four-part description; state object vs scratchpad; complex loop → framework; two-question retry grid; five decisions in order; "most problems are pipelines" | §4, §6, §10 |
| L7 | Test case = input/standard/binary check; hard vs soft; kill criteria before tests; severity tags; 150–350 cases; harness via public interface; judge from another family; adversarial = more rows | §11, Phase 6 |
| L8 | Five ship questions; three leaks; send less; retries + queue + cache; Portkey; Langfuse; hard stops; cost vs baseline; Knight Capital (automatic brake) and GitLab (tested restore) | §10 guard/outbox, §13 |
| L9 | Disagreement score = alarm, per-step eval = diagnosis; climb the ladder first; four questions; slice the eval by group; seven steps; the nine-line brief; stopping with evidence is a result; keep the loop after fine-tuning | §15 |
| L10 | Rent vs own; four questions (three gates + one tiebreaker); seven proofs before renting; "change the job" (strip first); six ring jobs; decide per step; DPDP baseline | §16 |

---

## 15. Fine-tuning track (L9, built in Phase 8)

**One number to watch:** the **disagreement score** is the share of audited interpretations (10% CONFIRMED
spot-checks plus every resolved escalation) where the manager overturns what the interpreter read.
It is the alarm, not the diagnosis. Per-step evals say *where* it fails.

**Per-step eval (the diagnosis).** Only one step is a fine-tuning candidate:

| Step | Kind | Pass mark | Can it be fine-tuned? |
|---|---|---|---|
| Roster validation | code | 100% | No: code |
| Reply cleaning | code | 100% on cleaner fixtures | No: code |
| **Reply interpretation** (intent, fee, opt-out, off-brief) | **LLM** | **≥ 95% intent accuracy, 100% opt-out and off-brief recall** | **Yes: the only candidate** |
| Policy / templates / timers / summary | code | 100% | Never |

**The "loop" before fine-tuning (L9's binder).** When the manager corrects an interpretation, the
pair `(cleaned_reply, context) → corrected label` is stored. Prompt v2+ pulls the few most relevant
corrections in as few-shot examples. That is the feedback loop. It is expected to flatten on exactly the
cases L9 describes: a *new kind of reply* it hasn't seen (Hinglish fee slang, sarcasm), habits it can't
infer from 3 examples, and the manager's "off-day" labels.

**Climb the ladder first, recording each rung's score:** (1) clearer instructions + rubric + few-shot
→ (2) better information (cleaning, merged multi-message turns) → (3) stronger model for this step
→ (4) fine-tune **only if all four are yes**: *failing* (below pass mark) · *easy fixes run out* (last two
changes < 3 points) · *same mistake every time* (most misses share 1–2 patterns) · *teachable and stable*
(enough clean examples; labels won't change next quarter). Then one more question: *does the gain pay for the work?*

**Slice before deciding (L9's "hardware founders").** The eval is reported per slice: English vs
**Hinglish/code-mixed**, clean vs typo-heavy, single vs multi-message. A slice can fail while the overall
score passes. If misses concentrate in a thin slice, the answer is "fix the data first", not "train now".

**Seven steps (tool-agnostic):** Define → Route + base model → Dataset → Pilot → Evaluate → Decide → Deploy & maintain.
- *Dataset* (`finetune/build_dataset.py`): drop off-day labels · settle contradictions (keep current policy) ·
  balance intents and languages (top up thin groups with labelled **synthetic** simulator examples, marked) ·
  dedupe · **same prompt format as production** · split train / val / **sealed test (1 in 5)**.
  Start ~50 clean examples, pilot, then scale toward 300.
- *Pilot* (`finetune/train_lora.ipynb`): LoRA adapter on a ~3B open model (Qwen/Llama/Gemma) with Unsloth,
  default settings; plot train vs validation loss; stop at the best validation point.
- *Evaluate* (`finetune/evaluate.py`): the **same harness** on the sealed test vs three baselines:
  base + today's prompt, production model, best earlier prompt.
- *Decide:* **ship** (passes and beats the best prompt) · **fix the data and re-pilot** (misses in a thin slice) ·
  **stop with evidence** (< 3 points after one retry). Stopping is a result, not a failure.
- *Maintain:* name every model (`reply-interpreter-ft-v1`) and log which one produced each interpretation;
  keep the loop running on top; retrain triggers: new campaign types, new creator languages, disagreement score > 10%.

**Honest prior:** at ~60 invitations × ~3 replies ≈ **~180–200 interpretations a month**, 300 clean labels
take months to collect, and Hinglish is likely to be the thin slice. The most likely Phase 8 result is
*"pipeline built, data accumulating, stop with evidence for now"*. The win, if it comes, is quality and privacy, not cost.
The nine-line Fine-Tuning Brief is filled in `finetune/BRIEF.md`.

---

## 16. Rent or own (L10, finalised in Phase 9)

**Follow one reply (data lifecycle).** Creator email → mailbox provider (rented) → our DB: raw body
(at rest, 90-day retention) → cleaning + **local redaction** (emails, phones, names → placeholders) → gateway
→ rented model sees *invite ID + brief + O + redacted reply* only → structured `Interpretation` stored → code decides.
The orchestrating code is "the road, not a stop". **What leaves:** the redacted reply text and the brief.
**What never leaves:** `max_fee`, creator email/phone, other creators' data, manager email.

**Who can say no here.** Glowleaf has no CTO/CSO/IT team. The **owner** holds all three vetoes (will it work,
where does the data go, who looks after it). That is itself the strongest argument for renting.

**Four questions: three gates and one tiebreaker, per step:**

| Step | Can the data leave? (gate) | Good enough? (gate, our eval, not leaderboards) | Who looks after it? (gate) | Cost at our volume (tiebreaker) | Verdict |
|---|---|---|---|---|---|
| Reply interpretation | **Yes, after "strip first"** (redaction). Creator replies are commercial correspondence, not secret IP; fees shown are the creator's own asks, never M. Needs business terms. | Measured in Phase 3/6: must hit ≥95% / 100% recall | Rent: provider. Own: nobody (brand manager, no ML staff) → **own fails the gate** | ~200 calls/month ≈ tens of rupees rented vs a fixed ₹ thousands/month owned | **Rent via gateway** |
| Eval judge | Test data only (synthetic + redacted) | Different family from interpreter | Rent | Runs per CI change, small | **Rent** (different provider) |
| Optional personalisation line (OFF) | Public niche info only | Guard-checked | Rent | Negligible | **Rent**, if ever enabled |
| Fine-tuned interpreter (Phase 8) | Only if a data gate ever forces it | Must beat best prompt on sealed test | Needs someone to run it: currently nobody | Far below crossover | **Not now**: build the pipeline, decide with evidence |

**Seven proofs before saying yes to a rented provider** (recorded per provider in `RENT_OR_OWN.md`):
zero-training guarantee · retention & deletion limits · data residency · SOC 2 Type II / ISO 27001 ·
access logs · incident notification SLA (24–48h) · portability & exit. A missing proof means "not yet":
switch provider through the gateway, or strip more.

**Avoiding L10's three predictable mistakes:** we don't assume "open = free" (owning needs a GPU host + a person);
we don't rent data we can't share (redaction happens before the gateway, and M is never sent);
we don't shop leaderboards (our own eval decides).

**The six ring jobs, and who does each:**

| Job | L10 analogy | Glowleaf |
|---|---|---|
| Guardrails | the bouncer | `guard.py` (pre-send) + redaction (pre-LLM) + injection framing |
| Gateway | the switchboard | Portkey (LiteLLM fallback): retries, fallback model, rate limits, budget cap; rent → own becomes a one-line change |
| Structured output | the form | Pydantic schema + provider structured-output / Instructor, 1 repair retry |
| Evaluation | the exam | our harness (`evals/`), optionally Promptfoo |
| Observability | the flight recorder | Langfuse, redacted |
| Fine-tuning tools | the training gym | Unsloth (Phase 8) |

**DPDP baseline (penalties from 13 May 2027; build to it now).** Responsibility stays with Glowleaf even when a
provider processes the data. Encryption, access control, tested backups, and **activity logs kept ≥ 1 year**
(redacted metadata: who/what/when, not email bodies). Vendor contracts flow the same safeguards down.
The opt-out suppression list is the consent mechanism (D29).

**Expected verdict:** *start rented on written terms, per step, through a gateway, with redaction first.
Own only if a data gate forces it, and only with someone to run it.*
