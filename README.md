# Glowleaf Creator Outreach

The brand manager uploads a campaign roster (Excel). The system emails every creator the
standard fee and reads their replies. It negotiates only inside the approved fee band and
sends anything outside the brief to the manager. Within two hours she gets **one** summary:

```
INV-001 | CONFIRMED | 12000
INV-002 | DECLINED | -
INV-003 | NO_RESPONSE | -
INV-004 | ESCALATED | -
```

**The model judges, the code decides.** The only AI step turns a creator's free-text reply into
typed fields with verbatim quotes. Fees, statuses and whether an email goes out are decided in
pure Python (`app/policy.py`), checked again by a pre-send guard (`app/guard.py`), and enforced
by database constraints. The model never sees `max_fee` and never writes an email.

## Setup (under 10 commands)

```bash
python3 -m venv .venv
```

```bash
. .venv/bin/activate
```

```bash
pip install -r requirements-dev.txt
```

```bash
cp .env.example .env
```

```bash
python -m pytest -q
```

```bash
python -m scripts.demo
```

```bash
uvicorn app.api:app --reload
```

Then open http://127.0.0.1:8000, upload `data/sample_roster.xlsx` (or
`data/demo_roster_20.xlsx`, written by the demo), check the pre-flight preview, and click
**Start outreach**. With the default `TIME_SCALE=60`, the 2-hour window takes about 2 minutes.
In sandbox mode, replies are sent with `POST /sandbox/inbound` or by the simulator.

To use Claude for reading replies, put `ANTHROPIC_API_KEY` in `.env`. Without a key, a
deterministic rule-based reader is used. It scores 100% on the labelled set in
`evals/cases/interpretation.yaml`.

## The dashboard

Open the app and you get **Glowleaf Creator Studio**:

1. **Campaigns**: every campaign you've run in this browser, with progress and budget at a glance.
2. **New campaign**: upload the roster (or a sample). The whole file is checked first. If anything is wrong, you see every problem with its row and how to fix it, the manager is emailed the same list, and **no creator is contacted**.
3. **Review**: when the file is clean, you see each creator, their standard fee and approved maximum, the budget range, and the exact first email. Nothing has been sent yet.
4. **Launch & track**: invitations go out and the 2-hour clock starts. The dashboard shows:
   - who is confirmed, in conversation, needs your decision, declined or silent;
   - the budget committed so far, and a check that no deal is above its approved maximum;
   - each creator's full conversation, with every decision explained in plain English;
   - your inbox (escalations and the one summary), and an activity log.

**Sandbox mode.** No real emails are sent. You play the creators by replying from their conversation, and you move the simulated clock forward (+5 min, +15 min, Play, or Run to the end). In live use, creators reply by email and the clock is real.

Each campaign is kept in the browser as a signed snapshot that is sent with every action. That makes the dashboard work reliably on Vercel without a database, and any edit to the snapshot is rejected.

## API for automated testing

`POST /api/process` runs a whole campaign in one request and returns the outcome. The 2-hour
window is compressed, and nothing is stored between calls. This is the endpoint to point a test
script at, and it works on Vercel.

| Field (multipart form) | Required | Meaning |
|---|---|---|
| `file` | yes | The roster `.xlsx` (sheets `Creators` and `Invitations`, template columns) |
| `replies` | no | JSON of scripted creator replies, e.g. `{"INV-001": ["My rate is 20k", "ok 14k works"]}`. Reply *n* arrives 5 minutes after the *n*-th email we send that creator. Invitations without replies stay silent. |
| `uploader_email` | no | Where a rejection goes if the file has no valid manager email |

```bash
curl -s -X POST https://<your-app>.vercel.app/api/process \
  -F file=@data/sample_roster.xlsx \
  -F 'replies={"INV-001": ["I would do it for 12k"]}'
```

The response is JSON with `status` (`COMPLETE` or `REJECTED`), `errors`, `warnings`, `summary`
(`subject` + `body`), `summary_lines`, `invitations` (status, fee, reason), `escalations`, and
every email sent (`emails`). Bad input (no file, empty file, not Excel, file over 5 MB, malformed
`replies`) returns a clear error (HTTP 400/413, `{"ok": false, "error": "..."}`) or a `REJECTED`
report, and the app keeps running.

Other endpoints: `GET /api/health`, `POST /api/upload` (`?confirm=true` to start immediately),
`GET /api/runs`, `GET /api/runs/{id}`, `POST /api/runs/{id}/start`.

## What happens to each invitation

| Creator says | System does | Final status |
|---|---|---|
| Yes (to our offer) | Confirmation email restating fee, deliverables, deadline | CONFIRMED at the offer |
| A fee ≤ standard | Confirms at the standard fee (D2) | CONFIRMED at S |
| A fee between standard and max | Agrees to **their** figure | CONFIRMED at the ask |
| A fee above max (first time) | One counter-offer at exactly the max; claims about followers or other offers are ignored | waits |
| Still above max after the counter | Polite final no | DECLINED |
| Exclusivity, ad usage, deliverable/deadline/payment changes | Neutral holding note to the creator and an `ESCALATION [INV-xxx]` email to the manager; neither agrees nor refuses | ESCALATED |
| Unclear (maybe, a range, dollars…) | One clarification; still unclear → polite close | DECLINED |
| A question about the brief | Answered once from the sheet; the max fee is never revealed | waits |
| "Stop emailing me" | Added to a permanent suppression list; nothing more is sent, ever | DECLINED |
| Nothing | One reminder at 40 min; still nothing 35 min later | NO_RESPONSE |
| Out-of-office | Ignored; timers keep running | (as above) |

A bad file (missing sheet, unknown creator, creator without email, invitation without manager
email, and 15 other checks) is rejected as a whole. The manager gets an itemised
`Roster upload rejected: n problem(s) found` email and **no creator is contacted**.

## Layout

| Path | What it is |
|---|---|
| `app/roster.py` | All-or-nothing roster validation, every problem in one pass |
| `app/policy.py` | The decision table and timers, as pure functions |
| `app/interpreter.py` | Reply reading: rule-based or Claude structured output, plus quote verification |
| `app/cleaning.py` | Strips quoted history, signatures, HTML; redacts contact details before any LLM call |
| `app/graph.py` | LangGraph: route → (invite / clean → interpret → decide / timeout) → act |
| `app/engine.py` | Outbox, sending with retries, inbox routing, timers, summary exactly once |
| `app/guard.py` | Pre-send guard: amounts, recipients, subjects, suppression, caps, neutral holding notes |
| `app/templates.py` | Every email, deterministic; fees filled by code |
| `app/api.py` | Upload page, pre-flight preview, run dashboard, JSON API, sandbox endpoints |
| `simulator/` | 20 scripted creator personas and a campaign driver (in-process or over HTTP) |
| `evals/` | Kill criteria K1–K10, 194 conversation cases, 128 labelled replies, harness and report |
| `tests/` | 174 pytest tests, including Hypothesis property tests |

## Evals

```bash
python -m evals.run                  # all 194 conversation cases, report in evals/reports/
```

```bash
python -m evals.run --suite critical --twice
```

To run the same cases through the public HTTP API only, start a server with
`MODE=sandbox CLOCK=manual WORKER_ENABLED=false` and add `--base http://127.0.0.1:8000`.

## Design documents

- `DESIGN.md`: outcome, pre-build decisions, architecture, state, decision table, evidence map, retry table, kill criteria
- `DECISIONS.md`: every ambiguity in the brief and the default taken
- `RUNBOOK.md`: how to pause, resume, re-send or investigate a run
- `PROGRESS.md`: what was built in each phase and the test results
