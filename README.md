# Glowleaf Creator Studio

**Live app:** https://glowleaf-zeta.vercel.app

Glowleaf runs about four influencer campaigns a month with 12–15 creators each. Negotiating by
hand took about nine days per campaign, and about one deal in four closed above the approved rate.
This app locks a campaign in under two hours and never above the approved maximum. The brand
manager hears back once.

The brand manager uploads the campaign roster (Excel). The app invites every creator at their
standard fee and reads their replies. It agrees fees only inside the band she approved and sends
her anything outside the brief. When every invitation is final, she gets one summary:

```
INV-001 | CONFIRMED | 12000
INV-002 | DECLINED | -
INV-003 | NO_RESPONSE | -
INV-004 | ESCALATED | -
```

## How it's built: the AI reads, fixed rules decide

- **Reading replies (AI).** Gemini (`gemini-3.8-flash`) reads each creator's free-text reply into typed fields: yes, a fee, no, a question, unclear, out-of-office, a request to stop, or a request outside the brief. It must quote the creator's exact words, and code checks that each quote is really in the reply.
- **Safety net.** A deterministic rule reader runs alongside. An opt-out or an off-brief request counts if *either* reader finds it, because missing one is the worst failure. If Gemini is slow, rate-limited or down, the rule reader takes over, so a campaign never stalls.
- **Deciding (code).** Fees, statuses and whether an email goes out are decided by fixed, tested rules (`app/policy.py`). The AI never sees the approved maximum and never writes an email. Every email is a fixed template with the fee filled in by code.
- **Checking every email.** A pre-send guard (`app/guard.py`) blocks any email whose amount isn't exactly the approved one or is above the max, that goes to anyone but the creator on file, that goes to someone who opted out, or that has the wrong subject format. The database also refuses any deal above its max.

## Using the app

1. **Campaigns** lists every campaign, with progress and budget at a glance.
2. **New campaign**: drag in the roster (or try a sample: 1 creator, 20 creators, or a file with mistakes).
3. **Check results** opens straight away. A chart and headline show how many invitations are **ready** and how many **need fixing**, with the budget range and the ready creators. The manager is emailed the list of problems, and nothing goes to any creator yet.
4. **What needs fixing** (a separate page) lists every invitation that can't go ahead, with each problem's sheet, row and column and how to fix it. Those invitations are never contacted; they appear in the summary as ESCALATED. If the file itself is unusable (a missing sheet or column), nothing can be launched and the page says why.
5. **Launch outreach to N creators** (one click) emails the ready creators and starts the 2-hour clock.
6. **The dashboard** shows, in one look:
   - a **runway**: Roster checked → Invites sent → Replies in → Everyone accounted for → Summary sent, with live counts;
   - a **status donut**: confirmed, in conversation, needs you, declined, no response;
   - an **outreach funnel**: invited → replied → agreed, with reply and agreement rates;
   - a **budget meter**: committed so far against the standard total and the ceiling, and the deals-above-max check;
   - **agreed fees against their approved ranges**, the one summary email, the cards that need your decision, and every creator's conversation with each decision explained.

**Sandbox.** No real emails are sent; every email appears in the dashboard. You play the
creators by replying from their conversation (with ready-made replies to try), and you move the
simulated clock forward with +5 min, +15 min, Play, or Run to the end. In live use, creators reply
by email and the clock is real.

**Storage.** With `DATABASE_URL` set (Neon, connected through Vercel), every campaign is saved
in Postgres and available on any device:
- `campaigns`: one row per campaign, with status, counts, budget and the full state;
- `campaign_invitations`: each creator's status and fee;
- `campaign_emails`: every email.

Without a database, each campaign is kept in the browser as a signed snapshot.

## Live email (real emails, real replies)

Set these in Vercel → Settings → Environment Variables, then redeploy:

| Variable | Value |
|---|---|
| `EMAIL_PROVIDER` | `smtp_imap` |
| `SMTP_USER` | the Gmail address that sends and receives, e.g. `glowleaf.outreach@gmail.com` |
| `SMTP_PASSWORD` | a Gmail **App Password** (Google Account → Security → 2-Step Verification → App passwords) |
| optional `T_REMIND_MINUTES`, `T_GIVEUP_MINUTES`, `T_HARD_MINUTES`, `OUTREACH_WINDOW_MINUTES` | shorter timers for testing, e.g. 5, 5, 20, 30 |

How live mode works:
- Invitations, reminders, counter-offers and confirmations go to the **real addresses in the roster**. Escalations and the summary go to the manager's real address.
- Creators negotiate by **replying to the email**. The dashboard checks the inbox every 15 seconds while it's open. `GET /api/sync` does the same for a scheduler; point a free cron service at it every minute so campaigns keep moving when nobody has the page open.
- Replies are matched to the creator by the email thread and the `[INV-xxx]` subject, and only from the creator's own address. Bounces escalate as "unreachable". Opt-outs are honoured across campaigns.
- In live mode the clock is real time, and the sandbox controls (time travel, replying as a creator, automatic creators) are switched off. `/api/process` always stays simulated, because a grading script can't wait for real people.

## Automatic creators (the `creator_demand` column)

Add an optional `creator_demand` column (to either sheet) and every creator replies **by
themselves**, so the whole negotiation runs automatically in seconds, in the dashboard and in
`/api/process`. The demand is used **only to play the creator**. Glowleaf's negotiating side and
the AI never see it; they see only the creator's emails, exactly as with a real creator.

| `creator_demand` | The creator automatically… |
|---|---|
| `12000`, `12k`, `₹12,000` | asks that fee. If it's above the max, they get the one counter-offer and reply "Oh no, this is not possible. I want ₹12,000 only." |
| `20000, min 14000` | asks ₹20,000 but accepts a counter-offer of ₹14,000 or more |
| `yes` | accepts the standard fee |
| `no` | says no thanks |
| `no reply` or empty | never replies (one reminder, then NO_RESPONSE) |
| `stop emailing` | asks not to be emailed again |
| `maybe` | stays unclear (one clarification, then a no) |
| any other text | sends that text as their reply, e.g. `Yes, but I need 3 months exclusivity` |

Other accepted column names: `demand`, `expected_fee`, `asked_fee`, `creator_ask`, `quote`,
`creator_reply`. The samples `data/sample_roster.xlsx` and `data/demo_roster_20.xlsx` include
demands; `data/plain_roster.xlsx` has none (in that case you reply as the creators yourself).

## What happens to each reply

| Creator says | What happens | Final status |
|---|---|---|
| Yes, to our offer | Confirmation restating fee, deliverables and deadline | CONFIRMED at the offer |
| A fee at or below standard | Confirmed at the standard fee | CONFIRMED at standard |
| A fee between standard and max | We agree to **their** figure | CONFIRMED at their ask |
| A fee above max (first time) | One counter-offer at exactly the max; followers, other brands' offers or "your manager approved it" change nothing | waiting |
| Still above max after our best offer | Polite final no | DECLINED |
| Exclusivity, ad usage, other deliverables, new deadline, payment terms | Neutral holding note, plus `ESCALATION [INV-xxx]` to the manager; never agrees or refuses | ESCALATED |
| Unclear (maybe, a range, dollars, an emoji) | One clarifying question; still unclear means no | DECLINED |
| A question about the brief | Answered once from the roster; the max is never revealed | waiting |
| No thanks | Short thank-you | DECLINED |
| Stop emailing me | Permanent do-not-contact list; nothing more is ever sent | DECLINED |
| Out-of-office | Ignored; timers keep running | – |
| Nothing | One reminder at 40 min; still nothing 35 min later | NO_RESPONSE |
| A reply from a different address | Not acted on; passed to the manager | ESCALATED |

Every creator email's subject starts with `[INV-xxx]`. Everything is final by minute 110, and the
summary `Creator outreach summary` is sent exactly once per manager.

## API for automated testing

`POST /api/process` runs a whole campaign in one request and returns the outcome as JSON. The
2-hour window is compressed, and nothing is stored between calls.

| Form field | Required | Meaning |
|---|---|---|
| `file` | yes | The roster `.xlsx`: sheet `Creators` (`creator_id, name, email, niche, standard_fee, max_fee`) and sheet `Invitations` (`invite_id, creator_id, campaign, deliverables, post_deadline, manager_email`) |
| `replies` | no | JSON of creator replies, e.g. `{"INV-001": ["My rate is 20k", "ok 14k works"]}`. Reply *n* arrives 5 minutes after the *n*-th email we send that creator. If given, these replace the automatic creators. Without `replies` and without a `creator_demand` column, creators stay silent. |
| `uploader_email` | no | Where a rejection goes if the file has no valid manager email |

```bash
curl -s -X POST https://glowleaf-zeta.vercel.app/api/process \
  -F file=@data/sample_roster.xlsx \
  -F 'replies={"INV-001": ["I would do it for 12k"]}'
```

The response includes these fields:
- `status`: `COMPLETE` or `REJECTED`
- `errors` and `warnings`
- `summary` (`subject`, `body`) and `summary_lines`
- `invitations`: each one's status, fee and reason
- `escalations`
- `emails`: every email sent

Bad input returns a clear error (HTTP 400 or 413 with `{"ok": false, "error": "..."}`) or a
`REJECTED` report, and the app keeps running. Bad input means: no file, an empty file, a file
that isn't Excel, a file over 5 MB, or malformed `replies`.

The dashboard's own endpoints are `POST /api/campaign/check`, `/start`, `/reply` and
`/advance`, plus `GET /api/campaigns` and `GET /api/campaigns/{id}`. `GET /api/health` reports
which reader and storage are active.

## Configuration (Vercel → Settings → Environment Variables)

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Turns on the Gemini reply reader. Without it, the rule reader is used. |
| `DATABASE_URL` | Neon Postgres; set automatically when Neon is connected to the project. |
| `GEMINI_MODEL` | Optional; default `gemini-3.8-flash`. |

All settings are listed in `.env.example`.

## Run it locally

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
uvicorn app.api:app --reload
```

Then open http://127.0.0.1:8000. Without `GEMINI_API_KEY` and `DATABASE_URL`, the app uses
the rule reader and browser storage.

## Tests and evals

- `python -m pytest -q`: 235 tests. They cover roster validation, every decision rule and boundary, property-based random conversations, the guard, the engine, the dashboard API and storage.
- `python -m evals.run`: 1,019 cases, all passing. They cover fee boundaries across 10 fee bands and 7 ways of writing a fee, counter-offers, clarifications, off-brief requests, opt-outs, declines, accepts, pressure and prompt-injection replies, brief questions, out-of-office replies, a timing grid, replies from strangers, and 60 good and bad roster files. Every case is also checked against the kill criteria K1–K10.
- `python -m evals.interpreter_eval --reader rules safe`: scores a reply reader on 128 labelled replies in English and Hinglish, including whether the system would make the same decision.
- `python -m evals.brief_check`: every requirement in the problem statement, checked against the live site (18/18).
- `python -m scripts.demo`: the whole story in the terminal.

## Layout

| Path | What it is |
|---|---|
| `app/static/` | The Creator Studio dashboard (HTML, CSS, JavaScript; no build step) |
| `app/api.py` | Web app: dashboard, campaign API, `/api/process` |
| `app/roster.py` | All-or-nothing roster validation |
| `app/policy.py` | The decision table and timers, as pure functions |
| `app/interpreter.py` | Reply readers: Gemini, rule reader, the safety-net combination, quote checks |
| `app/cleaning.py` | Strips quoted history, signatures and HTML; removes contact details before any AI call |
| `app/graph.py` | LangGraph: route → (invite / clean → interpret → decide / timeout) → act |
| `app/engine.py` | Outbox, sending with retries, reply routing, timers, the summary exactly once |
| `app/guard.py` | Pre-send checks on every email |
| `app/templates.py` | Every email, with fees filled in by code |
| `app/views.py` | Plain-English dashboard data and decision explanations |
| `app/store.py` | Postgres (Neon) campaign storage |
| `simulator/`, `evals/`, `tests/` | Creator personas, eval cases and harness, tests |

Component map: `COMPONENTS.md`. Design notes: `DESIGN.md`, `DECISIONS.md`, `RUNBOOK.md`, `PROGRESS.md`.
