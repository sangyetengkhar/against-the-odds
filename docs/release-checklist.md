# Version 2 production release checklist

The first release of the Python backend (v2.0.0). **Section 4 is done (results in 4.7). In
section 5, the rehearsal (5.2) and the backup (5.3) are done (results in 5.10); nothing else in
sections 5-9 has been done. Production is not adopted.**
Production still runs version 1 (Express on Render, React on Vercel, PostgreSQL on Neon) from
`main` = `v1.0.0`. Stage D (sections 5-9) needs the owner's approval, given only after every
item in section 4 has passed (D1). Every step that touches Render, Neon, Vercel, `main` or a tag
is done by the owner, or in a session only with the owner's approval.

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
| `render.yaml` | Done, not applied | Python runtime, `rootDir: backend`, locked install, the approved start flags, secrets `sync: false`, `TRUSTED_PROXY_HOPS=0` and `FOOTBALL_SYNC_ENABLED=false` at cutover (D4, D5). |
| Release and rollback | Rehearsed | `backend/tests/release_rehearsal/`: backup and restore, adoption, the V2 journey, V1 (Express) on the adopted database reading V2's data, and V2 reading V1's. |
| Rollback branch | Prepared | `hotfix/restore-v1`: V1's `server/` and `render.yaml` back, V2's code and CI kept (section 9.2). |
| Licensing review | Done, R1 open | `docs/football-data-providers.md`, decisions R1-R4. |

Still unverified, each with a step below:

- Render's Python and uv build, and its CA bundle (5.9, 6.1);
- Render's `X-Forwarded-For` handling across networks (4.5 partly done, 8.2);
- Render fetching the renamed repository (5.6; see the M1 finding in 4.7);
- the football-data.org key's account and plan (4.4, deferred to 8.1);
- football-data.org TLS from Render (8.1);
- performance on Render's 0.1 CPU (monitoring).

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
  - A service's auto-deploy can be On Commit, After CI Checks Pass, or Off. `render.yaml` sets no
    `autoDeployTrigger`, so a sync keeps the dashboard value.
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
  - `develop` contains `main` (no conflicts) and is skipped by Vercel;
  - `main` requires a pull request with "Backend (Python)" and "Frontend";
  - no open pull requests; the only release is v1.0.0.

## 3. Decisions (owner, 24 December 2026)

- **D1 Stage D:** conditionally approved. It starts only after every item in section 4 has
  passed.
- **D2 Crest images (R1):** keep the existing crests temporarily. The licensing question stays
  open: the crests being shown today does not establish permission (terms 9.2). The release
  changes nothing about them, and R1 is decided separately.
- **D3 Development:** football synchronisation stays disabled in development (no key used
  there).
- **D4 Production sync:** off at cutover (`FOOTBALL_SYNC_ENABLED=false`). It is turned on in a
  separate change (8.1), only after the provider usage rights (4.4) and V2's connectivity on
  Render are verified. Until then, V2 serves the matches V1 saved last, with the warning "Football
  data synchronization is disabled on this server". Results and fixtures do not update in that
  time, so keep the gap short. Predictions still lock at each saved kick-off time.
- **D5 Proxy hops:** `TRUSTED_PROXY_HOPS=0` until Render's proxy behaviour is verified (4.5, 8.2).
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
  the release, or 8.2 after it) and switch to 1 hop as soon as it passes.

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

## 5. Release window (controlled)

Choose a quiet time. Express keeps serving until 5.8. Adoption only adds the `alembic_version`
table, and V1 works on the adopted database (rehearsed). Turning off the automation first means
nothing deploys by itself: no deploy of the merge commit with V1's old settings, and no sync
before the owner starts it.

- [ ] **5.1 Freeze Render's automation (Owner).** Write down the current values first.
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
- [ ] **5.4 Adopt production (Owner).** With the production direct URL (4.3 step 2): `inspect`,
      then `adopt --confirm neondb@<production direct host>`, then `inspect`, as in 5.2.
      - If it reports `Rows or sequence values changed` (Express wrote at that moment), it
        rolled back: run it again.
      - **Stop** on anything else. Then `unset NEON_URL`.
- [ ] **5.5 Database URL for V2 (Owner).** Render → Service → Environment → `DATABASE_URL`.
      Change only `sslmode=require` to `sslmode=verify-full` in the existing value (pooled or
      direct, either works; today's value is the direct endpoint with `sslmode=require` and no
      other parameter). Keep every other parameter, and add no `sslrootcert`. Choose
      "Save, rebuild, and deploy". V1's node-postgres verifies with either mode (rehearsed). Leave
      every other variable alone: `NODE_ENV` and `NODE_VERSION` are needed for a rollback, and the
      Blueprint sync in 5.8 sets V2's variables.
- [ ] **5.6 V1 rebuild check (Owner).** Wait for that deploy. Then check `/api/health` is
      `ok`/`ok`, and a page load works. This one deploy proves three things:
      - V1 works with the verify-full URL;
      - V1 still builds, which a rollback relies on;
      - Render can fetch the renamed repository.

      If the repository cannot be fetched: service Settings → Repository → select
      `sangyetengkhar/against-the-odds` (a reconnection, within this approved window). **Stop** if
      V1 fails: restore the old URL.
- [ ] **5.7 Merge (Owner, or Claude with approval).**
      - Open a pull request from `develop` to `main`. With "Backend (Python)" and "Frontend"
        green, merge it with a merge commit.
      - Nothing deploys on Render: Auto Sync and Auto-Deploy are off.
      - Vercel rebuilds the frontend, which is unchanged apart from a comment and the Node engine
        field; check https://againsttheodds.vercel.app.
      - Then push the rollback branch (9.2) and open its pull request into `main` as a **draft**,
        so its CI has already run if it is ever needed.
- [ ] **5.8 Switch the service to Python (Owner).**
      - Blueprint → **Manual sync**. It applies `render.yaml` (runtime `python`,
        `rootDir: backend`, the build and start commands, the health check and the plain
        variables) and deploys `main`.
      - If the sync applies the settings but starts no deploy, use Service → Manual Deploy →
        "Deploy latest commit".
      - `JWT_SECRET`, `CLIENT_ORIGIN`, `DATABASE_URL` and `FOOTBALL_DATA_ORG_TOKEN` keep their
        values (`sync: false`).
- [ ] **5.9 Build log (Owner).** Expected, in order:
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

## 6. Smoke tests

Claude can run the read-only checks 6.1-6.3 on request.

- [ ] **6.1** `curl -s https://against-the-odds-api.onrender.com/api/health`: `status ok`,
      `database ok`. This proves verified TLS to Neon with Render's CA bundle. `GET /api/provider`
      names football-data.org.
- [ ] **6.2** Headers and CORS:
      - the 12 security headers are present;
      - `server: cloudflare` comes from Render's edge and is expected (V1 shows it too), but there
        is no `server: uvicorn` and no `x-powered-by`;
      - `Origin: https://againsttheodds.vercel.app` gets `Access-Control-Allow-Origin`, and another
        origin gets none;
      - `/docs`, `/redoc` and `/openapi.json` return 404.
- [ ] **6.3** `GET /api/matches`: 200, the saved season, `meta.stale` true with the warning
      "...Football data synchronization is disabled on this server" (D4).
- [ ] **6.4 (Owner)** In the browser, at desktop width and at a phone width:
      - log in with an existing account (password unchanged, session kept);
      - open a match and its analysis;
      - create, edit and delete a prediction;
      - log out.
- [ ] **6.5 (Owner)** Register a release-test account and use it. Then delete it in the Neon SQL
      editor with `DELETE FROM users WHERE email = '<test email>';` (its predictions go with it).
- [ ] **6.6 (Owner)** Render → Logs: only `[api]` and `[football]` one-line messages and
      Uvicorn's startup lines. No tokens, emails, bodies, SQL or tracebacks.

## 7. After the smoke tests

- [ ] **7.1 Restore Render's automation (Owner).** Service Auto-Deploy and Blueprint Auto Sync
      back to the values written down in 5.1, so the follow-up changes in section 8 and a
      rollback apply on merge.
- [ ] **7.2 Tag (Owner, or Claude with approval).** An annotated tag `v2.0.0` on the merge
      commit, and a GitHub release. Push only that tag (`git push origin v2.0.0`).
- [ ] **7.3 Bring `develop` level with `main`:** fast-forward `develop` to the merge commit.
- [ ] **7.4** Close the draft rollback pull request without merging it, and keep the branch.

Monitoring for the first week (Owner):

- Render Metrics: memory below about 400 MB of 512 MB, and no restarts. Locally it was about
  115 MB at start and 130 MB under load.
- 5xx responses are rare.
- The first request after a spin-down (15 minutes idle) answers within about a minute.
- Neon compute hours stay well inside 100 a month.
- No 429 responses for logins that users report (D5); once sync is on, no `429` lines from
  football-data.org.

## 8. Follow-up switches (each a reviewed change to `main`)

Each switch is a one-line change to `render.yaml`. Make it on a `hotfix/*` branch from `main`,
merge it by pull request (CI green), then bring the same change to `develop`. With Auto Sync on,
the merge syncs and redeploys. Otherwise use Blueprint → Manual sync.

- [ ] **8.1 Turn on production sync (D4)** once 4.4 has passed and V2 is healthy (6.1 shows
      TLS works with Render's CA bundle). Set `FOOTBALL_SYNC_ENABLED: "true"`. Verify:
      - `GET /api/matches` gives `meta.stale` false and a fresh `lastSyncedAt`, which proves
        football-data.org TLS from Render;
      - no `[football] ... sync failed` line in the log.

      If it fails, the saved data keeps being served with a warning. Read the reason, then fix it
      or set `"false"` again. This is not a rollback trigger.
- [ ] **8.2 One proxy hop (D5)** once 4.5 has passed (on V1 before the release), or as a measured
      trial. Set `TRUSTED_PROXY_HOPS: "1"`, then run the 4.5 commands against V2 straight away.
      If a spoofed header gets a fresh counter, or two networks share one counter, set `"0"`
      again. A short trial cannot weaken anything beyond today's V1 behaviour, which already uses
      one hop.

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
- **9.2 The rollback branch** `hotfix/restore-v1` is prepared from `develop`. Before the window,
  rebuild it on the release commit (`git rebase` onto the final `develop`). It changes only two
  things:
  - `server/` restored byte-for-byte from `v1.0.0`;
  - `render.yaml` back to V1's (runtime `node`, `rootDir: server`, `npm ci && npm run db:init`,
    `npm start`), except that `JWT_SECRET` is `sync: false` instead of `generateValue: true`.
    The existing secret is kept, so everyone stays logged in. Render does not document whether a
    sync regenerates a generated value.

  It keeps `backend/`, the client and `.github/workflows/ci.yml`. So the required checks
  ("Backend (Python)", "Frontend") run and pass on its pull request, and branch protection is
  not bypassed. V1's own Node tests do not run in CI. `server/` is v1.0.0's code, released and
  tested.
- **9.3 Procedure.**
  1. Mark the draft rollback pull request ready, and merge it when its checks are green.
  2. With Auto Sync on, the merge syncs and deploys V1. Otherwise use Blueprint → Manual sync
     (and Manual Deploy if no deploy starts).
  3. V2's variables stay and V1 ignores them. `npm run db:init` runs `schema.sql` on the adopted
     database, which changes nothing (rehearsed).
  4. Verify:
     - `/api/health` is `ok`/`ok`;
     - an existing user logs in, without being logged out;
     - a user who registered on V2 logs in;
     - predictions made on V2 are listed.

  No data is lost: V1 reads everything V2 wrote (rehearsed). Then bring `develop` level with
  `main` before any further work.
- **9.4 Data damaged** (only then). Writes after the backup are lost in every option.
  1. **Primary:** the restore-point branch `pre-v2-20261224` (an exact copy: same catalog, rows
     and sequences, verified in 5.10), or Neon's restore of `production` to a moment within the
     last 6 hours. Point `DATABASE_URL` at the restored branch's endpoint (verify-full).
  2. **Secondary:** the local dump. Check it first:
     `cd ~/Backups/against-the-odds && shasum -a 256 -c pre-v2-20261224.sha256`. Restore it into a
     new, empty Neon branch (Neon accepts its `pg_attver` options), or into standard PostgreSQL
     with the filter in 5.10. The two `CHECK` constraints then have a different wording, so V2's
     release command reports the database as incompatible and refuses `adopt` and `upgrade` until
     issue #15 is resolved. Both V1 and V2 serve it normally: the application never checks the
     catalog.
- **9.5 Undo the adoption** (only when staying on V1 for good): `DROP TABLE alembic_version;`
  in the Neon SQL editor. Nothing else changes (rehearsed).
- Record what happened in the release pull request, and update this checklist.
