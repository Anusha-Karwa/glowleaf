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
