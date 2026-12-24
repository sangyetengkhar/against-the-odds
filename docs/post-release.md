# After the v2.0.0 release: monitoring and follow-ups

Version 2 went live on 24 December 2026 (release record: [release checklist](release-checklist.md),
10.12). This page covers the first week's monitoring and the two follow-up switches that are still
off: football data synchronisation and the trusted proxy hop. Neither switch changes without the
owner's approval.

## 1. Seven-day monitoring (24-31 December 2026)

The API runs on one free Render instance. Free instances **spin down after about 15 minutes
without requests** and start again on the next request, which then takes up to about a minute.
Every start is a new process, so `uptimeSeconds` in `/api/health` starts again from zero. That is
normal. The aim of the checks is to tell these sleep/wake cycles apart from real crashes.

### Daily check (about 5 minutes)

1. Health, twice, about two minutes apart:

   ```bash
   curl -s https://against-the-odds-api.onrender.com/api/health
   ```

   Expected: `"status":"ok"`, `"database":"ok"`, `"lastError":null`, and the second
   `uptimeSeconds` about 120 higher than the first (the same process kept running). If the first
   call took close to a minute, the instance was asleep and has just woken: also normal.
2. Render, service page:
   - **Events:** no deploys you did not start, and no failed instance or out-of-memory entries.
   - **Logs** (last 24 hours): search for `error`, `Traceback`, `exited`, `memory` and
     `sync failed`. Expected: only Uvicorn's startup lines (`Started server process`,
     `Application startup complete`) and Render's own `==>` lines.
3. The app: open <https://againsttheodds.vercel.app>, a match and its analysis. Signed in: the
   predictions page.
4. Write one line in the table below.

Once during the week: the Neon project's usage (compute hours well within the free 100 a month,
storage and transfer small) and Render's billing page (still $0, no card on file).

### Sleep/wake or crash?

| Observation | Meaning | Action |
| --- | --- | --- |
| Slow first response after a quiet period; `uptimeSeconds` small; startup lines in the log with no error before them | Normal spin-down and wake-up | None |
| `uptimeSeconds` reset although the API was used in the last 15 minutes | Unexpected restart | Read the log lines just before the new startup lines |
| Events shows a failed instance or out-of-memory entry, or the log shows `exited` or a `Traceback` | Crash | Record the time and the safe log line; see "When to act" |
| `"database":"unavailable"` (HTTP 503) | Database not reachable (Neon waking, or an outage) | Check again after a minute; if it persists, check Neon's status page |
| `lastError` set, or `sync failed` in the log | Unexpected while sync is off | Investigate: nothing should contact the provider |
| Many HTTP 5xx answers | Fault | See "When to act" |
| Login answers 429 for several people at once | The shared login limit (20 per 15 minutes, see section 3) | Note it; it resets within 15 minutes |
| Matches marked as possibly out of date | Expected while sync is off | None |

### When to act

- A single unexplained restart: record it and keep watching.
- Two or more crashes in a day, any out-of-memory entry, or 5xx errors users notice: stop and
  decide with the owner. A hotfix goes through a reviewed pull request to `main`. Rolling back to
  version 1 stays possible during this week (release checklist, section 9; the
  `hotfix/restore-v1-2` branch is kept for it).

### Log

| Date | Health | Same process after 2 min | Events and logs | App | Notes |
| --- | --- | --- | --- | --- | --- |
| 24 Dec | ok/ok | yes | release deploy only; no errors | ok | release day, acceptance test passed |
| 25 Dec | | | | | |
| 26 Dec | | | | | |
| 27 Dec | | | | | |
| 28 Dec | | | | | |
| 29 Dec | | | | | |
| 30 Dec | | | | | |
| 31 Dec | | | | | review: close the monitoring period |

At the end of the week, if nothing needed action:
- record the result;
- decide whether to keep `hotfix/restore-v1-2` (deleting it needs approval);
- and decide whether to keep both pre-release restore points. Keeping them costs nothing on the
  free plan.

## 2. Football data usage rights (before synchronisation is switched on)

Production synchronisation is off (decision D4). It is switched on only after the usage rights
are confirmed. The provider review ([football-data providers](football-data-providers.md),
licensing section) lists the open points, R1-R4; issue #5 tracks them.

Next steps (owner, signed in at football-data.org; no paid plan):

1. **Key and plan.** On the account page, confirm the key the API uses is this account's key and
   the plan is the free one. Terms 2.3 tie a key to one application and, on the web, one domain.
   Confirm production is the application the key is used for. Development does not sync
   (decision D3), so the shared key is not used from development.
2. **Terms.** Re-read the terms and note their date (1 June 2018 when last checked on 24 December
   2026). Note any change.
3. **If anything is unclear, ask the provider in writing** and keep the answer. A suggested
   message (send it from the owner's own address):

   > Against the Odds (againsttheodds.vercel.app) is a free, non-commercial portfolio web app
   > that shows Premier League fixtures and results from your free plan, with attribution, and
   > lets signed-in users record their own predictions. The server fetches the season at most
   > once an hour and stores it in its own database as a cache; the browser never calls your
   > API. Is this use within your terms for the free plan, and does one key for this one
   > deployed application satisfy section 2.3? May the app show the club crests your API
   > links to, or should it use its own text initials instead?

4. **Record the result** in the provider review: the date, what was checked and the answer. Then
   decide:
   - R1, crests: keep them, or switch to the text initials the app already has;
   - D4, synchronisation: switch it on, or keep it off.

Switching on (only after step 4, with approval) is release checklist 8.1:
- a one-line `render.yaml` change on a `hotfix/*` branch;
- a reviewed pull request to `main` with green checks;
- the same change on `develop`.

Then verify that `GET /api/matches` has a fresh `lastSyncedAt`, and that the log has no
`sync failed` line. If the sync fails, the saved data keeps being served with a warning; set it
back to `"false"` and investigate.

## 3. Render's proxy and the login rate limit

With `TRUSTED_PROXY_HOPS=0`, the API counts every registration and login attempt against the
address of Render's proxy, so all users share one counter (20 attempts per 15 minutes). With `1`,
it uses the client address that Render's proxy reports, which is the intended behaviour. It must
not be set to `1` until two facts are confirmed:

- **(a)** Render appends exactly one `X-Forwarded-For` entry, the real client address, after
  anything the client sent.
- **(b)** Two different networks are counted separately.

Before the release, this was to be measured on version 1 (checklist 4.5). That is no longer
possible, because version 1 is gone and version 2 with `0` ignores forwarded headers. What is
known: on version 1, a spoofed header did not give the same client a fresh counter. (b) was not
checked.

Next steps (each needs approval; nothing here changes production):

1. **Measure on a temporary free service** (preferred; production is untouched):
   - Create a throwaway free Render web service in the same region that only echoes the request
     headers it receives. No database, no secrets.
   - From one network, send a request without `X-Forwarded-For`, then one with
     `X-Forwarded-For: 203.0.113.7`.
   - Pass for (a): the first shows one entry, your address. The second shows `203.0.113.7`
     followed by your address, so the last entry is always the real client.
   - From a second network (a phone hotspot), repeat the first request. Pass for (b): a different
     address.
   - Delete the service afterwards. This is how the build was validated before the release (5.12).
2. **Or a short measured trial on production** (checklist 8.2): set `"1"`, run the three requests
   from 4.5 against version 2 straight away, and set `"0"` again if any check fails.
3. **Switch** (after step 1 or 2 passes, with approval): a one-line `render.yaml` change, through
   the same reviewed hotfix route as the sync switch. Then repeat the 4.5 requests against
   production: a spoofed header must not get a fresh counter, and the hotspot must start with its
   own.

Until then, the shared limit is a usability limitation, not a security weakness. Every guess
still counts against the limit, so accounts are no easier to guess.
