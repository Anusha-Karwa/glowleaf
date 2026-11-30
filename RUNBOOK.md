# Runbook

For whoever runs Glowleaf outreach on a Monday morning. Commands assume the repository root
with the virtualenv active.

## Start the service

```bash
uvicorn app.api:app --host 0.0.0.0 --port 8000
```

The worker (inbox polling, timers, outbox retries, summaries) runs inside the same process
every `POLL_SECONDS`. It needs a long-running host. Serverless functions alone cannot hold the
2-hour timers.

## Stop all creator emails immediately

Set `PAUSE_ALL_SENDS=true` in `.env` and restart. Creator emails stay **queued** in the outbox and
are not lost. Manager emails (escalations, summary) still go out. Set it back to `false` and
restart to release them.

## A run says PAUSED

The reply inbox could not be read: credentials revoked, mailbox gone, or 3 failed polls in a
row. The manager has already had a `Creator outreach paused` email. While paused, no creator
email goes out, because we might miss an opt-out. Fix the mailbox credentials. The next
successful poll resumes the run automatically. If it is still paused at the 110-minute deadline,
open invitations are escalated with reason `system_abort` and the summary still goes out.

## Find out why an invitation got its status

Open `/runs/<run_id>`. Each invitation shows its status and reason. The timeline shows every
decision with the rule that fired (for example `reply:7:counter_at_max`), the interpreted reply
and its quotes, and every email. The same data is at `GET /api/runs/<run_id>`. The
`interpretations` table keeps every reading with the interpreter name and prompt version.

## Re-send a summary

Summaries are sent exactly once per (run, manager). The key is stored before sending. To send
one again on purpose (for example, the manager deleted it), copy it from the dashboard. Do not
delete rows from `summaries` or `outbox` on a live run. That is what would cause duplicates.

## A creator emailed from a new address

The system did not act on it (sender mismatch) and escalated the invitation. If the new address
is genuine, the manager replies by hand. Update the roster before the next campaign.

## Someone asked not to be emailed

They are on the `suppression` table forever, across campaigns. To check:
`SELECT * FROM suppression WHERE email='...'`. Only remove a row if the creator themselves asks
to be contacted again, in writing.

## Restart after a crash

Just restart. Every state change is committed together with its outbox rows before any email is
sent. Queued emails are sent on the next tick under their idempotency keys, so nothing is sent
twice and nothing is lost. Tested in `tests/test_engine.py::test_crash_after_send_before_state_write_does_not_duplicate`.

## Back up and restore

The database is the single SQLite file at `DATABASE_PATH`.

```bash
sqlite3 glowleaf.db ".backup 'backup-$(date +%F).db'"
```

To test a restore, start a server on the copy and open a run's dashboard:

```bash
DATABASE_PATH=backup-2026-12-01.db WORKER_ENABLED=false uvicorn app.api:app --port 8001
```
