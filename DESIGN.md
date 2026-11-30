# Glowleaf Creator Outreach Agent: Design (Phase 0)

> Status: **DRAFT, awaiting review.** No application code has been written.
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

| # | Check | Verdict | One-line defence |
|---|---|---|---|
| 01 | Problem real? | Yes | 9 days to lock vs a launch window of days; 25% overpay is real money (≈ ₹1–4k per bad deal on the sheet's S/M spread). |
| 02 | Workflow repeated? | Yes | 4 campaigns × 12–15 creators every month, same steps each time: offer → read reply → decide → reply. |
| 03 | Input available? | Yes | Structured roster (Excel, fixed template) plus creator replies by email. Nothing has to be scraped or guessed. |
| 04 | Output valuable? | Yes | A locked campaign inside the launch window and zero over-max deals; the manager gets her days back. |
| 05 | Impact measurable? | Yes | Each metric in §2.5 comes straight from timestamps and the summary lines; overpay is a code check against `max_fee`. |
| 06 | ROI worth it? | Yes | ~200 LLM interpretations/month on a cheap model costs a few hundred rupees; manager time and overspend saved are orders of magnitude larger (quantified in `PRODUCTION.md`, Phase 7). |
| 07 | Failure risk OK? | Yes, *with guards* | Worst failures (overpay, emailing an opt-out, committing to terms) are blocked in deterministic code, a pre-send guard and DB constraints, not in the prompt. |
| 08 | Judgement protected? | Yes | Off-brief terms (exclusivity, ad usage, deliverable/deadline/payment changes) are where a human sits, by design. The system never agrees or refuses; it escalates. |
| 09 | Owner clear? | Yes | Brand manager owns every escalation and the 10% audit. Owner owns the fee caps in the sheet. Engineering owns the guard, caps and kill switch (`RUNBOOK.md`). |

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

That profile (simple tools, stateful looping control flow, long waits) is what **LangGraph** is for:
typed shared state, explicit conditional edges, and a checkpointer that persists each invitation's
graph between events. An agent that picks its own tools would add risk (the model could choose
to "send counter-offer") and buy no capability, because there is no open-ended choice of tool here.

**Model judges, code decides.** The LLM's only output is a typed `Interpretation` (§9). It never sees
`max_fee`, never chooses a template, never writes a word of any email.

> Fallback note: if LangGraph's checkpointer proves awkward for timer-driven wake-ups, the same graph
> can run as a hand-rolled state machine over the same `InvitationState` table. The policy, guard
> and tests don't change. Any switch gets recorded in `DECISIONS.md`.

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

The model fills these fields. **Code** decides whether the evidence is enough.

| Question | Field | Sufficient when (checked in code) | If unanswered / fails check |
|---|---|---|---|
| Wants out of all email? | `opt_out: bool`, `opt_out_quote` | quote is a verbatim substring of cleaned reply | false |
| What do they want? | `intent ∈ {accept, counter, decline, question, unclear, auto_reply}` | valid enum | unclear |
| What fee? | `asked_fee_inr: int\|null`, `fee_is_range`, `fee_currency`, `fee_quote` | int present for counter, quote verified, currency INR, not range | unclear |
| Accepting *our* number? | `accepts_current_offer: bool`, `accept_quote` | true only with verified yes-quote and no condition | not a deal |
| Anything off-brief? | `off_brief_requests: [{type, quote}]`, type ∈ {exclusivity, content_usage_rights, deliverable_change, deadline_change, payment_terms, other} | each quote verified | none (but see recall target: 100%) |
| Brief question? | `question_topic ∈ {deadline, deliverables, campaign, product, other, none}` | enum | none |
| Model doubt | `confidence ∈ {high, medium, low}`, `notes` | low → unclear | — |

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

Backoff: 1s, 2s, 4s + jitter, max 4 tries (scaled clock in tests).

| Tool | Transient (timeout, 429, 5xx) | Permanent | Downstream depends? | Rule |
|---|---|---|---|---|
| `send_creator_email` | Retry ×4, then `pending_send`, re-check next tick | Bounce / invalid address: no retry | Yes; human can fix address | Retry then queue; permanent → ESCALATED `unreachable` |
| `fetch_new_replies` | Retry, then skip this poll cycle | Auth revoked / inbox gone | Yes; no substitute | **Abort run, pause all creator sends** (we can't see opt-outs), alert manager |
| `interpret_reply` | Gateway retry + fallback model (2nd provider) | Schema invalid after repair | Yes; human can judge | ESCALATED `interpreter_failure`. Never treated as "unclear" |
| `send_manager_escalation` | Retry ×4, then queue | Invalid manager address → `FALLBACK_MANAGER_EMAIL` + dashboard | No (invite already final) | Never blocks other invites |
| `send_manager_summary` | Retry ×4, then queue + alert | Fallback address | It's the deliverable | Idempotent; retry until sent; never twice |
| `send_validation_report` | Retry ×4 | Fallback chain (file managers → uploader → env fallback) + shown on upload page | No creator email ever depends on it | Run stays REJECTED regardless |
| `update_invitation_state` | Retry | Constraint violation (e.g. fee > max) | Everything | **Abort that action, send nothing**, ESCALATED `guard_block` |
| `add_to_suppression` | Retry | DB failure | Yes (K2) | If it can't be written, **pause sends for that address** and escalate |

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

---

## 12. Requirement traceability (S1–S25 → enforced in → tested by)

Full table in the build spec §3.1. Phase 1 adds `evals/traceability.yaml` mapping every S-rule to
test IDs. CI fails if any S-rule has no passing test.
