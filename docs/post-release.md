# After the v2.0.0 release: monitoring and follow-ups

Version 2 went live on 24 December 2026 (release record: [release checklist](release-checklist.md),
10.12). This page covers the first week's monitoring and the follow-ups:

| Follow-up | State |
| --- | --- |
| Login limit per client (`TRUSTED_PROXY_HOPS=3`, issue #20) | live and verified since 26 December 2026 (section 3) |
| Team initials instead of crest images (R1, issue #5) | live since 26 December 2026 (section 2) |
| Football data synchronisation (issue #21) | **off**, waiting for the usage rights (section 2) |
| Render deploying by itself after a merge | GitHub access restored on 26 December 2026; **configured, but no automatic deploy observed yet** (section 4) |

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
| Login answers 429 for several people at once | They share one address (one household or office), or Render's routing changed and everyone shares a counter again | It resets within 15 minutes; if unrelated people are affected, repeat the checks in section 3 |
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
| 24 Dec | ok/ok | yes | release deploy only; no errors | ok | release day, acceptance test passed; docs merge 1817e3a caused no deploy (Render had no access to the repository's pushes, section 4); 11:52 UTC still the release process, one startup in the logs, no error lines |
| 25 Dec | not checked | not checked | no deploys, no log lines at all | not checked | read on 26 Dec from Render's logs: the instance went to sleep cleanly on 24 Dec at 12:18 UTC and nobody woke it on 25 Dec |
| 26 Dec | ok/ok | yes | one normal wake (05:41 UTC), one planned deploy (`685332f`, 05:51 UTC); no errors | ok | login limit per client verified (section 3); team initials live; Render's missing GitHub access found and restored by the owner, no deploy caused by it (section 4) |
| 27 Dec | ok/ok | yes (45 s apart) | no deploys; one normal wake (28 Dec 00:16 UTC, evening of the 27th in New York) after a clean spin-down on 26 Dec 08:30 UTC; no errors | ok | first request 23 s; sync off, 380 saved matches |
| 28 Dec | ok/ok | yes | no deploys; normal wakes (05:48 and 06:08 UTC), each after a clean spin-down; no errors | ok | first request 27 s; sync off, 380 saved matches; both restore points present, without expiry |
| 29 Dec | ok/ok | yes (45 s apart) | no deploys; one normal wake (04:30 UTC) in the last hour's logs; no errors | ok | first request 28 s; sync off, 380 saved matches; both restore points present, without expiry |
| 30 Dec | ok/ok | yes (45 s apart) | no deploys; normal wakes (29 Dec 06:36 and 30 Dec 06:01 UTC), each after a clean spin-down; no errors | ok | first request 23 s; sync off, 380 saved matches; both restore points present, without expiry |
| 31 Dec | | | | | review: close the monitoring period |

At the end of the week, if nothing needed action:
- record the result;
- decide whether to keep `hotfix/restore-v1-2` (deleting it needs approval);
- and decide whether to keep both pre-release restore points. Keeping them costs nothing on the
  free plan.

## 2. Football data usage rights (before synchronisation is switched on)

**Decision (owner, 26 December 2026):** football-data.org stays the provider for now, and its
integration, the saved data and the research are kept. Contacting the provider is **deferred**
and was postponed again the same day: Phase 1 continues with openly licensed data, and the questions
below are settled before football-data.org data is used for current-season collection, model training
or wider publication. Synchronisation stays off until the usage rights are clear. Nothing is bought, and no data is deleted.

**Crests (R1): resolved.** Since 26 December 2026 the app shows team initials and no competition
emblem, and requests no image from the provider. The API still returns the image addresses. If the
app ever has permission to use the images, one constant brings them back:
`SHOW_LICENSED_IMAGES` in `client/src/utils/licensedImages.js`.

Production synchronisation is off (decision D4). It is switched on only after the usage rights
are confirmed. The provider review ([football-data providers](football-data-providers.md),
licensing section) lists the open points, R1-R4; issue #5 tracks them.

Reviewed again on 24 December 2026 after the release: the terms (still dated 1 June 2018),
pricing, coverage and API documentation. The results, with what is confirmed and what is still an
assumption, are in the provider review ("Usage review after the release"). In short: the app's
use of fixtures and results is what the free plan offers, attribution is compliant, and nothing
forbids the cache while subscribed; crest images need the clubs' consent (terms 9.2), and storage,
derived forecasts and a separate development key are not addressed by the terms.

Next steps, when the owner takes this up again (no paid plan):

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
   >
   > Thank you.

3. **Record the result** in the provider review: the date, what was checked and the answer. Then
   decide D4, synchronisation: switch it on, or keep it off.

Switching on (only after step 3, with approval) is release checklist 8.1:
- a one-line `render.yaml` change on a `hotfix/*` branch;
- a reviewed pull request to `main` with green checks;
- the deploy, automatic or with Manual sync (section 4);
- the same change on `develop`.

Then verify that `GET /api/matches` has a fresh `lastSyncedAt`, and that the log has no
`sync failed` line. If the sync fails, the saved data keeps being served with a warning; set it
back to `"false"` and investigate.

## 3. Render's proxy and the login rate limit

Since 26 December 2026 production runs with `TRUSTED_PROXY_HOPS=3`: every client has its own limit
of 20 registration and login attempts per 15 minutes. Before, with `0`, the API counted the
connection's peer, a Render-internal address, so all users shared one counter.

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
| 0 (until 26 December) | the Render-internal peer, shared by everyone | no |
| 1 (the earlier plan) | a Render-internal address, still shared by everyone | no |
| 2 | a Cloudflare edge address, shared by many visitors | no |
| **3** | **the real client** | **no**: whatever the client sends stays to its left |
| 4 | the last entry the client sent itself | yes, before the check below |

Conclusions:

- Render adds three entries, not one, so `1` would change nothing and `3` is the correct value.
- Each network was counted as its own address at 3 hops.
- The earlier check on version 1 (M5: a spoofed header did not get a fresh counter) passed for
  the wrong reason: version 1's `trust proxy 1` counted the Render-internal address, which all its
  users shared as well.

### What the code checks (26 December 2026)

Counting positions alone was not safe. If a request ever arrived through fewer proxies, the third
position would hold a value the client wrote itself, and the code returned the leftmost entry when
the header was too short. So `backend/app/api/client_address.py` now accepts the client address
only when the trusted part of the chain looks as measured:
- the peer and the last entry are internal addresses;
- the entry before that is one of Cloudflare's published addresses;
- the client entry itself is a plain IPv4 or IPv6 address.

Anything else (a missing, short, longer, reordered or malformed chain) counts the connection's peer,
exactly as with `0`. That is stricter, never looser. The tests cover spoofed, IPv6, missing and
malformed headers, and every route of up to five appended addresses combined with client-sent
values that imitate proxies (`backend/tests/test_client_address.py`).

### Verified in production (26 December 2026)

After the deploy of `685332f` (#23), with empty login bodies (refused with 400, but counted; no
account involved), from a home network and from a temporary free Render service, deleted afterwards:

| Check | Result |
| --- | --- |
| Plain request, then a spoofed, a copied and a malformed `X-Forwarded-For`, then spoofed `Forwarded`, `X-Real-IP` and `True-Client-IP` | one counter: `remaining` 19, 18, 17, 16, 15 |
| First request from the second network | its own counter and window: 19, while the first network continued at 14, then 13 |
| 21st attempt and later from the second network, spoofed or not | 429 |
| The first network at that moment | still 400, `remaining` 11 |

Not covered:
- No IPv6 client was available in production; the tests cover IPv6, grouped by /56.
- People behind one public address (a household, an office, some mobile networks) share a counter.
- Cloudflare's address ranges are a list in the code. If Cloudflare adds one, its visitors share a
  counter until the list is updated (<https://www.cloudflare.com/ips/>).
- Render does not document this routing. After a Render networking change, or before adding a custom
  domain, repeat the check: send a plain request, then one with `X-Forwarded-For: 203.0.113.7`
  (`remaining` must go down by one), then one from a second network (it must start at 19).

If the behaviour ever differs, set `TRUSTED_PROXY_HOPS` to `"0"` in `render.yaml` and deploy.

## 4. Automatic deploys on Render (GitHub access restored on 26 December 2026)

Until 26 December 2026 no merge ever deployed the API: Render's GitHub App had no access to
`against-the-odds`, so Render was not told about pushes, and every deploy was started by hand. That
is why `9dd41c5`, #22 and #23 started nothing. The owner then gave the app access.

| | State |
| --- | --- |
| Render lists the repository as connected | **verified** |
| Service: branch `main`, root directory `backend`, Auto-Deploy On Commit, the owner's Git credentials | **verified** |
| Blueprint: branch `main`, `render.yaml`, Auto Sync Yes, the owner's Git credentials | **verified** |
| Giving access started no deploy | **verified** |
| Render is told about a push | shown by a `render` check suite on the pushed commit (command below); commits pushed before the change have none |
| A merge that changes the backend deploys by itself | **not observed yet**: to be checked at the next real backend change, not with a deploy made for the test |

```bash
gh api repos/sangyetengkhar/against-the-odds/commits/develop/check-suites --jq '.check_suites[].app.slug'
```

What should happen after a merge to `main`, according to Render's documentation:
- a change anywhere in `backend/` (tests and Markdown files included) deploys the API;
- a change to `render.yaml` starts a Blueprint sync, which deploys if a setting changed;
- a change only to `client/` or `docs/` does not deploy the API. Vercel deploys the frontend.

**At the next backend merge:** watch Render → Events for about three minutes.
- If a deploy starts without a click, check `/api/health` and record it in the table above.
- If nothing starts, deploy by hand. For a `render.yaml` change: Blueprint → **Manual sync**, check that
  the plan holds only the intended change, and approve it. Otherwise: service → Manual Deploy →
  "Deploy latest commit". Then find out why.

Automatic deploys also affect a rollback: turn Auto-Deploy and Auto Sync off first, as the release
checklist (9.3) says.
