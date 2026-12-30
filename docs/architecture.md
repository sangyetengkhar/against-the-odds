# Architecture (version 2)

This describes version 2, live since
[v2.0.0](https://github.com/sangyetengkhar/against-the-odds/releases/tag/v2.0.0) (24 December
2026), and the code on `develop`. Version 1
([v1.0.0](https://github.com/sangyetengkhar/against-the-odds/tree/v1.0.0)) used an Express
backend.

The design goal is a single, modular application that one person can run, test and deploy on
free-tier hosting. It is a modular monolith: one frontend, one backend process and one PostgreSQL
database. There are no microservices, message queues, caches outside PostgreSQL, background
workers or container orchestration, and none are planned until a measured need appears.

```
Browser ── React single-page app (Vercel)
              │  JSON over HTTPS, only through client/src/services/api.js
              ▼
           FastAPI backend (one Uvicorn process)
              ├── routes ─ dependencies (auth, rate limit) ─ validation
              ├── services: auth, matches, predictions, football
              ├── repositories: parameterised SQL (SQLAlchemy Core, psycopg 3)
              ├── prediction engine (pure Python, standard library only)
              └── football provider client (HTTPX2) ──► football-data.org
              ▼
           PostgreSQL (schema managed by Alembic)
```

## Frontend

- React 19, Vite 8, React Router 7 and Tailwind CSS v4, in plain JavaScript (`client/`).
- Pages load data with the `useApi` hook, and `src/services/api.js` is the only module that calls
  the backend (`VITE_API_URL`). The browser never calls a football data provider.
- The frontend is unchanged by the backend migration: version 2 keeps version 1's API contract.

## Backend

Python 3.14 (managed by uv), FastAPI and Uvicorn, Pydantic settings (`backend/`).

| Package | Responsibility |
| --- | --- |
| `app/config.py` | Settings: the only module that reads the environment |
| `app/main.py` | `create_app()`: routers, middleware order, error handlers |
| `app/api/` | HTTP layer: lifespan (resources), JSON responses and ETags, errors, security headers and CORS, JSON body parsing, path matching, auth dependency, route modules |
| `app/auth/` | Tokens (PyJWT, HS256), passwords (bcrypt), validation, login rate limit, service, repository |
| `app/matches/` | Match listing, details and analysis; repository |
| `app/predictions/` | Personal predictions: validation, service, repository |
| `app/football/` | Provider registry, football-data.org client, fictional fixtures, rate limiter, caching and synchronisation service |
| `app/prediction/` | The prediction engine |
| `app/canonical/` | The project's own football data: sources, imports, rules, what was known when |
| `app/historical/` | The application's internal, read-only way to that data, and how the saved matches relate to it |
| `app/db/` | Engine and connection safety, health check, migrations |

A request goes route → dependencies → validation → service → repository. Routes contain no SQL,
and services and repositories know nothing about HTTP. Errors are raised as `AppError` and
rendered by one handler as `{ "error": { "message", "details"? } }`; successful responses are
`{ "data", "meta"? }`. Endpoints are synchronous; FastAPI runs them in its thread pool, so shared
state (rate limiters, the football service's single-flight maps) is protected by locks.

The application owns one database engine, one HTTP client and one football service. They are
created when the app starts and closed when it stops; importing or creating the app opens
nothing.

## Database access

- PostgreSQL, accessed with SQLAlchemy 2 Core (synchronous) and psycopg 3. There is no ORM: each
  repository function runs one parameterised SQL statement, the same SQL as version 1.
- Reads use a connection that rolls back anything uncommitted; writes run in a transaction.
- Connection settings are strict: every value must be in the URL, connection-redirecting libpq
  variables are refused, and each new connection checks its database, role, address, port and
  privileges. The application opens its own database in development and in production; tests use
  the protected test lifecycle.
- Production (`app/db/production.py`): the URL in `DATABASE_URL` must use `sslmode=verify-full`
  with the system CA bundle (psycopg's bundled OpenSSL cannot find the system certificates by
  itself, so the application resolves them to the bundle file) or an explicit certificate file;
  local development and test databases, roles and servers are refused; each new connection checks
  its database, role, that it is not a superuser, and that TLS is in use. Neon's pooled endpoint
  works without prepared statements; connections are recycled after 5 minutes and checked before
  use (Neon closes them when it suspends). The session time zone is never set, so timestamps match
  version 1 on the same server. A production process reads only its environment, never
  `backend/.env`, and refuses to start with incomplete settings
  ([production environment](production-environment.md)).

## Schema migrations

Alembic with hand-written, reviewed revisions (`backend/migrations/`). The first revision is an
immutable baseline identical to version 1's `database/schema.sql`. An existing version 1 database
is adopted only if its catalog matches the baseline exactly; anything else is refused with every
difference listed. Upgrades run in one transaction under an advisory lock. The Alembic command
line cannot reach a database; migrations run only through `app.db.migrations`: on the protected
test database, on the local development database through `python -m app.db.development`, and at a
release through the release command (`python -m app.db.release`), which
needs an explicit confirmation of the target and refuses Neon's pooled endpoint. Nothing migrates
at startup. See
[`backend/migrations/README.md`](../backend/migrations/README.md).

## Authentication

- Accounts are compatible with version 1: bcrypt hashes (cost 12) and HS256 JWTs with the same
  claims, so existing users can sign in on either backend with the same secret.
- Tokens are sent as `Authorization: Bearer`. Logging out is stateless (the client drops the
  token).
- Registration and login share a fixed-window limit of 20 attempts per 15 minutes per client
  address. The client address is the connection's own unless `TRUSTED_PROXY_HOPS` is set. Production
  uses 3 on Render, and accepts the forwarded address only when the proxies behind it look like
  Render's route (`app/api/client_address.py`); otherwise the connection's own address counts.
- Authenticated responses are `Cache-Control: private, no-cache`, token responses `no-store`.

## Football data

- One provider is active at a time: football-data.org (real data) or fictional fixtures
  (generated locally for development). Provider, competition and season form a scope, and rows of
  different scopes never mix.
- The season is cached in PostgreSQL for 60 minutes. Requests are throttled to the plan's limit;
  after a failure, stale data is served with a warning and the provider is left alone for a
  cooldown. Concurrent requests share one provider call. Fictional data is never substituted for
  real data.
- Synchronisation is off by default (`FOOTBALL_SYNC_ENABLED=false`), and it is off in production:
  the app serves the data saved before the version 2 release. It is turned on in a separate change
  once the provider usage rights and Render's connectivity are verified. Development never syncs.
- The API returns the provider's crest and emblem addresses, but the frontend shows team initials
  and requests no images, because the rights belong to the clubs. `SHOW_LICENSED_IMAGES` in
  `client/src/utils/licensedImages.js` restores them once the app may use them.
- Every provider request ends within 10 seconds: the client's network backend limits each
  operation (name lookup, connect, TLS handshake, every read and write) to the time left.
- Provider options for later phases are compared in
  [football-data-providers.md](football-data-providers.md).
- The project's own data for several competitions, seasons and sources is in `app/canonical/`
  ([football-data-foundation.md](football-data-foundation.md)). The application can read it internally through
  `app/historical/`, but no endpoint, prediction or forecast uses it, and production does not have it. The planned
  way there is in [application-integration.md](application-integration.md), and its release in
  [phase-1-release.md](phase-1-release.md).
- Experiments with forecast models are in `backend/research/`, offline and with libraries that production does not install.
  The application never imports it ([prediction-evaluation.md](prediction-evaluation.md)).

## Prediction engine

A weighted statistical model, not machine learning: five weighted factors (form 35%, attack 25%,
defence 20%, home advantage 10%, head-to-head 10%) combine into an edge that splits the expected
total goals between the teams, and a Poisson model turns each side's expected goals into
scoreline and outcome probabilities. The engine is pure (standard library
only, no database or network) and gives exactly the results of the version 1 JavaScript engine,
checked against recorded outputs. Changes to the algorithm are future work (see the
[roadmap](roadmap.md)) and need their own evaluation.

## Testing

- pytest. Unit tests (the default run) need no database or network: opening either fails the
  test.
- Database tests (`APP_ENV=test`) run only against the dedicated local test database
  (`against_the_odds_test`, loopback port 5433, role `ato_test`). A guard validates the URL before
  connecting and the server's identity after, and an advisory lock stops two runs, or a run and
  the test API server, from overlapping.
- Version 1 compatibility is checked against recorded Express results: the API contract (every
  route), repository and football service scenarios, prediction engine golden files and
  authentication vectors. See [`backend/tests/EXPRESS_RECORDINGS.md`](../backend/tests/EXPRESS_RECORDINGS.md).
- Ruff (lint and format) and mypy (strict) for Python; ESLint and a production build for the
  frontend.

## Local development

| Service | Port |
| --- | --- |
| Frontend (Vite) | 5173 |
| API (FastAPI) | 8000 |
| PostgreSQL 18 | 5433 (localhost only) |

Separate development (`against_the_odds`) and test (`against_the_odds_test`) databases, each with
its own ordinary role. Setup and commands are in the [README](../README.md#getting-started).

## Continuous integration

GitHub Actions (`.github/workflows/ci.yml`) runs on pushes to `develop` and on pull requests into
`main` and `develop`: the locked Python install, Ruff, mypy, unit tests, every database test on a
throwaway PostgreSQL 18 server shaped like the local test database (the guard is not relaxed for
CI), the migration snapshot check, and the frontend's install, lint and build. It uses read-only
permissions, actions pinned by commit and synthetic credentials, and deploys nothing. `main`
requires a pull request with both checks passing; `main` and `develop` refuse force pushes and
deletion.

## Deployment strategy

- Today: `main` (version 1) deploys automatically to Vercel (frontend), Render (Express, free
  plan) and Neon (PostgreSQL). Other branches never deploy.
- Version 2 will replace the Express service with the FastAPI service on Render in one planned,
  approved release: the production database backed up and adopted into the migrations, `develop`
  merged into `main`, the same Render service switched to Python (`render.yaml`), and the checks
  in the [release checklist](release-checklist.md). The frontend and database stay where they
  are. Rolling back means switching the service back to Node: version 1 works on the adopted
  database and reads everything version 2 wrote (rehearsed locally).
- Model training, when it arrives, runs offline (locally or in a one-off job), never inside the
  web process; the deployed app only loads results or model parameters.
- A separate staging environment is not needed yet. It becomes worth adding (for example a second
  free Render service and a Neon branch) when releases become frequent or risky enough to justify
  it.
