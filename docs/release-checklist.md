# Version 2 production release checklist

The first release of the Python backend (v2.0.0). **Nothing in sections 2-7 has been done.**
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

Each of the following can only be checked in production, and each has a step below:

- Render's Python and uv behaviour, and the CA bundle on Render;
- Render's `X-Forwarded-For` handling;
- the Render-GitHub connection after the username change;
- Neon's PostgreSQL version and time zone;
- the production JWT secret's length;
- real football-data.org TLS;
- performance on Render's 0.1 CPU.

## 2. Owner decisions before approving the release

- [ ] **D1 Approve Stage D** (this checklist), including merging `develop` into `main`, the tag
      and the deployment.
- [ ] **D2 Crest images (R1).** Either keep V1's crests unchanged, or show the initials monogram
      (a separate frontend change, made before the release).
- [ ] **D3 Development key (R2).** Either register a separate free football-data.org key for
      development later, or keep development without sync (the current state). Production keeps
      its key either way.
- [ ] **D4 Live sync on V2.** `render.yaml` sets `FOOTBALL_SYNC_ENABLED=true`, so V2 takes over
      the synchronisation Express does today. Only one service ever syncs.
- [ ] **D5 Proxy hops.** `TRUSTED_PROXY_HOPS=1` (as V1's `trust proxy 1`), kept only if the check
      in step 6.6 passes. Otherwise 0, and every client then shares one login rate limit counter.
- [ ] **D6 Rollback.** Who decides a rollback, and the triggers in section 7.

## 3. Preparation (days before; read-only)

- [ ] **3.1 Render service type (Owner).** Dashboard → Blueprints: is `against-the-odds-api` part
      of a Blueprint? Record yes or no. The answer decides the order in section 5.
- [ ] **3.2 Render repository after the GitHub rename (Owner).**
      - Where: Service → Settings → Build & Deploy → Repository. Today it shows
        `sangyetenphel/against-the-odds`, the old name.
      - Why connectivity is unconfirmed: GitHub redirects the old name only until someone
        registers `sangyetenphel`, no Render deploy has run since the rename, and Render's docs do
        not describe renames.
      - Expected: the repository picker lists `sangyetengkhar/against-the-odds`.
      - Selecting it there is a reconnection, so do it only as part of the approved release.
      - Confirm it with a deploy of the unchanged `main` (Manual Deploy → Deploy latest commit).
        This rebuilds v1.0.0 and changes nothing for users.
      - **Stop** if the repository is not listed. The Render GitHub app may need access to the
        renamed repository (GitHub → Settings → Applications).
- [ ] **3.3 JWT secret length (Owner; never shown to anyone).**
      - In Render → Environment, copy the value of `JWT_SECRET`.
      - In a local terminal, run `pbpaste | tr -d '\n' | wc -c`.
      - Copy something else afterwards, to clear the clipboard.
      - Expected: at least 32 (bytes, for an ASCII secret).
      - **Stop** if it is shorter. V2 refuses a short secret, so plan a rotation instead (every
        user is signed out once).
      - Never replace or print the secret. V2 reuses it unchanged, so existing sessions stay
        valid.
- [ ] **3.4 Neon facts (Owner).** In the Neon console, record for the project:
      - the PostgreSQL major version. Expected 18: the schema check compares catalog text from
        the same major version. **Stop** on a different major version until the snapshots are
        reviewed for it;
      - the direct endpoint host (the one without `-pooler`);
      - whether Render's `DATABASE_URL` uses the pooled or the direct host.
- [ ] **3.5 Production database URL for V2 (Owner).** Use the same Neon credentials, with these
      changes:
      - `sslmode=verify-full` instead of `sslmode=require`;
      - keep `channel_binding=require` if present;
      - no `sslrootcert`.

      V1 uses node-postgres 8.23 and pg-connection-string 2.14, which treat `require` and
      `verify-full` the same way (both verify). So this URL works for V1 too.
- [ ] **3.6 Local tools (Owner).** On the machine that runs the migration:
      - the repository at the release commit;
      - `uv`, then `cd backend && uv sync --locked`;
      - PostgreSQL 18 client tools (`pg_dump --version` shows 18.x).

## 4. Rehearsal on a copy of production (Owner, before the window)

Use a Neon branch (a copy-on-write copy), never the production branch itself.

- [ ] **4.1** Neon console → Branches → Create branch from the production branch, named
      `v2-rehearsal`. Copy its **direct** connection string and change `sslmode` as in 3.5.
- [ ] **4.2** In a terminal (the URL stays in this shell only; never in a file or a chat):

      ```bash
      cd backend
      export APP_ENV=production DATABASE_URL='<branch direct URL, verify-full>'
      uv run --locked python -m app.db.release inspect
      ```

      Expected output:
      - `database <name> on <branch host>:5432`;
      - `server: PostgreSQL 18.x, session time zone <zone>`. Record the zone: V1 and V2 both use
        the server's default, so prediction timestamps match;
      - `schema: unmanaged`, with no `difference:` lines;
      - `next: adopt`.

      **Stop** on `incompatible` (send the listed differences for review; never stamp), or on a
      TLS or connection error.
- [ ] **4.3** Run
      `uv run --locked python -m app.db.release adopt --confirm <database>@<branch host>`.
      Expected: the same row counts before and after, `managed at 0001_baseline`, `committed`.
- [ ] **4.4** Run `inspect` again. Expected: `managed at 0001_baseline`, `next: nothing to do`.
- [ ] **4.5** Run `unset DATABASE_URL APP_ENV`, then delete the branch in the Neon console.
      Record the results in the release pull request.

## 5. Release window

Choose a quiet time. Express keeps serving throughout: adoption only adds the `alembic_version`
table, and V1 works on the adopted database (rehearsed).

- [ ] **5.1 Backup (Owner).**
      - In the Neon console, create a branch `pre-v2-<date>` from production. This is an instant
        restore point; the free plan can also restore to any time in the last 6 hours.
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
- [ ] **5.2 Adopt production (Owner).** Repeat steps 4.2-4.4 against the production direct URL.
      - Expected: as in the rehearsal, with production's row counts.
      - If it reports `Rows or sequence values changed` (Express wrote at that moment), the
        command rolled back: run it again.
      - **Stop** on anything else.
- [ ] **5.3 Render environment (Owner).** In Service → Environment, choose "Save" without
      deploying if offered.
      - Change `DATABASE_URL` to the verify-full URL from 3.5.
      - Add `APP_ENV=production`, `TRUSTED_PROXY_HOPS=1`, `FOOTBALL_SYNC_ENABLED=true`,
        `JWT_EXPIRES_IN=7d`, `PYTHON_VERSION=3.14.10`, `UV_VERSION=0.13.13` and
        `UV_PYTHON_PREFERENCE=only-system`.
      - Keep `JWT_SECRET`, `CLIENT_ORIGIN`, `FOOTBALL_DATA_ORG_TOKEN` and the other `FOOTBALL_*`
        variables unchanged.
      - Keep `NODE_ENV` and `NODE_VERSION`: a rollback to Express needs them.

      If saving redeploys V1, wait for it and check that `/api/health` is `ok`/`ok`. That also
      proves V1 works with the verify-full URL. **Stop** if V1's health check fails, and restore
      the old URL.
- [ ] **5.4 Disable auto-deploy (Owner; only if 3.1 = not a Blueprint).** Settings → Auto-Deploy
      → Off, so the merge does not deploy before the runtime is switched.
- [ ] **5.5 Merge (Owner, or Claude with approval).** Open a pull request from `develop` to
      `main`. With CI green ("Backend (Python)" and "Frontend"), merge it with a merge commit.
      The merge also rebuilds the frontend on Vercel. The frontend is unchanged apart from a
      comment and the Node engine field; check https://againsttheodds.vercel.app afterwards.
- [ ] **5.6 Switch the service to Python (Owner).**
      - **Blueprint service:** the merge syncs `render.yaml` (runtime `python`,
        `rootDir: backend`, the build and start commands, the health check and the plain
        variables) and deploys. Check Dashboard → Blueprints for the sync result.
      - **Not a Blueprint:** in Settings → Build & Deploy → Edit (Update Source), set:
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
      **Stop** and keep V1 (section 7.1).

## 6. Smoke tests after the deploy

Claude can run the read-only checks 6.1-6.3 and 6.6 on request.

- [ ] **6.1** Run `curl -s https://against-the-odds-api.onrender.com/api/health`. Expected:
      `status ok` and `database ok`, which proves verified TLS to Neon. `GET /api/provider`
      names football-data.org.
- [ ] **6.2** Headers and CORS:
      - the 12 security headers are present, and there is no `Server` header;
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

- **7.1 The deploy never went live** (the build or the health check failed). V1 keeps serving.
  Undo 5.6 (for a non-Blueprint service, switch the settings back as in 7.2) and investigate.
  Nothing else changed: the adopted database and the verify-full URL both work for V1.
- **7.2 V2 is live and must go back to V1.** Render's own rollback only redeploys builds of the
  *same* runtime, so it cannot return to Node.
  1. (Owner, or Claude with approval) Revert the release merge on `main` in a pull request
     (`git revert -m 1 <merge commit>`). `main` then describes V1 again (`server/` and V1's
     `render.yaml`).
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
