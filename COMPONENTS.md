# Component map

How Glowleaf Creator Studio is put together, and which part delivers each requirement in the
problem statement.

## The map

```mermaid
flowchart TB
    M([Brand manager]) -->|uploads roster .xlsx| UI
    G([Automated grader / script]) -->|POST /api/process| ONE

    subgraph WEB["Web app: Vercel (app/api.py)"]
        UI["Creator Studio dashboard<br/>app/static/"]
        CAMP["Campaign API<br/>/api/campaign/check · start · reply · advance"]
        ONE["One-shot API<br/>app/oneshot.py"]
        UI --> CAMP
    end

    CAMP --> VAL
    ONE --> VAL
    VAL["1. Roster validator<br/>app/roster.py"] -->|any problem| REJ["Rejection email to manager<br/>nothing sent to creators"]
    VAL -->|clean| ENG

    subgraph CORE["Outreach engine (app/engine.py)"]
        ENG["2. Engine loop: tick()<br/>read replies · fire timers · retry outbox · send summary"]
        subgraph AGENT["3. Per-invitation agent: LangGraph (app/graph.py)"]
            direction LR
            R{event} -->|start| INV[send invite]
            R -->|reply| CL[clean reply<br/>cleaning.py] --> AI[read reply<br/>interpreter.py] --> DEC[decide<br/>policy.py]
            R -->|timer| TO[reminder / give up<br/>policy.py]
            INV --> ACT[act]
            DEC --> ACT
            TO --> ACT
        end
        ENG --> R
        ACT --> TPL["4. Email templates<br/>templates.py"] --> GRD["5. Pre-send guard<br/>guard.py"] --> OUT["6. Outbox<br/>idempotent sends"] --> MAIL["Mailbox<br/>email_provider.py"]
    end

    AI <-->|reads only| GEM["Gemini gemini-3.8-flash<br/>+ rule reader safety net"]
    ENG --> SUM["Escalation emails + one summary<br/>to the manager"]
    CAMP <--> DB[("Neon Postgres<br/>app/store.py")]
    CAMP --> VIEW["Plain-English dashboard data<br/>app/views.py"]
```

## Components

| # | Component | File | What it does | Brief requirement it delivers |
|---|---|---|---|---|
| 1 | **Roster validator** | `app/roster.py` | Reads both sheets and checks every row in one pass: missing sheet or column, unknown creator, missing or invalid emails, bad fees, bad dates, duplicates, empty brief. Lists every problem with sheet, row, column and fix. | "If the file is incomplete or doesn't make sense… the manager should be told clearly what's wrong, and nothing should go out to creators." |
| 2 | **Engine loop** | `app/engine.py` | The loop that runs the campaign. Each tick it reads new replies and routes them to the right invitation (thread headers, then `[INV-xxx]`, and the sender must be the creator on file). It also fires timers, retries failed emails, and sends the summary once everything is final. | "Hear back once", "every creator confirmed or clearly accounted for", "within two hours" |
| 3 | **Per-invitation agent** | `app/graph.py` (LangGraph) | One state machine per invitation: send invite → wait → (reply: clean → read → decide) or (timer: reminder / give up) → act → wait again, until final. Hard caps: 5 emails, 1 counter-offer, 1 clarification, 1 reminder, 8 AI reads. | The whole negotiation |
| 3a | **Reply cleaner** | `app/cleaning.py` | Strips quoted earlier emails, signatures, HTML and footers. Removes phone numbers and emails before any AI call. | "Creators reply in their own words" |
| 3b | **Reply reader (the AI step)** | `app/interpreter.py` | Gemini reads the reply into typed fields: yes, a fee, no, question, unclear, out-of-office, opt-out, off-brief requests, each with the creator's exact words. Code checks every quote is really in the reply. A rule reader runs alongside: an opt-out or off-brief request counts if either finds it, and if Gemini fails or is slow the rule reader takes over. | Understanding replies; spotting exclusivity and ad-usage asks; spotting "don't email me" |
| 3c | **Decision rules** | `app/policy.py` | Pure, tested rules. Offer the standard fee. Agree to an ask between standard and max. One counter at exactly the max. A polite no after that. Escalate off-brief asks. Clarify once, then treat as a no. One reminder, then no response. Opt-out means never again. | Every rule in "Constraints" |
| 4 | **Email templates** | `app/templates.py` | Every email is fixed text. Fees are filled in by code, never written by the AI. Creator subjects start `[INV-xxx]`; manager subjects are `ESCALATION [INV-xxx]` and `Creator outreach summary`. | Subject formats; summary line format |
| 5 | **Pre-send guard** | `app/guard.py` | Checks every email before it leaves. The amount must be exactly the approved one and never above the max. It must go to the creator on file, never to an opted-out address. The subject format must be right, the holding note must be neutral, and caps must hold. A blocked email goes to the manager instead. | "Must not go beyond max", "not emailed again", "neither agree nor turn it down" |
| 6 | **Outbox** | `app/engine.py`, `app/db.py` | Every email is recorded before it's sent, under a unique key, so a crash or retry never sends twice. The summary is sent exactly once per manager. | "Hear back once" |
| 7 | **Mailbox** | `app/email_provider.py` | Sandbox mailbox for the demo and testing, so every email appears in the dashboard. An SMTP/IMAP provider is included for real email. | "Creators are reachable by email only" |
| 8 | **Dashboard** | `app/static/`, `app/views.py` | Upload → review → launch → track. Shows status counts, budget, "needs your decision" cards, each creator's conversation with every decision explained, the manager's inbox and an activity log. | "She should not have to wonder who is still being chased" |
| 9 | **Campaign storage** | `app/store.py` (Neon), `app/snapshot.py` | Saves each campaign, its creators and every email in Postgres. Keeps a shared do-not-contact list so opt-outs hold across campaigns. Without a database, campaigns are kept in the browser as signed snapshots. | Campaigns on any device; "not emailed again" across campaigns |
| 10 | **One-shot API** | `app/oneshot.py` | Runs a whole campaign in one request (roster + scripted replies in, summary and every email out), with a 25-second AI time budget so automated callers don't time out. | Automated grading |

## How it's tested

| Layer | File | What it proves |
|---|---|---|
| Unit and property tests | `tests/` (200) | Every validation error, every decision rule and boundary (max, max + 1, T_REMIND − 1 s…), 600 random conversations with no deal above max and no email after opt-out, the guard, crash/restart with no duplicates, the dashboard API, Postgres storage |
| Kill criteria | `evals/kill_criteria.py` | The 10 things that must never happen (K1–K10), checked after every run |
| Conversation evals | `evals/run.py`, `evals/cases/` | 194 cases (fee boundaries, counter-offers, clarifications, timers, prompt injection); latest run 194/194 |
| Reply-reader evals | `evals/interpreter_eval.py` | 128 labelled replies (English and Hinglish). Gemini + rules makes the same decision as a perfect reading 98.4% of the time, with 100% opt-out and off-brief recall |
| Requirement check, live | `evals/brief_check.py` | Each requirement in the problem statement tested against the live site through its public API; latest run **18/18** |
| Simulated creators | `simulator/` | 20 creator personas (haggler, exclusivity, opt-out, ghost, Hinglish, prompt injector…) for end-to-end runs |
