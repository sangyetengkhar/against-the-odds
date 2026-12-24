# Version 2 production release checklist

The first release of the Python backend (v2.0.0). **Nothing in sections 3-7 has been done.**
Production still runs version 1 (Express on Render, React on Vercel, PostgreSQL on Neon) from
`main` = `v1.0.0`. The release needs the owner's explicit approval. Every step that touches
Render, Neon, Vercel, `main` or a tag is done by the owner, or in a session only with the owner's
approval.

Work in order. Each step names who does it, the command or the dashboard page, the expected
result, and when to **stop**. Record each result in the release pull request. At a stop, do not
improvise: if production already changed, go to section 7 (rollback); otherwise end the release.

Who: **Owner** = needs the owner's dashboard access, credentials or decision. **Claude** = can be
done in a session after the owner approves the release, never with production credentials.

## 1. What is ready (verified locally, December 2026)

| Area | State | Evidence |
| --- | --- | --- |
| Production database rules | Done | `app/db/production.py`: `sslmode=verify-full`, the system CA bundle, direct or pooled endpoint, identity and TLS checked on every connection; `backend/.env` is never read in production. Unit tests, plus `check_tls.py` on a real TLS server. |
| Production settings check | Done | Startup refuses incomplete settings: `CLIENT_ORIGIN` and `TRUSTED_PROXY_HOPS` must be explicit, origins HTTPS, no fixtures provider, a token when syncing. |
| Football request limit | Done | Every provider request ends within 10 s (DNS, connect, TLS, every read); tested against real local servers. |
| Release migration command | Done | `python -m app.db.release inspect\|adopt\|upgrade`, seven rehearsal scenarios (`backend/migrations/README.md`). |
| `render.yaml` | Done, not applied | Python runtime, `rootDir: backend`, locked install, the approved start flags, secrets `sync: false`. |
| Release and rollback | Rehearsed | `backend/tests/release_rehearsal/`: backup and restore, adoption, the V2 journey, V1 (Express) on the adopted database reading V2's data, and V2 reading V1's. |
| Licensing review | Done, decisions open | `docs/football-data-providers.md`, decisions R1-R4. |

Still unverified, each with a step below:

- Render's Python and uv behaviour, and its CA bundle (5.7, 6.1, 6.3);
- Render's `X-Forwarded-For` handling (6.6);
- Render fetching the renamed repository (5.3);
- whether Neon's catalog matches the local snapshot (4.6);
- the production JWT secret, if it was ever replaced by hand (4.3);
- real football-data.org TLS (6.3);
- performance on Render's 0.1 CPU (monitoring).

## 2. Confirmed facts (24 December 2026)

Confirmed by the owner in the dashboards, or checked read-only:

- **Render:** service `against-the-odds-api`, native Node runtime, free plan, Virginia. Managed by
  a Blueprint (`render.yaml` on `main`, Auto Sync on). Root directory `server`. The repository is
  shown under the old GitHub name, which redirects.
- **Render's deployed commit is `1185d4d`, not `v1.0.0` (`9dd41c5`).** Under `server/` the two
  differ only in `server/.env.example`, which is never read at runtime, and `render.yaml` is
  identical. So production runs v1.0.0's code. `1185d4d` changed `render.yaml`, and a Blueprint
  sync always deploys. `9dd41c5` changed a file inside `server/`, so with "On Commit" auto-deploy
  it would have deployed too. Either the service's auto-deploy is not "On Commit", or that deploy
  failed (step 4.1 finds out which).
- **V1's environment** (from V1's `render.yaml` and live checks): every variable V2 reads has the
  same name. `CLIENT_ORIGIN` allows exactly `https://againsttheodds.vercel.app` (a CORS check).
  The football token works (V1 synced on 24 December).
- **`JWT_SECRET`** was created by V1's Blueprint with `generateValue: true`: a random base64
  256-bit value (about 44 characters), above V2's 32-byte minimum, unless someone replaced it by
  hand (step 4.3).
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
  - A failed deploy leaves the previous deploy serving. A new deploy must pass its health check
    within 15 minutes.
  - Render's own rollback cannot cross runtimes, and free-plan build artifacts expire after 7
    days.
  - Variables marked `sync: false` keep their dashboard values. Dashboard variables that are not
    in `render.yaml` are kept.
  - Render's edge is Cloudflare, so responses carry `server: cloudflare` with V1 and V2 alike.
  - Render's docs do not describe `X-Forwarded-For`.
- **GitHub:**
  - `main` = `v1.0.0` = `9dd41c5`;
  - `develop` = `ee8e21b`: 32 commits ahead, contains `main` (no conflicts), CI green, skipped
    by Vercel;
  - `main` requires a pull request with "Backend (Python)" and "Frontend";
  - no open pull requests; the only release is v1.0.0.

## 3. Owner decisions before approving the release (recommendations)

- [ ] **D1 Approve Stage D** once section 4 passes. Recommended: approve.
- [ ] **D2 Crest images (R1).** Recommended: keep V1's crests unchanged for v2.0.0. The release
      does not change that exposure, and keeping the frontend unchanged keeps this a pure backend
      swap. The lowest-risk end state is the initials monogram (licence terms 9.2); decide that
      as a separate frontend change.
- [ ] **D3 Development key (R2).** Recommended: keep development without sync. Only production
      uses the key, which fits clause 2.3. Register a separate free key only when development
      needs live data (Phase 1).
- [ ] **D4 Live sync on V2.** Recommended: yes (`FOOTBALL_SYNC_ENABLED=true`, as in
      `render.yaml`). Without it, V2 would serve the data saved at cutover indefinitely. Only one
      backend runs at a time, so only one ever syncs.
- [ ] **D5 Proxy hops.** Recommended: `TRUSTED_PROXY_HOPS=1`, the same rule as V1's
      `trust proxy 1`, with check 6.6 mandatory. If 6.6 fails, set 0. That makes the login limit
      shared by every client, which is safe but stricter.
- [ ] **D6 Rollback.** Recommended: the owner decides. Roll back if any of these happens within
      the first 30 minutes and is not understood:
      - the deploy does not go live;
      - an existing user cannot log in;
      - repeated 5xx responses;
      - wrong or missing predictions;
      - a memory restart.

      A stale-data warning alone (sync failing) is fixed forward, not rolled back.

## 4. Preparation (before the window; read-only for production)

- [ ] **4.1 Render deploy history and auto-deploy (Owner, read-only).**
      - Service → Events: did a deploy of `9dd41c5` run and fail, or never start?
      - Service → Settings → Build & Deploy: the "Auto-Deploy" value.
      - Overlapping deploys: "Wait" or "Override".

      **Stop** if V1's recent builds fail: the rollback depends on a V1 build succeeding.
- [ ] **4.2 Render repository (Owner).** The service shows the old repository name. Until Render
      fetches from the renamed repository, connectivity is unconfirmed: the redirect lasts only
      until someone registers `sangyetenphel`. Step 5.3's rebuild of V1 confirms it. If that
      build cannot fetch the repository: Blueprint → Settings, or the service's Settings →
      Repository, and select `sangyetengkhar/against-the-odds` (a reconnection, so only within
      the approved release).
- [ ] **4.3 JWT secret length (Owner; optional given section 2).** The value is never shown,
      typed or sent anywhere.
      - In Render → Environment, use the copy button on `JWT_SECRET`.
      - In a local terminal, run `pbpaste | tr -d '\n' | LC_ALL=C wc -c`, then `pbcopy < /dev/null`
        to empty the clipboard.
      - Turn off Universal Clipboard and clipboard-history apps first, so the value stays on
        this Mac.
      - Expected: 43-44 for the generated value, and at least 32 in any case.
      - **Stop** if it is shorter. V2 refuses a short secret, and the deploy would fail with V1
        still serving. A rotation would then be a separate decision, because it signs every user
        out once.
- [ ] **4.4 Production database URL for V2 (Owner).** Use the URL Render has now (pooled or
      direct, either works), with `sslmode=verify-full` instead of `sslmode=require`. Keep
      `channel_binding=require` and add no `sslrootcert`. V1's node-postgres verifies with either
      mode, so V1 accepts this URL (rehearsed locally).
- [ ] **4.5 Local tools (Owner).** On the machine that runs the migration:
      - the repository at `develop`;
      - `cd backend && uv sync --locked`;
      - PostgreSQL 18 client tools. `pg_dump --version` shows 18.x; Neon recommends a client at
        least as new as the server, and a minor version difference is fine.
- [ ] **4.6 Read-only inspection of production (Owner; changes nothing).** Run it early, so a
      schema difference is found before the window. Neon may hold objects that the local
      snapshot lacks.

      ```bash
      cd backend
      export APP_ENV=production DATABASE_URL='<production DIRECT URL, verify-full>'
      uv run --locked python -m app.db.release inspect
      unset DATABASE_URL APP_ENV
      ```

      The command runs in a READ ONLY transaction. Expected output:
      - `database neondb on <direct host>:5432 as neondb_owner`;
      - `server: PostgreSQL 18.7, session time zone GMT`;
      - `schema: unmanaged`, with no `difference:` lines;
      - `next: adopt`.

      The output contains no secrets; send it for review. **Stop** on `incompatible`, or on a
      TLS or identity error.
- [ ] **4.7 Rehearsal on a Neon branch (Owner; needs the Stage D approval because it creates a
      branch).**
      - In the Neon console → Branches → Create branch from `production`, named
        `v2-rehearsal`. Keep the default "delete after 1 day".
      - Take its **direct** URL, with verify-full as in 4.4.
      - Run `inspect`, then
        `uv run --locked python -m app.db.release adopt --confirm neondb@<branch host>`, then
        `inspect` again.
      - Expected: the same row counts before and after; `managed at 0001_baseline`;
        `committed`; `next: nothing to do`.
      - Delete the branch, or let it expire.

## 5. Release window

Choose a quiet time. Express keeps serving throughout: adoption only adds the `alembic_version`
table, and V1 works on the adopted database (rehearsed).

- [ ] **5.1 Backup (Owner).**
      - In the Neon console, create a branch `pre-v2-<date>` from `production`, and **turn off
        "Automatically delete branch"** (the console deletes after 1 day by default). This branch
        is the restore point. The free plan can also restore `production` to any moment in the
        last 6 hours, and allows 1 manual snapshot (Backup & restore → Create snapshot), which
        never expires.
      - Then dump over the **direct** endpoint, and keep the dump outside the repository:

      ```bash
      mkdir -p -m 700 ~/Backups/against-the-odds
      pg_dump --format=custom --no-owner --no-privileges \
        --file ~/Backups/against-the-odds/pre-v2-<date>.dump "$DATABASE_URL"
      shasum -a 256 ~/Backups/against-the-odds/pre-v2-<date>.dump > ~/Backups/against-the-odds/pre-v2-<date>.dump.sha256
      pg_restore --list ~/Backups/against-the-odds/pre-v2-<date>.dump | grep 'TABLE DATA'
      ```

      Expected: lines for `TABLE DATA public users`, `matches` and `predictions`.
      **Stop** if the dump fails.
- [ ] **5.2 Adopt production (Owner).** Run `inspect`, then `adopt --confirm
      neondb@<production direct host>`, then `inspect`, as in 4.7, against the production direct
      URL.
      - Expected: as in the rehearsal, with production's row counts.
      - If it reports `Rows or sequence values changed` (Express wrote at that moment), the
        command rolled back: run it again.
      - **Stop** on anything else.
- [ ] **5.3 Render environment and a V1 rebuild (Owner).** Service → Environment:
      - change only `DATABASE_URL` to the verify-full URL from 4.4;
      - choose "Save, rebuild, and deploy".

      Everything else comes from the Blueprint sync in 5.6: the variables with values in
      `render.yaml` (`APP_ENV`, `TRUSTED_PROXY_HOPS`, `FOOTBALL_SYNC_ENABLED`, `PYTHON_VERSION`,
      `UV_*` and so on). `JWT_SECRET`, `CLIENT_ORIGIN` and `FOOTBALL_DATA_ORG_TOKEN` keep their
      values (`sync: false`). Keep `NODE_ENV` and `NODE_VERSION`: a rollback to Express needs
      them.

      Wait for the deploy, then check that `/api/health` is `ok`/`ok`. This one deploy proves
      three things:
      - V1 works with the verify-full URL;
      - V1 still builds, which the rollback depends on;
      - Render can fetch the renamed repository.

      **Stop** if it fails: restore the old URL.
- [ ] **5.5 Merge (Owner, or Claude with approval).** Open a pull request from `develop` to
      `main`. With CI green ("Backend (Python)" and "Frontend"), merge it with a merge commit.
      The merge also rebuilds the frontend on Vercel. The frontend is unchanged apart from a
      comment and the Node engine field; check https://againsttheodds.vercel.app afterwards.
- [ ] **5.6 Switch the service to Python (Owner watches).**
      - **Blueprint service (this service):** the merge itself makes the switch. Auto Sync applies
        `render.yaml`: runtime `python`, `rootDir: backend`, the build and start commands, the
        health check and the plain variables. Then it deploys. Check Dashboard → Blueprints for the
        sync result.
      - Render's docs do not say how the sync's deploy is ordered against a commit auto-deploy.
        A deploy of the merge commit with the old Node settings fails (`server/` is gone) and
        changes nothing. Only one deploy runs at a time.
      - **Not a Blueprint (fallback only):** in Settings → Build & Deploy → Edit (Update Source), set:
        - Runtime: Python 3;
        - Root Directory: `backend`;
        - Build Command: `uv sync --locked --no-dev`;
        - Start Command:
          `uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1 --no-server-header --no-access-log --no-proxy-headers`;
        - Health Check Path: `/api/health`.

        Then run Manual Deploy → Deploy latest commit. Turn auto-deploy back on once section 6
        passes.
- [ ] **5.7 Build log (Owner).** Expected, in order:
      - uv `0.13.13`;
      - `Using CPython 3.14.10` from Render's own Python, not a download;
      - `Installed ... packages`, with no compiling of psycopg or bcrypt;
      - the deploy goes live after `/api/health` passes.

      If the build or the health check fails, Render keeps the previous (V1) instance serving.
      **Stop** and go to 7.1. Do not leave the service like this: its settings are already
      Python's, and Render's docs do not say what a free instance starts after a spin-down in
      that state.

## 6. Smoke tests after the deploy

Claude can run the read-only checks 6.1-6.3 and 6.6 on request.

- [ ] **6.1** Run `curl -s https://against-the-odds-api.onrender.com/api/health`. Expected:
      `status ok` and `database ok`, which proves verified TLS to Neon. `GET /api/provider`
      names football-data.org.
- [ ] **6.2** Headers and CORS:
      - the 12 security headers are present. `server: cloudflare` comes from Render's edge and
        is expected (V1 shows it too). There is no `server: uvicorn` header and no
        `x-powered-by`;
      - a request with `Origin: https://againsttheodds.vercel.app` gets
        `Access-Control-Allow-Origin`; another origin gets none;
      - `/docs`, `/redoc` and `/openapi.json` return 404.
- [ ] **6.3** `GET /api/matches` returns 200. After the first sync, `meta.stale` is false and
      `lastSyncedAt` is fresh. This proves football-data.org TLS on Render, because the client
      fails closed. If the data is stale with a warning, read the Render log line
      `[football] ... sync failed: <reason>`.
- [ ] **6.4 (Owner)** In the browser:
      - log in with an existing account (password unchanged, session kept);
      - open a match and its analysis;
      - create, edit and delete a prediction;
      - log out.

      Check at desktop width and at a phone width.
- [ ] **6.5 (Owner)** Register a release-test account and use it. Then delete it in the Neon SQL
      editor with `DELETE FROM users WHERE email = '<test email>';` (its predictions are deleted
      with it).
- [ ] **6.6 Proxy check.**
      - From one network, make two login attempts with a wrong password, the second with
        `X-Forwarded-For: 203.0.113.7`.
      - Expected: the `RateLimit` header's `remaining` drops by one each time (the same counter).
      - Then make one attempt from another network (a phone). Expected: its counter is separate.
      - If the spoofed header gets a fresh counter, set `TRUSTED_PROXY_HOPS=0` and redeploy.
- [ ] **6.7 (Owner)** Render → Logs shows only `[api]` and `[football]` one-line messages and
      Uvicorn's startup lines. No tokens, emails, bodies, SQL or tracebacks.
- [ ] **6.8 Tag (Owner, or Claude with approval).** An annotated tag `v2.0.0` on the merge
      commit, and a GitHub release. Push only that tag (`git push origin v2.0.0`), never
      `--tags`.

Monitoring for the first week (Owner):

- Render Metrics: memory below about 400 MB of the 512 MB limit, and no restarts. Local
  measurements were about 115 MB at start and 130 MB under load.
- 5xx responses are rare.
- The first request after a spin-down (free plan, 15 minutes idle) answers within about a minute.
- Neon compute hours stay well inside the free plan's 100 a month.
- No `429` lines from football-data.org.

## 7. Rollback

Triggers (decided by the owner, D6): the health check failing after the deploy, existing users
unable to log in, repeated 5xx responses, wrong data, memory restarts.

- **7.1 The deploy never went live** (the build or the health check failed). V1 keeps serving,
  but the Blueprint sync has already set the service to Python. Revert promptly, as in 7.2
  (steps 1-2). For a non-Blueprint service, switch the settings back. Nothing else needs undoing:
  the adopted database and the verify-full URL both work for V1.
- **7.2 V2 is live and must go back to V1.** Render's own rollback only redeploys builds of the
  *same* runtime, so it cannot return to Node.
  1. (Owner, or Claude with approval) Revert the release merge on `main` in a pull request
     (`git revert -m 1 <merge commit>`). `main` then describes V1 again (`server/` and V1's
     `render.yaml`).
     In the same pull request, change `JWT_SECRET` in V1's `render.yaml` from
     `generateValue: true` to `sync: false`. Render's docs do not say whether a sync regenerates
     an existing generated value, and a new secret would sign every user out.
     The revert also removes `.github/workflows/ci.yml` (v1.0.0 has none), so the required
     checks never report on that pull request. `main`'s protection does not apply to
     administrators, so the owner merges it with "Merge without waiting for requirements".
  2. Blueprint service: merging the revert syncs `runtime: node`, `rootDir: server`, the build
     command `npm ci && npm run db:init` and the start command `npm start`, and deploys V1. Not a
     Blueprint: switch those settings back by hand (Update Source → Node), then deploy the latest
     commit.
  3. Leave `FOOTBALL_SYNC_ENABLED` and the other V2 variables in place: V1 ignores them.
     `npm run db:init` runs `schema.sql` on the adopted database, which changes nothing
     (rehearsed).
  4. Verify: `/api/health` is `ok`/`ok`; an existing user logs in; a user who registered on V2
     logs in (the bcrypt hashes are compatible); predictions made on V2 are listed. All of this
     was rehearsed.

  No data is lost: V1 reads everything V2 wrote. The `alembic_version` table stays, and it is
  harmless.
- **7.3 Data was damaged** (only then). Restore from the Neon branch `pre-v2-<date>`, or use
  Neon's restore to a point in time (within 6 hours on the free plan), or `pg_restore` the dump
  into a new branch and point `DATABASE_URL` at it. Writes made after the backup are lost.
  Verify the dump's checksum first: `shasum -a 256 -c pre-v2-<date>.dump.sha256`.
- **7.4 Undo the adoption** (only when staying on V1 for good and a clean V1 schema is wanted).
  Run `DROP TABLE alembic_version;` in the Neon SQL editor. Nothing else changes (rehearsed).
- Record what happened in the release pull request, and update this checklist.
