# Progress log

## Phase 0: Design (2026-11-30)

**Built:** `DESIGN.md` (outcome, five decisions, Nine Checks, pipeline-vs-agent, architecture,
state schema, edges and timers, decision table, evidence map, tool retry table, guard, kill criteria),
`DECISIONS.md` (D1–D11 adopted; D12–D28 new). Inputs copied to `data/` and `docs/brief/`.

**Inspected input:** `data/Glowleaf_Input_Template.xlsx` has sheets `Creators` (C001 Riya Kapoor, S=10000,
M=14000) and `Invitations` (INV-001, Glow Serum Launch, "1 Reel and 2 Stories", 2026-12-15,
manager@example.com). Columns match the spec exactly. `post_deadline` is stored as a string, so the parser
must accept both strings and Excel dates.

**Tests:** none yet (no code by design).

**Open:** reviewer questions Q1–Q10 in the Phase 0 report. Lecture decks (L1, L4, L6–L10)
to be provided; design terminology will be aligned to them before Phase 1.

**Risks:** the 2h window will mark slow real creators NO_RESPONSE (mitigated by 24h mode + D7).
Real email-provider choice affects threading and idempotency (Q9).

## Phase 0 revision: lecture decks batch 1 (L1, L4, L6, L7, L8)

**Added to `docs/lectures/`** (PDF + extracted text). `DESIGN.md` now uses each lecture's own frameworks:
- L1: the "evaluate success without looking at the AI" test; the Air Canada reason why the model writes no email.
- L4: Nine Checks rules (kill switch / sizing / boundary). Checks 07 and 08 are now honestly **PARTIAL**, with "the cut" stated. The evidence map uses L4's full seven columns plus the worst case.
- L6: three complexity signals scored (all hit → LangGraph). Five decisions in order. The retry table now names its cell in the two-question grid; suppression and inbox failures fail closed.
- L7: severity semantics, hard vs soft assertions, eval method rules.
- L8: new §13 production preview (five questions, three leaks, hard stops); new §14 lecture traceability.

**Still awaiting:** L9 (fine-tuning) and L10 (rent or own), plus any other decks.
