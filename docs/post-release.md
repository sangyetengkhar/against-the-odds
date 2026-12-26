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
| 24 Dec | ok/ok | yes | release deploy only; no errors | ok | release day, acceptance test passed; docs merge 1817e3a skipped by Render (no deploy); 11:52 UTC still the release process, one startup in the logs, no error lines |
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

Reviewed again on 24 December 2026 after the release: the terms (still dated 1 June 2018),
pricing, coverage and API documentation. The results, with what is confirmed and what is still an
assumption, are in the provider review ("Usage review after the release"). In short: the app's
use of fixtures and results is what the free plan offers, attribution is compliant, and nothing
forbids the cache while subscribed; the crests need the clubs' consent (terms 9.2), and storage,
derived forecasts and a separate development key are not addressed by the terms.

Next steps (owner; no paid plan):

1. **Key and plan.** Sign in at football-data.org (the sign-in asks for the API token itself, so
   only the owner can do this). Confirm the plan is the free one and the key is the one Render
   uses (compare it on screen; never paste it anywhere else). Terms 2.3 tie a key to one
   application and, on the web, one domain; production is that application. Development does not
   sync (decision D3).
2. **Ask the provider in writing** and keep the answer. A suggested message (send it from the
   owner's own address to info@football-data.org, the contact in the terms):

   > Subject: Free-plan usage question: Against the Odds
   >
   > Hello,
   >
   > I run Against the Odds (https://againsttheodds.vercel.app), a free, non-commercial
   > portfolio web app. Its server uses my free-plan key to fetch the current Premier League
   > season at most once an hour, plus occasional head-to-head requests, and stores the results
   > in its own database as a cache. The browser never calls your API, the key stays on the
   > server, and every page shows "Football data provided by the Football-Data.org API".
   > Signed-in users record their own score predictions, and the app shows a statistical
   > forecast computed from the stored results.
   >
   > Could you confirm:
   > 1. that keeping the fetched data in the app's own database as a cache is acceptable while
   >    the subscription is active (removing it if the subscription ends, as in 9.1);
   > 2. that showing forecasts derived from the data is within the terms;
   > 3. whether I may register a separate free key for local development of the same
   >    application (2.3), or should use no key in development;
   > 4. whether head-to-head data and earlier seasons are available on the free plan;
   > 5. that I am right to read 9.2 as meaning crest images need the clubs' consent, so the app
   >    should show text initials instead.
   >
   > Thank you.

3. **Record the result** in the provider review: the date, what was checked and the answer. Then
   decide:
   - R1, crests: the recommendation is the text initials the app already has (a small,
     reviewed frontend change); the provider cannot grant the clubs' rights;
   - D4, synchronisation: switch it on, or keep it off.

Switching on (only after step 3, with approval) is release checklist 8.1:
- a one-line `render.yaml` change on a `hotfix/*` branch;
- a reviewed pull request to `main` with green checks;
- the same change on `develop`.

Then verify that `GET /api/matches` has a fresh `lastSyncedAt`, and that the log has no
`sync failed` line. If the sync fails, the saved data keeps being served with a warning; set it
back to `"false"` and investigate.

## 3. Render's proxy and the login rate limit

With `TRUSTED_PROXY_HOPS=0`, the API counts every registration and login attempt against the
connection's peer, a Render-internal address, so all users share one counter (20 attempts per
15 minutes).

### Measured on 24 December 2026 (issue #20)

A temporary free Render web service measured what reaches an application. It matched production
where it matters: Python 3, Virginia, free plan, an `onrender.com` address. It had no database,
no environment variables and no credentials. It echoed only the forwarding headers and the
connection's peer address, logged nothing, and was deleted the same day. Requests came from two
independent networks: a home broadband connection, and Render's own datacenter (the service
calling its own public address). Addresses were compared and recorded only as labels (client,
spoofed, private, Cloudflare). The observed headers were then passed through V2's own
`client_address()` for 0-4 hops.

Both networks gave identical results, and 20 repeated requests all had the same shape:

| What | Observed |
| --- | --- |
| Connection peer | a private, Render-internal address |
| `X-Forwarded-For` reaching the app | one header: `<what the client sent>, <client>, <Cloudflare edge>, <private Render address>` |
| Client-sent `X-Forwarded-For` (one entry, two entries, two header lines, malformed text) | merged into that one header, always to the left of the real client |
| Spoofed `CF-Connecting-IP` | refused by Cloudflare (403) |
| Spoofed `X-Real-IP`, `True-Client-IP`, `Forwarded` | not used by V2; `True-Client-IP` and `CF-Connecting-IP` arrive set to the real client |
| `X-Forwarded-Proto` | `https` |

What V2 would count:

| `TRUSTED_PROXY_HOPS` | Counted address | Client can choose it? |
| --- | --- | --- |
| 0 (now) | the Render-internal peer, shared by everyone | no |
| 1 (the earlier plan) | a Render-internal address, still shared by everyone | no |
| 2 | a Cloudflare edge address, shared by many visitors | no |
| **3** | **the real client** | **no**: whatever the client sends stays to its left |
| 4 | the last entry the client sent itself | yes |

Conclusions:

- Render adds three entries, not one, so `1` would change nothing and `3` is the correct value.
- Each network was counted as its own address at 3 hops.
- The earlier check on version 1 (M5: a spoofed header did not get a fresh counter) passed for
  the wrong reason: version 1's `trust proxy 1` counted the Render-internal address, which all its
  users shared as well.

Not covered:
- No IPv6 client was available; an IPv6 client should appear in the same position, and the
  limiter groups IPv6 addresses by /56.
- Requests that reach Render without passing through Cloudflare were not tested; Render documents
  no such route. If one existed, a client could choose its counted address at 3 hops. That would
  weaken only the login limit, never authentication.
- Render does not document this routing, so it could change. Re-check after a Render networking
  change or before adding a custom domain.

### Recommended production change (needs approval)

Set `TRUSTED_PROXY_HOPS` to `"3"` (release checklist 8.2) through the reviewed hotfix route:
- the one-line `render.yaml` change and the expected value in `tests/test_render_blueprint.py`;
- a pull request to `main` with green checks, which deploys (a short restart);
- the same change on `develop`.

Straight after the deploy, send three empty login bodies (each is refused with 400, but counted;
no account is involved):
1. a plain one;
2. one with `X-Forwarded-For: 203.0.113.7`: `RateLimit` `remaining` must go down by one, so it is
   the same counter;
3. one from a second network (a phone hotspot): it must start again at 19.

If any check fails, set `"0"` again. Until then, the shared limit is a usability limitation, not
a security weakness: every guess still counts against the limit, so accounts are no easier to
guess.
