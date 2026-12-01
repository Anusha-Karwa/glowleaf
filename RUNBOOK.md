# Runbook

For whoever looks after Glowleaf Creator Studio.

## Where it runs

- **App:** Vercel project `glowleaf`, deployed automatically from the `main` branch on GitHub.
  Live at https://glowleaf-zeta.vercel.app.
- **Database:** Neon Postgres, connected to the Vercel project (`DATABASE_URL`).
- **Reply reader:** Gemini (`GEMINI_API_KEY` in Vercel), with the rule reader as a safety net.

## Check it's healthy

Open `https://glowleaf-zeta.vercel.app/api/health` and check two fields:
- `interpreter` should start with `gemini:` (if it says `rules-v1`, the Gemini key is missing);
- `storage` should say `database`.

## Change a setting or rotate a key

Vercel → project `glowleaf` → Settings → Environment Variables. Edit the value, then redeploy
(Deployments → latest → Redeploy). The new value only applies to deployments made after the
change.

## Gemini is down or rate-limited

Nothing to do. Each reply falls back to the rule reader within seconds, and the campaign carries
on. The reading used is recorded in each decision's notes. If it persists, check the key's quota
in Google AI Studio.

## The database is down

The dashboard shows "Can't reach the campaign database" and the app keeps running. Check the
Neon project's status. `/api/process` doesn't use the database, so automated tests are
unaffected.

## Find out why an invitation got its status

Open the campaign in the dashboard and click the creator. The conversation shows every email,
every reply, and each decision in plain English with how the reply was read. In Neon, the
`campaign_invitations` and `campaign_emails` tables hold the same data.

## Someone asked not to be emailed

Their address goes on the shared `do_not_contact` table in Neon, and nothing more is ever sent to
them, in any campaign. A later roster that includes them shows a warning, and they're marked
declined without being emailed. Only remove a row if the creator asks, in writing, to be
contacted again.

## Remove a campaign

Delete it from the dashboard. Rejected files have a "Remove from list" button. Or send
`DELETE /api/campaigns/{id}`. The database removes its invitations and emails with it.

## Roll back a bad deploy

Vercel → Deployments → pick the last good one → Promote to Production.
