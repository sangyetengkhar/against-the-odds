# Version 2 production release checklist

A checklist for the first release of the Python backend. Nothing here has been done: the release
needs its own approval, and until then production keeps running version 1 (Express on Render,
React on Vercel, PostgreSQL on Neon) from `main`. Work through the list in order, record each
result in the release's pull request, and stop at the first item that fails.

## 1. Before the release

- [ ] **Render Python runtime.** Confirm Render's native Python runtime supports Python 3.14 and
      how it is selected (`.python-version` in `backend/`, or an environment variable). If 3.14 is
      not available, decide between a supported version (and test the whole suite on it in CI) and
      a Docker service. The free plan stays.
- [ ] **Locked dependency installation.** The build installs exactly `uv.lock`:
      `uv sync --locked --no-dev` (uv installed in the build, at the version CI uses). Confirm
      that the psycopg and bcrypt wheels install for Render's platform without compiling.
- [ ] **Production start command.**
      `uv run --locked --no-dev uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-server-header --no-access-log --no-proxy-headers`,
      one worker (the login rate limit and the football cache's in-memory state are per process).
- [ ] **Uvicorn security flags.** `--no-server-header` (Express sent none), `--no-access-log`
      (Uvicorn's access log would write query strings), `--no-proxy-headers` (the app counts proxy
      hops itself). Confirm all three in the deployed command.
- [ ] **render.yaml.** Rewrite it for the Python service (it still describes Express on
      `develop`), including the health check path `/api/health` and the build without
      `npm run db:init`. Render's Node version setting no longer applies to the backend.
- [ ] **Production environment variables.** `APP_ENV=production`, `DATABASE_URL` (Neon, see TLS
      below), `JWT_SECRET`, `JWT_EXPIRES_IN` if not `7d`, `CLIENT_ORIGIN` set to the Vercel
      origin, `TRUSTED_PROXY_HOPS` (see below), `LOCK_STARTED_MATCHES`, the football settings
      including `FOOTBALL_DATA_ORG_TOKEN`. Set them in Render's dashboard, never in files. Remove
      Express-only variables afterwards.
- [ ] **Production database support in the code.** `app.db.engine` refuses `APP_ENV=production`
      until the Neon connection rules (TLS, endpoint, time zone) are implemented and tested; that
      is a reviewed change before the release.
- [ ] **JWT secret continuity.** Reuse the existing production secret so that users stay signed
      in, provided it is at least 32 bytes (Python refuses shorter ones). If it is shorter, plan a
      rotation: every user is signed out once.
- [ ] **Account and password compatibility.** bcrypt hashes from bcryptjs verify in Python and
      tokens are identical (tested with recorded vectors). On a restored copy of production,
      confirm a test account created there before the copy can sign in through the Python API.
      Never use real users' passwords.
- [ ] **Neon backup.** Immediately before the release: a Neon restore point or branch, plus a
      `pg_dump` stored outside the repository. Note the PostgreSQL major version.
- [ ] **Schema compatibility.** On a copy of production (Neon branch or local restore with the
      same major version), `inspect_schema` must report `unmanaged` with no differences. Any
      difference stops the release for a reviewed plan.
- [ ] **Alembic baseline adoption, rehearsed.** On the copy: `upgrade(adopt=True)`, confirm the
      revision is the head and row counts are unchanged, then run the API contract steps and the
      frontend journey against it. A release-time migration command still has to be built (the
      Alembic command line is deliberately disabled); see
      [`backend/migrations/README.md`](../backend/migrations/README.md).
- [ ] **Neon TLS verification.** Connect with `sslmode=verify-full` and the system certificates
      (`sslrootcert=system`), matching Express's certificate checking. Neon's default
      `sslmode=require` does not verify the server. Confirm the psycopg wheel finds Render's
      certificates. Prefer Neon's direct endpoint; with the pooled endpoint, disable prepared
      statements and use no session state.
- [ ] **Neon time zone.** Prediction responses include PostgreSQL's own timestamp text in the
      session time zone. Compare with what Express returns on Neon today and keep it identical.
- [ ] **football-data.org TLS verification.** On Linux the HTTP client verifies certificates
      against the system CA bundle (and fails closed without one). Confirm on Render that a bundle
      is found and `api.football-data.org` verifies; environment certificate variables are ignored
      by design.
- [ ] **Trusted proxy and client address.** Verify that Render appends exactly one
      `X-Forwarded-For` entry for the real client and that a client-supplied header cannot change
      the counted address; only then set `TRUSTED_PROXY_HOPS=1`. Otherwise every client shares the
      proxy's address for the login rate limit.
- [ ] **Authentication rate limit.** 20 attempts per 15 minutes per client address, in memory per
      process: confirm one Uvicorn worker, and that a restart resetting the counters is acceptable.
- [ ] **HTTP request time limits.** Football requests have per-phase timeouts and a 10-second
      deadline checked between reads, but no guaranteed total time (a slow server can stretch a
      request). Accept this, or add a hard limit, before relying on live sync.
- [ ] **Waiting callers.** Requests waiting on another request's season sync or head-to-head fetch
      give up after 60 seconds. Review this against Render's request timeout and the cold start.
- [ ] **Connection pool performance.** Pool 5 + 5 overflow against Neon's connection limit for the
      plan; test concurrency with the real HTTPX2 and database pools (the tests use mocks for the
      HTTP side).
- [ ] **Render memory and CPU.** Measure the Python service's memory at start and under load
      against the free plan's limits.
- [ ] **Cold start.** The free plan sleeps after inactivity. Time the first request after a sleep
      (Express takes about 50 seconds) and confirm the frontend's loading states cope with it.
- [ ] **Frontend API compatibility.** The contract tests cover every route against recorded
      Express responses. Before release, run the frontend against the release candidate on the
      production copy and check desktop and 375px widths. The frontend's `VITE_API_URL` stays the
      same if the Render URL does not change.
- [ ] **Provider synchronisation configuration.** Only one backend may synchronise at a time.
      Enable `FOOTBALL_SYNC_ENABLED=true` on the Python service only when Express stops. The
      production token stays in Render's environment only.

## 2. Release window

- [ ] Merge `develop` into `main` through a pull request (CI green), with a merge commit; tag
      `v2.0.0` with an annotated tag and a GitHub release.
- [ ] Stop writes on Express, run `inspect_schema` read-only on production, then adopt in one
      transaction and confirm the revision and row counts.
- [ ] Deploy the Python service with the new `render.yaml` and environment.

## 3. Smoke tests after deployment

Use a dedicated release-test account, deleted afterwards.

- [ ] `GET /api/health`: `ok`/`ok`; `GET /api/provider` names football-data.org.
- [ ] Response headers: the 12 security headers, CORS for the Vercel origin only, no `Server`
      header; docs and `/openapi.json` return 404.
- [ ] Matches list, a match, an analysis; a sync happens once and is cached.
- [ ] Register, log in, `GET /api/auth/me`, create, edit and delete a prediction, log out.
- [ ] An existing account signs in without resetting its password (if the secret was kept).
- [ ] Render logs show only the API's safe one-line messages, with no tokens, bodies or SQL text.

## 4. Rollback

- [ ] Before the Python API takes traffic: if adoption fails, drop `alembic_version` (adoption
      changes nothing else) or restore the backup, and restart Express.
- [ ] After it takes traffic: redeploy the previous `main` commit (v1.0.0's Express service still
      works on the adopted schema, which is unchanged apart from `alembic_version`). Restore the
      backup only if data was damaged, accepting that writes since the backup are lost.
- [ ] Record what happened and update this checklist.
