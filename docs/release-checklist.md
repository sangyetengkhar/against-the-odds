# Version 2 production release checklist

The first release of the Python backend (v2.0.0). The next one is prepared in
[Releasing Phase 1](phase-1-release.md).

**State (24 December 2026, after the second attempt):**

- The second window (section 10) released V2: production runs the FastAPI backend from `main` =
  `1694ce7` (#18) since 11:06 UTC. Section 10.12 has the record.
- The owner's acceptance test passed (6.4). Tagged and released as `v2.0.0` on `1694ce7`; the
  rollback draft #19 was closed without merging (branch kept for the monitoring period).
- Still open: the first week's monitoring (section 7) and the follow-up switches (section 8),
  each needing its own approval.
- The first window (section 5) was rolled back; section 5.11 has its record.

Before the second window, production ran version 1 (Express on Render, React on Vercel,
PostgreSQL on Neon) from `main` = `8366069` (the rollback merge; V1's code is `v1.0.0`'s), on the
already adopted database (`managed at 0001_baseline`). Every step that touches Render, Neon,
Vercel, `main` or a tag is done by the owner, or in a session only with the owner's approval.

Work in order. Each step names who does it, the command or the dashboard page, the expected
result, and when to **stop**. Record each result in the release pull request. At a stop, do not
improvise: if production already changed, go to section 9 (rollback); otherwise end the release.

Who: **Owner** = needs the owner's dashboard access, credentials or decision. **Claude** = can be
done in a session with the owner's approval, never with production credentials.

Secrets: database URLs, passwords, the JWT secret and the football token never go into a file, a
command line, shell history, a log, a screenshot or a chat. The commands below read them with a
silent prompt into a shell variable that is not exported, and pass them to one process only.

## 1. What is ready (verified locally, December 2026)

| Area | State | Evidence |
| --- | --- | --- |
| Production database rules | Done | `app/db/production.py`: `sslmode=verify-full`, the system CA bundle, direct or pooled endpoint, identity and TLS checked on every connection; `backend/.env` is never read in production. Unit tests, plus `check_tls.py` on a real TLS server. |
| Production settings check | Done | Startup refuses incomplete settings: `CLIENT_ORIGIN` and `TRUSTED_PROXY_HOPS` must be explicit, origins HTTPS, no fixtures provider, a token when syncing, `JWT_SECRET` at least 32 UTF-8 bytes. |
| Football request limit | Done | Every provider request ends within 10 s (DNS, connect, TLS, every read); tested against real local servers. |
| Release migration command | Done | `python -m app.db.release inspect\|adopt\|upgrade`, seven rehearsal scenarios (`backend/migrations/README.md`). |
| `render.yaml` | Fixed after the first attempt, validated on Render | Python runtime, `rootDir: backend`, locked install, the approved start flags, secrets `sync: false`, `TRUSTED_PROXY_HOPS=0` and `FOOTBALL_SYNC_ENABLED=false` at cutover (D4, D5). `UV_NO_MANAGED_PYTHON=1` instead of `UV_PYTHON_PREFERENCE`, and `autoDeployTrigger: commit` (5.11). `backend/tests/test_render_blueprint.py` guards these values. The same build and start command ran on a temporary free Render service (5.12). |
| Production database | Adopted (first attempt) | `managed at 0001_baseline`, every row and sequence unchanged at adoption; V1 runs on it. `DATABASE_URL` is the direct endpoint with `sslmode=verify-full`. |
| Release and rollback | Rehearsed, and the rollback was used once | `backend/tests/release_rehearsal/`: backup and restore, adoption, the V2 journey, V1 (Express) on the adopted database reading V2's data, and V2 reading V1's. The first attempt's rollback (9.3) worked as rehearsed (5.11). |
| Rollback branch | Prepared, local | `hotfix/restore-v1-2`: V1's `server/` and `render.yaml` back, V2's code and CI kept (section 9.2). |
| Licensing review | Done, R1 open | `docs/football-data-providers.md`, decisions R1-R4. |

Verified since the first attempt: Render fetches the renamed repository (5.6). Render's Python
3.14.10 and uv 0.13.13 build, startup, and verify-full TLS to Neon with Render's CA bundle all
work (5.12).

Still unverified, each with a step below:

- Render's `X-Forwarded-For` handling across networks (4.5 partly done; measured after the release: 3 hops, 8.2);
- the football-data.org key's account and plan (4.4, deferred to 8.1);
- football-data.org TLS from Render (8.1);
- memory on Render: the free plan shows no memory metrics (5.12; monitoring in section 7).

## 2. Confirmed facts (24 December 2026)

Confirmed by the owner in the dashboards, or checked read-only:

- **Render:** service `against-the-odds-api`, native Node runtime, free plan, Virginia. Managed by
  a Blueprint (`render.yaml` on `main`, Auto Sync on). Root directory `server`. The repository is
  shown under the old GitHub name, which redirects.
- **Render's deployed commit is `1185d4d`, not `v1.0.0` (`9dd41c5`).** Under `server/` the two
  differ only in `server/.env.example`, which is never read at runtime, and `render.yaml` is
  identical, so production runs v1.0.0's code. `1185d4d` changed `render.yaml`, and a Blueprint
  sync always deploys. `9dd41c5` changed a file inside `server/`, so with "On Commit"
  auto-deploy it would have deployed too. Step 4.1 found neither a failed nor a skipped deploy:
  Render recorded no event for that push at all (4.7, M1).
- **V1's environment** (from V1's `render.yaml` and live checks):
  - every variable V2 reads has the same name;
  - `CLIENT_ORIGIN` allows exactly `https://againsttheodds.vercel.app` (a CORS check);
  - the football token works (V1 synced on 24 December).
- **`JWT_SECRET`** was created by V1's Blueprint with `generateValue: true`: a random base64
  256-bit value (about 44 characters), unless someone replaced it by hand. Step 4.2 measures it.
- **Neon:** project `against-the-odds`, free plan, AWS US East 1, PostgreSQL 18.7, time zone GMT,
  database `neondb`, role `neondb_owner`, default branch `production`, 1 branch. Pooled and direct
  endpoints both exist, with `sslmode=require&channel_binding=require` by default.
- **Neon free plan** (official docs):
  - 10 branches per project, counting the root branch;
  - 6-hour restore window (instant restore to any moment);
  - 1 manual snapshot, on root branches only; it never expires;
  - 100 CU-hours a month, 1 GB storage, 5 GB egress a month;
  - scale to zero after 5 minutes, which cannot be turned off;
  - about 105 usable connections at 0.25 CU;
  - no protected branches.

  A new branch is a copy-on-write copy with its own compute and host, and the parent's roles and
  passwords. Creating it puts no load on production. The console deletes a new branch after 1 day
  by default.
- **Render docs:**
  - A Blueprint can change an existing service's runtime: change `runtime`, then sync.
  - A sync deploys every changed service, even when build filters would skip the commit.
  - Blueprint Auto Sync can be turned off; "Manual sync" then applies `render.yaml` on demand.
  - A service's auto-deploy can be On Commit, After CI Checks Pass, or Off. The docs suggest a
    sync keeps the dashboard value when `render.yaml` sets no `autoDeployTrigger`. **Observed in
    the first attempt: both syncs (V2's and the rollback's) set Auto-Deploy to On Commit.**
    `render.yaml` on `develop` now pins `autoDeployTrigger: commit` (the original value). Treat
    every sync as resetting Auto-Deploy to On Commit.
  - A failed deploy leaves the previous deploy serving. A new deploy must pass its health check
    within 15 minutes.
  - Render's own rollback cannot cross runtimes, and free-plan build artifacts expire after 7
    days.
  - Variables marked `sync: false` keep their dashboard values. Dashboard variables that are not
    in `render.yaml` are kept.
  - Render's edge is Cloudflare, so responses carry `server: cloudflare` with V1 and V2 alike.
  - Render's docs do not describe `X-Forwarded-For`.
- **Render, observed (24 December 2026, not in the docs):**
  - Render's Python build sets `UV_NO_MANAGED_PYTHON` itself. uv 0.13.13 refuses to run when
    `UV_PYTHON_PREFERENCE` is also set (`cannot be used with --python-preference`): the first
    attempt's failure.
  - Render sets `VIRTUAL_ENV=/opt/render/project/src/.venv`. With `rootDir: backend`, uv warns
    that it does not match the project's `.venv` and uses `backend/.venv`. The warning is
    harmless; it appears in the build and at startup.
  - "Manual sync" with nothing to change applies at once ("Resources already up to date"),
    without a plan to approve, and deploys nothing.
  - The free plan shows no memory or CPU metrics (paid plans only). A memory restart would
    appear in Events.
- **GitHub** (before the first attempt; for today's state see 5.11):
  - `main` = `v1.0.0` = `9dd41c5`;
  - `develop` contains `main` (no conflicts) and is skipped by Vercel;
  - `main` requires a pull request with "Backend (Python)" and "Frontend";
  - no open pull requests; the only release is v1.0.0.

## 3. Decisions (owner, 24 December 2026)

- **D1 Stage D:** conditionally approved. It starts only after every item in section 4 has
  passed.
- **D2 Crest images (R1):** (resolved on 26 December 2026: team initials instead of images.) Keep
  the existing crests temporarily. The licensing question stays
  open: the crests being shown today does not establish permission (terms 9.2). The release
  changes nothing about them, and R1 is decided separately.
- **D3 Development:** football synchronisation stays disabled in development (no key used
  there).
- **D4 Production sync:** off at cutover (`FOOTBALL_SYNC_ENABLED=false`). It is turned on in a
  separate change (8.1), only after the provider usage rights (4.4) and V2's connectivity on
  Render are verified. Until then, V2 serves the matches V1 saved last, with the warning "Football
  data synchronization is disabled on this server". Results and fixtures do not update in that
  time, so keep the gap short. Predictions still lock at each saved kick-off time.
- **D5 Proxy hops:** (done on 26 December 2026: `3`, see 8.2.) `TRUSTED_PROXY_HOPS=0` until
  Render's proxy behaviour is verified (4.5, 8.2).
  The implications are below.
- **D6 Rollback criteria:** approved as in section 9.1.

### Rate limiting while `TRUSTED_PROXY_HOPS=0`

Only `POST /api/auth/login` and `POST /api/auth/register` are rate limited: 20 attempts per 15
minutes per client address. With 0 hops the "client address" is the connection's peer, which on
Render is Render's own proxy, not the user. So:

- All users share one counter per Render proxy address (Render may use several, so the split is
  unpredictable). About 20 login or registration attempts from everyone together in 15 minutes
  make the next ones fail with 429 "Too many attempts. Please wait a few minutes and try again",
  for up to 15 minutes.
- Anyone can cause that on purpose with 20 requests. It locks other people out of logging in,
  but it cannot get into accounts.
- Brute-force protection is not weakened. It is stricter: every guess anywhere counts against
  the shared limit. `X-Forwarded-For` is ignored, so a client cannot dodge the limit by faking
  it.
- People who are already logged in are not affected: their tokens last 7 days, and matches,
  analyses and predictions have no rate limit.
- At today's traffic this is acceptable for a short time. Verify the proxy behaviour (4.5 before
  the release, or 8.2 after it) and switch as soon as it passes. Measured after the release:
  Render needs 3 hops, not 1 ([after the release](post-release.md), section 3).

## 4. Owner checklist before Stage D

These steps change nothing in production. Do them in any order, and record each result.

| # | What | Where | Pass when |
| --- | --- | --- | --- |
| M1 | Deploy history and automation settings (4.1) | Render dashboard | V1 builds have not been failing; the current Auto-Deploy, Blueprint Auto Sync and overlapping-deploy values are written down |
| M2 | JWT secret length in UTF-8 bytes (4.2, mandatory) | Render dashboard + local terminal | `utf-8 bytes` is 32 or more, with no surrounding whitespace |
| M3 | Read-only schema inspection of production (4.3) | Neon console + local terminal | `schema: unmanaged`, no `difference:` lines, `next: adopt` |
| M4 | Provider usage rights (4.4) | football-data.org account | the key is the production key for this application, on the free plan, and the terms are unchanged |
| M5 | Proxy behaviour on V1 (4.5, optional; needs approval) | local terminal + a second network | a spoofed `X-Forwarded-For` does not get a fresh counter, and a second network does |
| M6 | Local tools (4.6) | your Mac | `uv`, `pg_dump` 18.x |

Send the outputs of M1-M3 and M5 for review. None of them contains a secret.

- [x] **4.1 Render deploy history and automation (Owner, read-only).**
      - Service → Events: did a deploy of `9dd41c5` run and fail, or never start?
      - Service → Settings → Build & Deploy: the "Auto-Deploy" value.
      - Overlapping deploys: "Wait" or "Override".
      - Blueprint → Settings: Auto Sync (expected "Yes").

      **Stop** if V1's recent builds fail: the rollback depends on a V1 build succeeding.
- [x] **4.2 JWT secret length (Owner; mandatory).** V2 refuses a secret under 32 UTF-8 bytes
      (`len(secret.encode("utf-8"))`). This measures exactly that, and the value never appears on
      screen, in shell history or on disk.
      1. Turn off Handoff (System Settings → General → AirDrop & Handoff → "Allow Handoff between
         this Mac and your iCloud devices") and quit any clipboard-history app, so the clipboard
         stays on this Mac.
      2. Render → Service → Environment → `JWT_SECRET`: use the **copy** button. Do not reveal the
         value.
      3. In Terminal:

         ```bash
         LANG=en_US.UTF-8 pbpaste | python3 -I -c '
         import sys
         raw = sys.stdin.buffer.read()
         try:
             text = raw.decode("utf-8")
         except UnicodeDecodeError:
             sys.exit("not valid UTF-8")
         print("utf-8 bytes:", len(raw))
         print("at least 32:", len(raw) >= 32)
         print("surrounding whitespace:", text != text.strip())'
         ```

         ```bash
         pbcopy < /dev/null
         ```

      4. Turn Handoff back on.

      Expected: `utf-8 bytes: 44` (or 43) for the generated value, `at least 32: True`,
      `surrounding whitespace: False`. **Stop** if it is under 32. A rotation then becomes a
      separate decision, because it signs every user out once. Never replace, print or paste the
      secret anywhere.
- [x] **4.3 Read-only schema inspection of production (Owner).** This finds a catalog difference
      before the window: Neon may hold objects that the local snapshot lacks. The command runs in
      a READ ONLY transaction with a 5-second lock timeout. It never prints the URL, and it ignores
      `backend/.env` in production.
      1. Neon console → project → **Connect**: branch `production`, database `neondb`, role
         `neondb_owner`, **Connection pooling off** (the direct endpoint), format "Connection
         string". Use the copy button.
      2. In Terminal (zsh), from the repository:

         ```bash
         cd ~/Desktop/"Against the Odds"/backend && uv sync --locked
         ```

         ```bash
         read -rs 'NEON_URL?Paste the direct connection string, then press Return: '; echo; pbcopy < /dev/null
         ```

         ```bash
         NEON_URL=${NEON_URL/sslmode=require/sslmode=verify-full}
         ```

         ```bash
         env -u PGHOST -u PGPORT -u PGUSER -u PGDATABASE APP_ENV=production DATABASE_URL="$NEON_URL" uv run --locked python -m app.db.release inspect
         ```

         ```bash
         unset NEON_URL
         ```

         `read -s` does not echo, the variable is not exported, and history keeps only the
         literal `$NEON_URL`. `env -u` drops this shell's `PGHOST`/`PGPORT`, which point at a
         local server.
      3. Expected output, in this order:
         - `database neondb on ep-<id>.<region>.aws.neon.tech:5432 as neondb_owner` (no `-pooler`);
         - `server: PostgreSQL 18.7, session time zone GMT`;
         - `schema: unmanaged`, with no `difference:` lines;
         - `rows: ...` and `sequences: ...` (counts only);
         - `next: adopt (the catalog equals the baseline)`.

         The output holds no password; the endpoint id may be redacted before sending it.

      **Stop** on `schema: incompatible` (send the `difference:` lines; never stamp), on
      `refused: ...` (the URL was not a verify-full direct URL), or on a TLS or identity error.
- [ ] **4.4 Provider usage rights (Owner; for D4).**
      - Sign in at football-data.org.
      - Confirm that the key Render uses is the production key for this application (terms 2.3:
        one key, one application; for the web, one domain), and that it is on the free plan.
      - Re-read the terms. They were last dated 1 June 2018 when checked on 24 December 2026; check
        for any change since.
      - Record the result. R1 (crests) stays open and does not block the sync, which concerns the
        match data.
- [ ] **4.5 Proxy behaviour, measured on V1 (optional; production requests, so it needs
      approval).** V1's `trust proxy 1` counts addresses exactly as V2 with
      `TRUSTED_PROXY_HOPS=1`, so V1 shows what V2 would do. Each request is an empty login body:
      the rate limiter counts it, validation then refuses it with 400, and nothing reaches the
      database. It uses 3 of the tester's 20 attempts.

      ```bash
      curl -s -o /dev/null -D - -X POST -H 'Content-Type: application/json' --data '{}' https://against-the-odds-api.onrender.com/api/auth/login | grep -i '^ratelimit:'
      ```

      ```bash
      curl -s -o /dev/null -D - -X POST -H 'Content-Type: application/json' -H 'X-Forwarded-For: 203.0.113.7' --data '{}' https://against-the-odds-api.onrender.com/api/auth/login | grep -i '^ratelimit:'
      ```

      Then run the first command again from a different network (a phone hotspot).

      Pass: `remaining` drops by one between the first two commands (the spoofed header did not
      get a fresh counter), and the other network starts higher (its own counter). If it passes
      before the release, `TRUSTED_PROXY_HOPS` may be set to `"1"` on `develop` before the merge.
      Otherwise the release ships with 0, and 8.2 follows.
- [x] **4.6 Local tools (Owner).** `uv` and the repository at `develop`; PostgreSQL 18 client
      tools (`pg_dump --version` shows 18.x). Neon recommends a client at least as new as the
      server; a minor-version difference is fine.

### 4.7 Results (24 December 2026)

Checked read-only, in a session with the owner's approval, using the owner's Render sign-in. No
setting, deploy, variable or row was changed. Credentials were measured inside the dashboard page
or passed from the owner's copy click straight to the local command; none of them was displayed,
written to a file or kept in shell history.

| # | Result | Evidence |
| --- | --- | --- |
| M1 | Pass, one finding | Service Auto-Deploy "On Commit"; Blueprint Auto Sync "Yes"; no overlapping-deploy setting on the free plan. Git credential: the renamed GitHub account. Events: only the two `1185d4d` deploys (10 December); the Blueprint has one sync (`1185d4d`). **Finding:** `9dd41c5` has no event at all, so Render never acted on that push; it predates the rename. V1's builds have not failed. 5.1 turns Auto-Deploy off before the merge, and the V1 rebuild in 5.5-5.6 proves that Render can fetch the repository before anything is merged. |
| M2 | Pass | `utf-8 bytes: 44`, base64 alphabet, no surrounding whitespace (measured in the page, never displayed). No rotation is needed; existing tokens stay valid. |
| M3 | Pass | Render's `DATABASE_URL` is Neon's direct endpoint (`neondb`, `neondb_owner`, US East 1, `sslmode=require` only). `inspect` with verify-full and the system CA bundle: PostgreSQL 18.7, session time zone GMT, `schema: unmanaged`, no `difference:` lines, `next: adopt (the catalog equals the baseline)`. Row counts and sequence values were recorded privately for the comparison in 5.2-5.4. |
| M4 | Deferred (D4) | The terms are still dated 1 June 2018. The key's account and plan were not checked (no football-data.org sign-in). Needed only before 8.1; sync stays off at cutover. |
| M5 | Partly done, rest deferred (D5) | From one network: `remaining` 19, then 18 with a spoofed `X-Forwarded-For: 203.0.113.7`, so the spoofed header did not get a fresh counter. The second-network request was not made (needs another network; this Mac has no IPv6 route). Needed only before 8.2; the release ships with `TRUSTED_PROXY_HOPS=0`. |
| M6 | Pass | uv 0.13.13; `pg_dump` 18.3 (same major version as Neon's 18.7). |

## 5. Release window, first attempt (24 December 2026: rolled back)

**Historical: do not repeat these steps.** The second attempt uses section 10, which accounts
for what this window already did. The record of this window is in 5.11.

Choose a quiet time. Express keeps serving until 5.8. Adoption only adds the `alembic_version`
table, and V1 works on the adopted database (rehearsed). Turning off the automation first means
nothing deploys by itself: no deploy of the merge commit with V1's old settings, and no sync
before the owner starts it.

- [x] **5.1 Freeze Render's automation (Owner).** Done (5.11). Write down the current values first.
      - Blueprint → Settings → Auto Sync: **No**.
      - Service → Settings → Auto-Deploy: **Off**.

      Both are reversible settings and change nothing that is running.
- [x] **5.2 Rehearsal on a Neon branch (Owner).** Done 24 December 2026 (5.10).
      - Neon console → Branches → Create branch from `production`, named `v2-rehearsal`. Keep the
        default "delete after 1 day".
      - With the branch's direct connection string, repeat 4.3 step 2. Then, with the same
        variable, run:
        `env -u PGHOST -u PGPORT -u PGUSER -u PGDATABASE APP_ENV=production DATABASE_URL="$NEON_URL" uv run --locked python -m app.db.release adopt --confirm neondb@<branch host>`
      - Run `inspect` again, then `unset NEON_URL`.
      - Expected: the same row counts before and after; `schema: managed at 0001_baseline`;
        `committed`; then `next: nothing to do`.
      - Delete the branch, or let it expire.
- [x] **5.3 Backup (Owner).** Done 24 December 2026 (5.10). Decision (owner, 24 December 2026):
      the Neon restore-point branch is the **primary** recovery path; the local dump is the
      **secondary** one, because of the two restore findings in 5.10.
      - Neon console: create a branch `pre-v2-<date>` from `production`, and **turn off
        "Automatically delete branch"**. This is the restore point. Neon can also restore
        `production` to any moment in the last 6 hours, and the free plan allows 1 manual snapshot
        (Backup & restore → Create snapshot), which never expires.
      - Dump over the **direct** endpoint, with the URL read as in 4.3 step 2. Plain libpq needs
        `sslrootcert=system` to verify against the system certificates:

        ```bash
        mkdir -p -m 700 ~/Backups/against-the-odds
        ```

        ```bash
        env -u PGHOST -u PGPORT -u PGUSER -u PGDATABASE pg_dump --format=custom --no-owner --no-privileges --file ~/Backups/against-the-odds/pre-v2-$(date +%Y%m%d).dump "${NEON_URL}&sslrootcert=system"
        ```

        ```bash
        cd ~/Backups/against-the-odds && shasum -a 256 pre-v2-*.dump > pre-v2.sha256 && pg_restore --list pre-v2-*.dump | grep 'TABLE DATA'
        ```

      Expected: lines for `TABLE DATA public users`, `matches` and `predictions`. **Stop** if the
      dump fails. On a certificate error, do not fall back to `sslmode=require`; ask first.
- [x] **5.4 Adopt production (Owner).** Done (5.11). With the production direct URL (4.3 step 2): `inspect`,
      then `adopt --confirm neondb@<production direct host>`, then `inspect`, as in 5.2.
      - If it reports `Rows or sequence values changed` (Express wrote at that moment), it
        rolled back: run it again.
      - **Stop** on anything else. Then `unset NEON_URL`.
- [x] **5.5 Database URL for V2 (Owner).** Done (5.11). Render → Service → Environment → `DATABASE_URL`.
      Change only `sslmode=require` to `sslmode=verify-full` in the existing value (pooled or
      direct, either works; today's value is the direct endpoint with `sslmode=require` and no
      other parameter). Keep every other parameter, and add no `sslrootcert`. Choose
      "Save, rebuild, and deploy". V1's node-postgres verifies with either mode (rehearsed). Leave
      every other variable alone: `NODE_ENV` and `NODE_VERSION` are needed for a rollback, and the
      Blueprint sync in 5.8 sets V2's variables.
- [x] **5.6 V1 rebuild check (Owner).** Passed (5.11). Wait for that deploy. Then check `/api/health` is
      `ok`/`ok`, and a page load works. This one deploy proves three things:
      - V1 works with the verify-full URL;
      - V1 still builds, which a rollback relies on;
      - Render can fetch the renamed repository.

      If the repository cannot be fetched: service Settings → Repository → select
      `sangyetengkhar/against-the-odds` (a reconnection, within this approved window). **Stop** if
      V1 fails: restore the old URL.
- [x] **5.7 Merge (Owner, or Claude with approval).** Done: #16 (5.11).
      - Open a pull request from `develop` to `main`. With "Backend (Python)" and "Frontend"
        green, merge it with a merge commit.
      - Nothing deploys on Render: Auto Sync and Auto-Deploy are off.
      - Vercel rebuilds the frontend, which is unchanged apart from a comment and the Node engine
        field; check https://againsttheodds.vercel.app.
      - Then push the rollback branch (9.2) and open its pull request into `main` as a **draft**,
        so its CI has already run if it is ever needed.
- [x] **5.8 Switch the service to Python (Owner).** The sync ran; the build failed (5.11).
      - Blueprint → **Manual sync**. It applies `render.yaml` (runtime `python`,
        `rootDir: backend`, the build and start commands, the health check and the plain
        variables) and deploys `main`.
      - If the sync applies the settings but starts no deploy, use Service → Manual Deploy →
        "Deploy latest commit".
      - `JWT_SECRET`, `CLIENT_ORIGIN`, `DATABASE_URL` and `FOOTBALL_DATA_ORG_TOKEN` keep their
        values (`sync: false`).
- [x] **5.9 Build log (Owner).** Failed; rolled back with 9.3 (5.11). Expected, in order:
      - uv `0.13.13`;
      - `Using CPython 3.14.10` (Render's own Python, not a download);
      - `Installed ... packages`, with no compiling of psycopg or bcrypt;
      - the deploy goes live after `/api/health` passes.

      If the build or the health check fails, V1 keeps serving, but the service settings are
      already Python's. Go to 9.3 straight away rather than leaving it in that state.

### 5.10 Results of 5.2 and 5.3 (24 December 2026)

Done in a session with the owner's approval, through the owner's Neon and Render sign-ins.
Production's `DATABASE_URL` was passed from Render's copy button straight to one local process,
which emptied the clipboard on receipt; it was never displayed or written down. Production was
only read: it is still `unmanaged`.

**Production before anything else (read only).** PostgreSQL 18.7, time zone GMT,
`schema: unmanaged`, no differences, `next: adopt`. Fingerprints were taken in a READ ONLY
transaction with `TimeZone=UTC`: the count and md5 of every row in id order for each table, plus
every sequence value. Neon project `against-the-odds`: one branch (`production`) and one direct
endpoint, the same one inspected in M3.

**Local dump (secondary).** `~/Backups/against-the-odds/pre-v2-20261224.dump` (custom format,
22,271 bytes, mode 600) and `pre-v2-20261224.sha256` beside it. `pg_dump` 18.3 over the direct
endpoint with verify-full. `pg_restore --list` shows data for `users`, `matches` and
`predictions`. Production's fingerprints were the same before and after the dump. The file and
its checksum have not changed since (`shasum -c`: OK).

Two findings when restoring it (tracked in issue #15):

1. **Neon column options.** Neon gives every column an internal option `pg_attver`, and
   `pg_dump` writes one `ALTER TABLE ONLY public.<table> ALTER COLUMN <column> SET
   (pg_attver=<number>);` per column: 33 in this dump. Neon accepts them; standard PostgreSQL
   stops with `unrecognized parameter "pg_attver"` at the first table. The data is not affected.
2. **Reworded `CHECK` constraints.** Every dump and restore re-parses
   `matches_provider_check` and `predictions_predicted_outcome_check` (from `IN (...)` in
   `schema.sql`) into an equivalent but differently worded definition. They accept the same
   values, but V2's catalog comparison sees a different text and reports the restored database
   as `incompatible`. The schema validation stays as strict as it is (issue #15).

Restore into standard PostgreSQL 18 (the exact procedure used to verify the dump). It writes no
plain-SQL copy of the data to disk and removes only the `pg_attver` statements:

```bash
pg_restore --no-owner --no-privileges -f - ~/Backups/against-the-odds/pre-v2-20261224.dump \
  | sed -E '/^ALTER TABLE ONLY public\.(users|matches|predictions) ALTER COLUMN [a-z_]+ SET \(pg_attver=[0-9]+\);$/d' \
  | psql -X -q -v ON_ERROR_STOP=1 --single-transaction -h <host> -p <port> -U <owner role> -d <empty database>
```

Before trusting the result, check that `grep -c pg_attver` on the filtered SQL is 0, and that the
number of removed lines equals the number of columns (33 today). The restore into a throwaway
local PostgreSQL 18 gave exactly production's rows (md5 of every row) and sequence values. Its
catalog was `incompatible` only because of finding 2.

**Restore-point branch (primary).** `pre-v2-20261224`, created from `production` with no expiry
(auto-delete off). It has its own read-write compute; nothing connects to it. Checked read only:
`schema: unmanaged` with no differences (the same catalog as production), and rows (md5 of
every row) and sequence values equal to production's and to the dump's. Checked again after the
rehearsal: unchanged.

**Rehearsal (5.2).** `v2-rehearsal`, created from `production` at the same point, expiring after
1 day.

- Before adopting, the session checked that its endpoint is a direct Neon endpoint in the
  project's region and differs from production's and from the restore point's.
- `inspect`: unmanaged, the catalog equals the baseline, the same fingerprints as production.
- `adopt --confirm neondb@<rehearsal host>`: `schema: managed at 0001_baseline`, `committed`.
- `inspect`: `next: nothing to do`. V2's schema validation (`inspect_schema`) passes exactly:
  managed at `0001_baseline`, 0 differences.
- Fingerprints after adoption: identical rows (md5) and sequence values. A second `adopt`
  changes nothing.
- Production read again afterwards: unchanged, still `unmanaged`, `next: adopt`.

**Free plan (Neon, read from the console).** 3 of 10 branches; 5.38 of 100 CU-hours used this
month; 31 MB of 5 GB egress; production's logical size about 33 MB. The new branches share
production's storage (copy-on-write), and their computes scale to zero after 5 idle minutes. No
paid feature was used.

### 5.11 What happened in the first attempt (24 December 2026)

Done in a session with the owner's approval. Times are Render's (EST).

| Step | Result |
| --- | --- |
| Before | Production equal to the backup and rehearsal baseline; `pre-v2-20261224` available (no expiry); `develop` `64400a8` CI green. |
| 5.1 | Values written down: Blueprint Auto Sync **Yes**, service Auto-Deploy **On Commit**. Set to No and Off. |
| 5.4 | Production adopted: `managed at 0001_baseline`, `committed`. Every row (md5) and sequence value unchanged. |
| 5.5 | `DATABASE_URL`: `sslmode=require` changed to `sslmode=verify-full`, edited in the page. The value was never displayed; only its shape was checked (direct endpoint, one parameter). |
| 5.6 | V1 rebuilt `9dd41c5` with the verify-full URL and went live at 05:03. Render cloned the renamed repository. `npm run db:init` re-ran `schema.sql` on the adopted database: still `managed at 0001_baseline`. V1 then synced football data itself (10:01:44 UTC), so production's matches changed after the backup: new md5, `matches_id_seq` 8360 to 8740. |
| 5.7 | Release pull request #16 merged with a merge commit (`beb8f8d`). The first CI run failed on Docker Hub (`postgres:18` pull denied, an outside fault); the re-run passed. Vercel deployed `beb8f8d`, and the frontend worked. Rollback branch pushed, draft pull request #17. |
| 5.8 | Manual sync applied the Python settings. **Its plan also set Auto-Deploy to On Commit**, although `render.yaml` did not set it. |
| 5.9 | **Build failed:** `error: the argument UV_NO_MANAGED_PYTHON (environment variable) cannot be used with --python-preference`. Render sets `UV_NO_MANAGED_PYTHON` in its Python build, and `render.yaml` set `UV_PYTHON_PREFERENCE=only-system`. V1 kept serving. |
| 9.3 | Auto-Deploy set to Off. #17 marked ready, checks green, merged (`8366069`). Manual sync back to Node. V1 live again at 05:10. The rollback sync also set Auto-Deploy to On Commit. |
| 9.3 checks | A release-test account made on V1 before the cutover: its token still valid, login, its prediction listed, matches, CORS. The account was then deleted (it used `users_id_seq` 3 and `predictions_id_seq` 5). Real users and predictions identical (md5) to the baseline. |

Root cause: the conflicting variable. `render.yaml` set `UV_PYTHON_PREFERENCE=only-system` so
that uv would use Render's Python despite the project's `python-preference = "only-managed"`.
Render's own `UV_NO_MANAGED_PYTHON` already does that, and uv refuses to have both. The local
rehearsal could not show it: it does not set Render's variables.

Fix (`develop` `de5f048`, CI green):

- `render.yaml` drops `UV_PYTHON_PREFERENCE` and sets `UV_NO_MANAGED_PYTHON: "1"`, the variable
  Render sets in its build. Setting it in `render.yaml` also applies it at runtime, where
  `uv run` would otherwise warn that the environment does not meet `only-managed`.
- `render.yaml` pins `autoDeployTrigger: commit`, the original value.
- `backend/tests/test_render_blueprint.py` checks the uv variables and versions, the commands,
  `sync: false` on secrets, sync off and 0 hops; it fails on the old file.
- Reproduced locally with uv 0.13.13 and a non-uv Python:
  - both variables: the same error;
  - `UV_NO_MANAGED_PYTHON` alone (`1` or `true`): 27 packages installed, `app.main` imports, and
    `uv run --no-sync` starts it.

Reviewed for other Render conflicts:

- `PYTHON_VERSION` matches `.python-version`'s 3.14.
- `UV_VERSION` pins 0.13.13.
- `uv sync --locked --no-dev` needs no download.
- `--no-sync` stops the start command from touching the environment.
- `VIRTUAL_ENV` is only a warning (section 2).
- `FORWARDED_ALLOW_IPS=*` is ignored, because Uvicorn runs with `--no-proxy-headers`.

Repository after the rollback (no history rewritten):

- `develop` reverted #17 (`e840c01`; its tree is identical to `64400a8`) and then took the fix.
- `develop` = `de5f048` contains `main` = `8366069`. CI run 51564662315 green.
- An incident comment is on #16.

Production left behind:

- adopted, with the verify-full URL, running V1 from `8366069`;
- Blueprint Auto Sync **No** and Auto-Deploy **On Commit** (from the rollback sync);
- V2's variables still set on the service, because a sync never deletes a variable.

Afterwards (same day, 5.12) Auto Sync was restored to **Yes**: a sync from `main` changes
nothing ("Resources already up to date"), and no deploy followed.

Variables on the service now:

| Variable | Origin | V1 reads it | Second attempt |
| --- | --- | --- | --- |
| `UV_PYTHON_PREFERENCE` | first attempt | no | **delete before the sync (10.5)**: it is what broke the build |
| `APP_ENV`, `PYTHON_VERSION`, `UV_VERSION`, `FOOTBALL_SYNC_ENABLED`, `TRUSTED_PROXY_HOPS` | first attempt | no | keep; the sync sets the same values |
| `JWT_EXPIRES_IN` | first attempt | yes, `7d` = V1's default | keep |
| `NODE_ENV`, `NODE_VERSION` | V1 | yes | keep until V2 is accepted (a rollback needs them); V2 ignores them |
| `UV_NO_MANAGED_PYTHON` | not set yet | no | the sync adds it |
| `DATABASE_URL`, `JWT_SECRET`, `CLIENT_ORIGIN`, `FOOTBALL_DATA_ORG_TOKEN` | V1 (`sync: false`) | yes | unchanged |

### 5.12 Temporary Render validation (24 December 2026)

Done in a session with the owner's approval. First checked that it cannot cost anything:

- Render Hobby workspace with no payment method on file; $0.00 accrued;
- 18.6 of 750 free instance hours, 2 of 25 services, 0 of 500 pipeline minutes;
- Render offered the $7 plan by default; Free was chosen.

**Isolation.**

- Neon branch `v2-render-check`, created with schema only from `production` (no rows), with its
  own endpoint and a 1-day expiry.
- On it, a new role and database `ato_render_check`. The role's password lived only in one local
  process's memory and on the clipboard while the owner pasted it.
- `upgrade` built the schema from empty: `managed at 0001_baseline`. Then 10 fictional matches
  were inserted: 5 finished, 5 scheduled in February 2027.
- Free web service `ato-v2-render-check-7q4m`, from `develop` `de5f048`, with Auto-Deploy Off.
  It used the exact build and start commands and the plain variables of `render.yaml`.
- `JWT_SECRET` came from Render's Generate (32 bytes, never displayed). `CLIENT_ORIGIN` was
  `http://localhost:5173`.
- No football token, sync disabled, 0 hops. Nothing on it could reach production.
- The free plan cannot restrict access (IP rules need a paid plan). The service was unlisted,
  held only fictional data, and was deleted after the checks.

**Build and start (Render's log):**

- `Using Python version 3.14.10 via environment variable PYTHON_VERSION`;
- `Using uv version 0.13.13`;
- `Using CPython 3.14.10 interpreter at: /opt/render/project/python/Python-3.14.10/bin/python3.14`;
- `Installed 27 packages` from wheels (no compiling); the build took about 3 s, the upload 7 s;
- the start command: `Application startup complete` about 13 s after start, then
  `Your service is live`;
- only the harmless `VIRTUAL_ENV` warning (section 2); no other warning or error.

**API (39 checks from this Mac, all passed):**

- health `ok`/`ok`: verify-full TLS to Neon with Render's CA bundle works;
- `/api/provider`; the 12 security headers; `server: cloudflare` only;
- CORS for the configured origin only; preflight 204;
- `/docs`, `/redoc`, `/openapi.json` 404; unknown route 404;
- matches: 10, filters, ETag 304; analysis complete (head-to-head `unavailable` while sync is
  off); unknown match 404;
- register 201 (`no-store`), duplicate 409, login 200 with the rate-limit headers, wrong
  password 401, `me` (`private, no-cache`), tampered token 401, no token 401;
- predictions: create 201 with `Location`, duplicate 409, finished match 409, invalid score
  400, list with the match, edit 200, another user's prediction 403, delete 204, then 404;
- logout 204;
- warm latency from here: median 121 ms, p95 196 ms.

Two expectations of the test script were wrong, not the service:

- **No stale warning while the cache is fresh.** `meta.stale` and the "synchronization is
  disabled" warning appear only once `lastSyncedAt` is over 60 minutes old. Until then the
  response says `source: "cache"` with no warning. Smoke test 6.3 is corrected for this.
- **The forecast is under `data.analysis`**, not `data.prediction`.

**Load and memory.**

- 50 simultaneous analyses: all 200 in 3.6 s.
- 100 listings: 4.1 s.
- 200 mixed requests at 25 at a time: 10.3 s.
- Health uptime rose continuously (one process), and Events showed only the deploy: no restart
  and no out-of-memory.
- Memory cannot be read on the free plan; locally it was about 95-130 MB of the 512 MB limit.

**Frontend.** The local client (`VITE_API_URL` set to the service) against it, with a synthetic
account created through the API, so no password was typed into a page:

- home and dashboard showed the fictional season;
- match analysis worked;
- a prediction created, edited and deleted (with the confirm dialog), and the predictions list;
- logout, which removed the token;
- 375 px with no horizontal overflow;
- the console showed only the expected `401` from the signed-out `/api/auth/me` check.

**Removed afterwards:**

- the Render service (its URL returns 404; 2 services remain);
- the Neon branch with its role and database (3 branches remain: `production`,
  `pre-v2-20261224`, and `v2-rehearsal`, which expires by itself on 25 December);
- the local helper and the token file; the clipboard was emptied.

Production was never touched; V1 stayed `ok`/`ok` throughout.

## 6. Smoke tests

Claude can run the read-only checks 6.1-6.3 on request.

- [x] **6.1** `curl -s https://against-the-odds-api.onrender.com/api/health`: `status ok`,
      `database ok`. This proves verified TLS to Neon with Render's CA bundle. `GET /api/provider`
      names football-data.org.
- [x] **6.2** Headers and CORS:
      - the 12 security headers are present;
      - `server: cloudflare` comes from Render's edge and is expected (V1 shows it too), but there
        is no `server: uvicorn` and no `x-powered-by`;
      - `Origin: https://againsttheodds.vercel.app` gets `Access-Control-Allow-Origin`, and another
        origin gets none;
      - `/docs`, `/redoc` and `/openapi.json` return 404.
- [x] **6.3** `GET /api/matches`: 200, the saved season (380 matches), `meta.source` `cache`.
      While V1's last sync is under 60 minutes old the cache is fresh, with no warning. After
      that, `meta.stale` is true with the warning "...Football data synchronization is disabled
      on this server" (D4). Both are correct (5.12).
- [x] **6.4 (Owner)** In the browser, at desktop width and at a phone width:
      - log in with an existing account (password unchanged, session kept);
      - open a match and its analysis;
      - create, edit and delete a prediction;
      - log out.
- [x] **6.5 (Owner)** Register a release-test account and use it. Then delete it in the Neon SQL
      editor with `DELETE FROM users WHERE email = '<test email>';` (its predictions go with it).
- [x] **6.6 (Owner)** Render → Logs: only `[api]` and `[football]` one-line messages and
      Uvicorn's startup lines. No tokens, emails, bodies, SQL or tracebacks.

## 7. After the smoke tests

- [x] **7.1 Restore Render's automation (Owner).** Service Auto-Deploy and Blueprint Auto Sync
      back to the values written down in 10.4 (Auto-Deploy On Commit, Auto Sync Yes), so the
      follow-up changes in section 8 apply on merge. `main` then matches what is deployed, so
      turning Auto Sync on deploys nothing; confirm in Events.
- [x] **7.2 Tag (Owner, or Claude with approval).** An annotated tag `v2.0.0` on the merge
      commit, and a GitHub release. Push only that tag (`git push origin v2.0.0`).
- [x] **7.3 Bring `develop` level with `main`:** fast-forward `develop` to the merge commit.
- [x] **7.4** Close the draft rollback pull request without merging it, and keep the branch.

Monitoring for the first week (Owner). The daily routine, and how to tell Render's sleep/wake
cycles from crashes, are in [post-release.md](post-release.md), section 1:

- No restarts: the free plan shows no memory metrics (5.12), so watch Events for
  out-of-memory restarts, and check that `uptimeSeconds` in `/api/health` keeps rising between
  checks. A spin-down after 15 idle minutes is expected and is not a restart. Locally memory was
  about 95-130 MB of the 512 MB limit.
- 5xx responses are rare.
- The first request after a spin-down (15 minutes idle) answers within about a minute.
- Neon compute hours stay well inside 100 a month.
- No 429 responses for logins that users report (D5); once sync is on, no `429` lines from
  football-data.org.

## 8. Follow-up switches (each a reviewed change to `main`)

The checks that come before each switch are in [post-release.md](post-release.md). 4.5 can no
longer be measured on version 1, so section 3 there replaces it.

Each switch is a one-line change to `render.yaml`. Make it on a `hotfix/*` branch from `main`,
merge it by pull request (CI green), then bring the same change to `develop`. Since Render's GitHub
access was restored on 26 December 2026, the merge should sync and deploy by itself, but that has not
been observed yet. If nothing starts within about three minutes, use Blueprint → Manual sync
([after the release](post-release.md), section 4).

- [ ] **8.1 Turn on production sync (D4)** (deferred: the provider is contacted only after Phase 1
      planning has compared the alternatives) once 4.4 has passed and V2 is healthy (6.1 shows
      TLS works with Render's CA bundle). Set `FOOTBALL_SYNC_ENABLED: "true"`. Verify:
      - `GET /api/matches` gives `meta.stale` false and a fresh `lastSyncedAt`, which proves
        football-data.org TLS from Render;
      - no `[football] ... sync failed` line in the log.

      If it fails, the saved data keeps being served with a warning. Read the reason, then fix it
      or set `"false"` again. This is not a rollback trigger.
- [x] **8.2 Proxy hops (D5).** Done on 26 December 2026: `TRUSTED_PROXY_HOPS: "3"` (#23, commit
      `685332f`, applied with a Manual sync whose plan held only this variable). Render adds three
      `X-Forwarded-For` entries, so `"1"` would have changed nothing. Verified in production from two
      networks: separate counters, no fresh counter from spoofed or malformed headers, 429 at the
      21st attempt ([after the release](post-release.md), section 3). If that ever changes, set
      `"0"` again.

## 9. Rollback

- **9.1 Criteria (D6, approved).** Roll back if any of these happens within the first 30 minutes
  and is not understood:
  - the deploy does not go live;
  - an existing user cannot log in;
  - repeated 5xx responses;
  - wrong or missing predictions;
  - a memory restart.

  The owner decides. A stale-data warning alone is fixed forward. Render's own rollback cannot
  return to Node (different runtime), so a rollback is a pull request.
- **9.2 The rollback branch** `hotfix/restore-v1-2` (the second attempt's; `hotfix/restore-v1`
  was the first's, merged as #17). It is made from the final `develop` and changes only:
  - `server/` restored byte-for-byte from `v1.0.0` (the same files as on `main` today);
  - `render.yaml` back to V1's (runtime `node`, `rootDir: server`, `npm ci && npm run db:init`,
    `npm start`), except that `JWT_SECRET` is `sync: false` instead of `generateValue: true`.
    The existing secret is kept, so everyone stays logged in. Render does not document whether a
    sync regenerates a generated value. This is exactly `main`'s `render.yaml` at `8366069`.
  - `backend/tests/test_render_blueprint.py`, which then checks V1's Blueprint instead of V2's,
    so the required checks pass on the rollback pull request.

  The branch was made before the changes of 26 December (`TRUSTED_PROXY_HOPS`, team initials), so
  its merge now conflicts in `render.yaml` and `test_render_blueprint.py`. Resolve both with the
  rollback branch's version (`git checkout --theirs` while merging it into a branch made from
  `main`): the result then changes only the files above and keeps the later changes (checked on 26
  December, not merged). V1 ignores `TRUSTED_PROXY_HOPS`.

  It keeps `backend/`, the client and `.github/workflows/ci.yml`. So the required checks
  ("Backend (Python)", "Frontend") run and pass on its pull request, and branch protection is
  not bypassed. V1's own Node tests do not run in CI. `server/` is v1.0.0's code, released and
  tested, and it served production again after the first attempt.
- **9.3 Procedure** (used once, after the first attempt: 5.11).
  1. Service → Settings → Auto-Deploy: **Off**, and Blueprint Auto Sync: **No**, if they are not
     already. Otherwise the merge would start a deploy of the rollback commit with the Python
     settings at the same moment as the sync.
  2. Mark the draft rollback pull request ready, and merge it when its checks are green.
  3. Blueprint → Manual sync (it switches the service to Node and deploys `main`). Use Manual
     Deploy only if no deploy starts.
  4. The sync sets Auto-Deploy to On Commit (5.11); leave it, as V1 had it.
  5. V2's variables stay and V1 ignores them. `npm run db:init` runs `schema.sql` on the adopted
     database, which changes nothing (rehearsed, and seen in 5.11).
  6. Verify:
     - `/api/health` is `ok`/`ok`;
     - an existing user logs in, without being logged out;
     - a user who registered on V2 logs in;
     - predictions made on V2 are listed.

  No data is lost: V1 reads everything V2 wrote (rehearsed). Then bring `develop` level with
  `main` without rewriting history (as in 5.11: revert the rollback merge on `develop`, then the
  fix), and restore Auto Sync only after a sync shows "Resources already up to date".
- **9.4 Data damaged** (only then). Writes after the backup are lost in every option.
  1. **Primary:** the second attempt's restore-point branch (10.3; adopted, with the football
     data V1 saved last), or Neon's restore of `production` to a moment within the last 6
     hours. `pre-v2-20261224` is older: it is unadopted, and its matches predate V1's sync of
     24 December (users and predictions are the same). Point `DATABASE_URL` at the restored
     branch's endpoint (verify-full).
  2. **Secondary:** the second attempt's local dump (10.3). Check it first with
     `shasum -a 256 -c` against its `.sha256` file. Restore it into a new, empty Neon branch
     (Neon accepts its `pg_attver` options), or into standard PostgreSQL with the filter in 5.10.
     The two `CHECK` constraints then have a different wording, so V2's release command reports
     the database as incompatible and refuses `adopt` and `upgrade` until issue #15 is resolved.
     Both V1 and V2 serve it normally: the application never checks the catalog.
- **9.5 Undo the adoption** (only when staying on V1 for good): `DROP TABLE alembic_version;`
  in the Neon SQL editor. Nothing else changes (rehearsed).
- Record what happened in the release pull request, and update this checklist.

## 10. Second release window (needs the owner's explicit approval)

This replaces section 5 for the second attempt. It accounts for what the first attempt already
did:

- production is adopted;
- `DATABASE_URL` is verify-full;
- V1 rebuilt with it, and Render fetched the renamed repository;
- the build failure is fixed and validated on Render (5.11, 5.12).

After 10.11, continue with sections 6-9. Stop rules are the same as above: at a stop, do not
improvise; if production already changed, go to 9.3.

- [x] **10.1 Approval and time (Owner).** Explicit approval of this attempt. Choose a quiet time.
- [x] **10.2 Pre-checks (Claude, read only).**
      - `develop` is the release commit and contains `main` (`8366069`), and its CI is green.
      - No open pull requests except the rollback draft, if it is already open.
      - V1 `/api/health` is `ok`/`ok`, and the frontend loads.
      - Render's live deploy is `8366069`.
      - Production `inspect` (the URL read as in 4.3; it is already verify-full on Render):
        - `schema: managed at 0001_baseline`, with no `difference:` lines;
        - `next: nothing to do`.

        **Stop** on `unmanaged`, `incompatible`, `refused` or a TLS error. The adoption is never
        redone without a new decision.
      - Fingerprints in a READ ONLY transaction (as in 5.10).
        - Expected: users and predictions as recorded after the first attempt, unless people
          registered or predicted since.
        - Matches and `matches_id_seq` differ from 5.10, because V1 syncs football data itself
          (5.11).
        - The new values are the baseline for this window.
- [x] **10.3 Fresh backups (Owner, or Claude with approval).** The first attempt's backups
      predate V1's football sync and the adoption, so make new ones and keep the old ones.
      - Neon: a branch `pre-v2-2-<YYYYMMDD>` from `production`, with **"Automatically delete
        branch" off**. This is the primary restore point.
        - Check it read only, as in 5.10: `inspect` gives `managed at 0001_baseline`, and rows
          (md5) and sequences equal production's.
        - The free plan allows 10 branches; 3 exist today.
      - Local dump `~/Backups/against-the-odds/pre-v2-2-<YYYYMMDD>.dump`, plus its `.sha256`, as
        in 5.3 (direct endpoint, verify-full). This is the secondary copy.
        - `pg_restore --list` must show `TABLE DATA` for `users`, `matches`, `predictions` and
          `alembic_version`.
        - Verify it by the filtered restore into a throwaway local PostgreSQL 18 (5.10): rows
          and sequences must equal production's. The catalog is expected to differ only by the
          two reworded `CHECK` constraints (issue #15).
      - **Stop** if either backup cannot be verified.
- [x] **10.4 Freeze Render's automation (Owner).** Write the values down first (expected:
      Auto Sync Yes, Auto-Deploy On Commit). Then set Blueprint Auto Sync **No** and service
      Auto-Deploy **Off**.
- [x] **10.5 Remove the variable that broke the build (Owner).**
      - Service → Environment: delete **only** `UV_PYTHON_PREFERENCE`. A sync never deletes it,
        and with it set the Python build fails exactly as in 5.11.
      - Choose "Save, rebuild, and deploy". V1 rebuilds from `main` (V1 never reads this
        variable), which proves again that V1 builds and Render fetches the repository.
      - Wait until it is live, then check `/api/health` is `ok`/`ok`.
      - Leave every other variable as it is (the table in 5.11). **Stop** if V1 does not come
        back.
- [x] **10.6 Adoption and database URL: nothing to do.** Both were done in 5.4 and 5.5, and
      10.2 confirmed them.
- [x] **10.7 Rollback branch (Claude).**
      - Rebuild `hotfix/restore-v1-2` on the final `develop` (9.2).
      - Run the local checks: unit and database tests, Ruff, format, mypy, client lint and build.
      - Check that `server/` equals `v1.0.0`'s.
      - Keep it local until 10.8.
- [x] **10.8 Merge (Owner, or Claude with approval).**
      - Open a pull request from `develop` to `main`. Merge it with a merge commit once "Backend
        (Python)" and "Frontend" are green. A Docker Hub pull failure in CI is an outside fault:
        re-run the job (5.11).
      - Nothing deploys on Render (Auto Sync No, Auto-Deploy Off).
      - Vercel rebuilds the unchanged frontend; check https://againsttheodds.vercel.app.
      - Then push `hotfix/restore-v1-2` and open its pull request into `main` as a **draft**.
- [x] **10.9 Switch the service to Python (Owner).** Blueprint → Manual sync. Read the plan
      before approving it. Expected changes:
      - runtime `python`, `rootDir: backend`;
      - the build and start commands and the health check path;
      - `autoDeployTrigger` on commit;
      - `UV_NO_MANAGED_PYTHON` added;
      - the plain variables with the values they already have.

      **Do not approve** if the plan changes `DATABASE_URL`, `JWT_SECRET`, `CLIENT_ORIGIN` or
      `FOOTBALL_DATA_ORG_TOKEN`, or contains `UV_PYTHON_PREFERENCE`. Approve it otherwise. If
      the sync starts no deploy, use Service → Manual Deploy → "Deploy latest commit".
- [x] **10.10 Build log (Owner).** Expected, as on the temporary service (5.12):
      - `Using Python version 3.14.10 via environment variable PYTHON_VERSION`;
      - `Using uv version 0.13.13`;
      - `Using CPython 3.14.10 interpreter at: /opt/render/project/python/...`;
      - `Installed 27 packages`;
      - at start, `Application startup complete`, then live once `/api/health` passes;
      - the `VIRTUAL_ENV` warning is expected.

      V1 keeps serving until V2 is live. If the build or the health check fails, go to 9.3
      straight away.
- [x] **10.11 Pause auto-deploy again (Owner).** As soon as V2 is live, set Service →
      Auto-Deploy back to **Off**: the sync set it to On Commit (5.11). It stays Off until 7.1.
      Then run the smoke tests (section 6).

### 10.12 Record of the second window (24 December 2026)

Times are UTC. All by Claude in the owner's signed-in dashboards, with the owner's approval of
the whole window. No credential appeared in any output.

- 10.2 at 10:53: `main` = `8366069`, `develop` = `9ad9bb8` (contains `main`, CI green), no open
  pull requests, V1 `ok`/`ok`, frontend 200, live deploy `8366069`. Production `inspect`:
  PostgreSQL 18.7, `managed at 0001_baseline`, no differences, `next: nothing to do`.
  Baseline: users 2 (md5 `4af75d180df2`), matches 380 (`0b3751a407da`), predictions 2
  (`435b86d9a9bc`); sequences matches 8740, predictions 5, users 3.
- 10.3: Neon branch `pre-v2-2-20261224` (`br-dark-dream-am3r3uhe`, from LSN 0/29CD2A0, no
  expiry): `managed at 0001_baseline`, rows (md5) and sequences equal to production. Dump
  `pre-v2-2-20261224.dump` (23,288 bytes, mode 600, `.sha256` checked) taken with production
  unchanged during the dump; `TABLE DATA` for all four tables; the filtered restore into a
  throwaway PostgreSQL 18 gave rows and sequences equal to production (34 `pg_attver` lines
  removed; the two reworded `CHECK` constraints as expected, issue #15). `pre-v2-20261224` and
  the first dump are kept.
- Free plans: Render Hobby, no card, $0 (18.9 of 750 instance hours, 2 of 25 services); Neon
  free, 4 of 10 branches, about 5.7 of 100 CU-hours, 33 MB egress.
- 10.4: Auto Sync was Yes and Auto-Deploy On Commit; set to No and Off.
- 10.5: only `UV_PYTHON_PREFERENCE` deleted (17 variables left), "Save, rebuild, and deploy":
  V1 `8366069` live again at 10:59 (`dep-dcmflqjl550s738i46g0`), `ok`/`ok`. A synthetic
  `release-test-...@example.com` account and one prediction were then created on V1 (6.5).
- 10.7: `hotfix/restore-v1-2` = `b4082e6` on `9ad9bb8`; `server/` equals `v1.0.0`'s; local
  checks passed (unit 1254 / 174 skipped, all 1428, Ruff, format, mypy, client lint and build).
- 10.8: #18 merged at `1694ce7` (merge commit) with both required checks green; no Render
  deploy; Vercel deployed `1694ce7` (frontend 200). Rollback draft #19 opened, checks green.
- 10.9: the sync plan showed exactly: runtime `python-3`, build and start commands, Auto-Deploy
  trigger commit, root directory `backend`, new `UV_NO_MANAGED_PYTHON`. No secret variables, no
  `UV_PYTHON_PREFERENCE`. Approved.
- 10.10: `dep-dcmfouei0phs738ckl70` built as on the temporary service (Python 3.14.10, uv
  0.13.13, 27 packages, about 11 s); startup complete at 11:06:15; live at 11:06:18.
- 10.11: Auto-Deploy set back to Off right away.
- Section 6 (11:06-11:12):
  - 6.1-6.3 passed: health `ok`/`ok` (verified TLS to Neon), provider, 12 security headers,
    `server: cloudflare` only, CORS for the Vercel origin only, preflight 204, docs 404,
    matches 380 from the cache, ETag 304, details, analysis, bad id 400.
  - The V1-issued token works on V2 (`/api/auth/me` returns the same account), the V1
    prediction is listed, login with V1's bcrypt hash works, wrong password 401, edit 200,
    duplicate 409, delete 204, create 201, logout 204.
  - Three first-run failures were the smoke script's own mistakes (no stale warning while the
    cache is under 60 minutes old; the forecast is under `data.analysis`; `/me` returns the
    account under `data.user`). Re-checked with the right shapes: all pass.
  - Frontend at desktop and 375 px: home, dashboard and match analysis, no horizontal overflow,
    no console errors from the app. The logged-in browser journey (6.4) is left to the owner:
    the browser cannot be given a token or password without exposing it.
  - Load: 60 public requests, 10 at a time: all 200, median about 1 s, p95 about 2 s (0.1 CPU
    free instance), no restart.
  - Logs (6.6): startup lines only, no access log, no errors or tracebacks.
  - The test account and its prediction were deleted. Real users and predictions are byte
    for byte the baseline. Matches changed only by V1's own sync at 11:03:07 before the switch
    (md5 `b25b3a9d279e`, `matches_id_seq` 9120); V2 does not sync (D4).
- 7.1: Auto-Deploy On Commit and Auto Sync Yes restored; no deploy followed (Events).
- 7.3: `develop` fast-forwarded to `1694ce7` and pushed.
- Service variables now: the 17 above plus `UV_NO_MANAGED_PYTHON`. `NODE_ENV` and
  `NODE_VERSION` are V1 leftovers that V2 ignores.
- 6.4: the owner's manual acceptance test in the browser passed.
- 7.2: annotated tag `v2.0.0` on `1694ce7`, pushed alone; GitHub release published (11:18).
- 7.4: #19 closed without merging; `hotfix/restore-v1-2` kept for the monitoring period. Both
  verified backups (`pre-v2-*` Neon branches and dumps) are kept.
