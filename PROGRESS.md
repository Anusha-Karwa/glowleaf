# Progress log

## Phase 0: Design (2026-11-30)

**Built:** `DESIGN.md` (outcome, five decisions, Nine Checks, pipeline-vs-agent, architecture,
state schema, edges and timers, decision table, evidence map, tool retry table, guard, kill criteria),
`DECISIONS.md` (D1–D11 adopted; D12–D28 new). Course materials kept out of the repository.

**Inspected input:** the course's input template has sheets `Creators` (C001 Riya Kapoor, S=10000,
M=14000) and `Invitations` (INV-001, Glow Serum Launch, "1 Reel and 2 Stories", 2026-12-15,
manager@example.com). Columns match the spec exactly. `post_deadline` is stored as a string, so the parser
must accept both strings and Excel dates.

**Tests:** none yet (no code by design).

**Open:** reviewer questions Q1–Q10 in the Phase 0 report. Lecture decks (L1, L4, L6–L10)
to be provided; design terminology will be aligned to them before Phase 1.

**Risks:** the 2h window will mark slow real creators NO_RESPONSE (mitigated by 24h mode + D7).
Real email-provider choice affects threading and idempotency (Q9).

## Phase 0 revision: lecture decks batch 1 (L1, L4, L6, L7, L8)

**Read the lecture decks** (kept out of the repository). `DESIGN.md` now uses each lecture's own frameworks:
- L1: the "evaluate success without looking at the AI" test; the Air Canada reason why the model writes no email.
- L4: Nine Checks rules (kill switch / sizing / boundary). Checks 07 and 08 are now honestly **PARTIAL**, with "the cut" stated. The evidence map uses L4's full seven columns plus the worst case.
- L6: three complexity signals scored (all hit → LangGraph). Five decisions in order. The retry table now names its cell in the two-question grid; suppression and inbox failures fail closed.
- L7: severity semantics, hard vs soft assertions, eval method rules.
- L8: new §13 production preview (five questions, three leaks, hard stops); new §14 lecture traceability.

## Phase 0 revision: lecture decks batch 2 (L9, L10). All decks received.

- L9 → `DESIGN.md` §15: disagreement score as alarm vs per-step eval as diagnosis; only the interpreter is a candidate; ladder; four questions; eval sliced by language/format; seven steps; honest prior that "stop with evidence" is the likely result at ~200 replies/month.
- L10 → `DESIGN.md` §16: follow-one-reply data lifecycle; the owner holds all three vetoes; per-step gates/tiebreaker table (verdict: rent via gateway, redaction first); seven proofs; six ring jobs; DPDP baseline.
- `DECISIONS.md`: D29 (retention split 90 days / 1 year), D30 (disagreement-score source).


## Scope change (reviewer, 2026-11-30)

Fine-tuning, rent-or-own and the heavier production items are course material, not required.
Focus: the core project. Open questions Q1–Q11 → defaults in `DECISIONS.md` applied.

## Phases 1–6 + demo: the core system (2026-11-30)

**Built**
- `app/roster.py`: all-or-nothing validation, every problem in one pass with sheet/row/column/fix; 22 blocking checks, 8 warnings; rejection email with fallback recipients.
- `app/policy.py`: the full decision table (rows 0–14) and timers as pure functions; per-invite caps.
- `app/cleaning.py`, `app/money.py`, `app/interpreter.py`: reply cleaning, INR parsing (k, lakh, ₹, Rs/-, words, Hinglish "hazaar", ranges, USD), rule-based reader + Claude structured-output reader, quote verification, redaction before any LLM call.
- `app/templates.py`, `app/guard.py`: deterministic emails; pre-send guard on every email.
- `app/db.py`, `app/email_provider.py`, `app/engine.py`, `app/graph.py`: SQLite with fee constraints, outbox + idempotency keys, sandbox and SMTP/IMAP providers, LangGraph per-event graph, thread routing with sender check, timers, sweeper, exactly-once summary, pause on inbox loss.
- `app/api.py`: upload page, pre-flight preview with **Start outreach**, live run dashboard, JSON API, sandbox endpoints.
- `simulator/`: 20 personas (agreeable, haggler, above-max, persistent, exclusivity, usage rights, opt-out, ghost, late, unclear→clear, unclear×2, prompt injector, audience flexer, out-of-office, deliverable changer, below standard, Hinglish, typos, multi-message, question asker).
- `evals/`: kill criteria K1–K10 checker, 194 conversation cases (28 seed + 166 generated partitions), 128 labelled replies, harness (in-process or HTTP-only), rule/Claude judge, markdown reports.
- `scripts/demo.py`: template run, broken-roster run, 20-creator campaign, timeline, summary, escalations.

**Results**
- pytest: **174 passed** (roster 33, policy 51 incl. 600 random Hypothesis conversations, interpreter 6, cleaning/money/guard 56, engine 20, campaign 5, HTTP 3).
- Interpreter (rules) on 128 labelled replies: **100% intent+fee**, **100% opt-out recall**, **100% off-brief recall**, 0 false opt-outs.
- Eval harness: **194/194** (143 Critical, 48 High, 3 Low), identical verdicts on two runs.
- 20-creator simulated campaign: every persona ends as expected; all kill criteria pass; campaign locked in 75 business minutes; summary inside the 2-hour window. Same result through a live server over HTTP.
- Bug found by the evals and fixed: no reminder after silence that followed our counter-offer (D42).

**Not done / open**
- Claude interpreter is written against the SDK but has not been run against the live API (no key in this environment). Run `INTERPRETER=claude python -m evals.run` once a key is in `.env`.
- SMTP/IMAP provider is written but untested against a real mailbox.
- Not built (out of scope): Langfuse/Portkey, load test, fine-tuning, rent-or-own write-up.

**Risks**
- The 2-hour window will mark slow real creators NO_RESPONSE (24-hour mode is a settings change; see `.env.example`).
- The rule reader is strong on the phrasings it has seen; unusual phrasing tends to fall to "unclear" (one clarification) or escalation, which is the safe direction.

## Dashboard, database and Gemini (2026-12-01)

- New Creator Studio dashboard (upload → review → launch → track), live on Vercel.
- Campaigns stored in Neon Postgres (`campaigns`, `campaign_invitations`, `campaign_emails`, `do_not_contact`); verified on the live site.
- Gemini reply reader with rule-reader safety net. On 128 labelled replies: same decision as a perfect reading 98.4%, 100% opt-out and off-brief recall, 0 false opt-outs. The rule reader alone: 100% on this set.
- `/api/process` with Gemini: 20-creator mixed campaign, all correct, about 26 s (two runs).
- Fixed: campaign clock date; opt-outs now shared across campaigns; bounded Gemini retries.
- Tests: 200 passing (including Postgres tests).
- Open: Gemini key not yet set in Vercel; graders' input format not yet received; demo video.
