# Production environment (version 2)

The settings the FastAPI backend reads when `APP_ENV=production`. They are set in Render's
dashboard (secrets) or `render.yaml` (plain values), never in files in the repository. A
production process reads only its environment: `backend/.env`, which names the local
development and test databases, is ignored even if one exists.

Version 2 is not deployed yet; see the [release checklist](release-checklist.md).

## Variables

| Variable | Where | Production value | Checked at startup |
| --- | --- | --- | --- |
| `APP_ENV` | render.yaml | `production` | Selects the production rules below. |
| `PORT` | Render | Set by Render (default 10000) | Used by the start command. |
| `DATABASE_URL` | Dashboard (secret) | Neon URL with `sslmode=verify-full`, `channel_binding=require` optional, no `sslrootcert` | Required; see "Database URL". |
| `TEST_DATABASE_URL` | — | Not set | Refused if set. |
| `JWT_SECRET` | Dashboard (secret) | Version 1's existing secret, unchanged | Required, at least 32 bytes. |
| `JWT_EXPIRES_IN` | render.yaml | `7d` | Must be a valid duration between 1 second and 100 years. |
| `CLIENT_ORIGIN` | Dashboard | `https://againsttheodds.vercel.app` | Required explicitly; each origin `https://host[:port]` (plain `http` only for localhost), no path or wildcard. |
| `TRUSTED_PROXY_HOPS` | render.yaml | `0` at cutover; `3` once approved: Render adds three `X-Forwarded-For` entries (measured 24 Dec 2026, [after the release](post-release.md), section 3; checklist 8.2) | Required explicitly; 0-10. See "Login rate limit and proxy hops". |
| `FOOTBALL_PROVIDER` | render.yaml | `football-data` | The fictional fixtures provider is refused. |
| `FOOTBALL_DATA_ORG_TOKEN` | Dashboard (secret) | The production key | Required when sync is enabled. |
| `FOOTBALL_DATA_ORG_BASE_URL` | default | `https://api.football-data.org/v4` | Must be HTTPS. |
| `FOOTBALL_COMPETITION`, `FOOTBALL_SEASON`, `FOOTBALL_CACHE_TTL_MINUTES` | render.yaml | `PL`, `2026`, `60` | Validated types. |
| `FOOTBALL_SYNC_ENABLED` | render.yaml | `false` at cutover; `true` once the provider usage rights and Render's connectivity are verified (release checklist 8.1) | Only the production service ever syncs; development never does. |
| `LOCK_STARTED_MATCHES` | render.yaml | `true` | Read as version 1 does. |
| `PYTHON_VERSION`, `UV_VERSION` | render.yaml | `3.14.10`, `0.13.13` | Render's build. |
| `UV_NO_MANAGED_PYTHON` | render.yaml | `1` | Makes uv use Render's Python (the project's uv settings accept only uv-managed Python). Render's Python build also sets it. Never set `UV_PYTHON_PREFERENCE`: uv refuses the two together and the build fails (first release attempt, 24 Dec 2026). A Blueprint sync never deletes a variable, so a removed one is deleted by hand. |

A startup refusal names every missing or invalid setting and never shows a value. Values never
appear in logs or error messages.

## Database URL

- `sslmode=verify-full`: the server's certificate chain and host name are verified (Neon's
  default `sslmode=require` would not verify them in libpq). Version 1's node-postgres treats
  both modes the same way, so the same URL works for both versions.
- Certificates: the operating system's CA bundle (Python's default CA file, else a standard
  location such as Debian and Ubuntu's `/etc/ssl/certs/ca-certificates.crt`; which one Render has
  is confirmed by the health check at the release), found by the application, because the libpq inside
  psycopg's binary package looks for `sslrootcert=system` in a directory that does not exist. An
  absolute `sslrootcert` path to a certificate file may be given instead. Without a bundle,
  startup is refused.
- Endpoint: direct or pooled (`-pooler`). With the pooled endpoint, prepared statements are
  turned off; the application uses no session state. Migrations always use the direct endpoint.
- Refused: IP address or Unix socket hosts, several hosts, the local development and test
  databases, roles and ports, parameters other than host, port, dbname, user, password, sslmode,
  sslrootcert, channel_binding, connect_timeout and application_name, and libpq variables that
  could redirect the connection (`PGHOSTADDR`, `PGSERVICE` and others).
- Each new connection checks the database and role named in the URL, that the role is not a
  superuser, and that TLS is in use. Pool: 5 connections plus 5 overflow, 10-second wait,
  recycled after 5 minutes, checked before use (Neon closes connections when it suspends after 5
  idle minutes).
- The session time zone is never set: prediction timestamps are formatted in the server's
  default time zone, as in version 1 on the same server.

## Start command

```
uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1 --no-server-header --no-access-log --no-proxy-headers
```

- One worker: the login rate limit and the football sync state live in memory per process.
- `--no-proxy-headers`: Render sets `FORWARDED_ALLOW_IPS="*"`; the application counts proxy hops
  itself with `TRUSTED_PROXY_HOPS`, so a client cannot choose its address.
- `--no-access-log`: Uvicorn's access log would write query strings. `--no-server-header`: as
  version 1.
- No migration runs at startup, and startup opens no database connection and makes no provider
  request.

## Login rate limit and proxy hops

Login and registration allow 20 attempts per 15 minutes per client address. With
`TRUSTED_PROXY_HOPS=0` (the setting until Render's proxy is verified), the address is the
connection's peer, which on Render is Render's proxy. So all users share the limit (one counter
per proxy address). About 20 attempts from everyone together in 15 minutes make further logins
and registrations fail with 429 for up to 15 minutes, and anyone can cause that deliberately.
Accounts are no easier to guess, because every guess counts against the shared limit.
`X-Forwarded-For` is ignored. Users who are already logged in are unaffected (tokens last 7
days), and no other endpoint is limited.

Render's routing adds three `X-Forwarded-For` entries after anything the client sent: the
client, a Cloudflare edge address and a Render-internal address (measured on 24 December 2026,
[after the release](post-release.md), section 3). With `TRUSTED_PROXY_HOPS=3`, the counted
address is the real client, and a client cannot change it. With `1` (version 1's
`trust proxy 1`), it would be the Render-internal address, still shared by everyone. Changing the
setting needs approval (release checklist 8.2).

## Security behaviour in production

- API documentation (`/docs`, `/redoc`, `/openapi.json`) is disabled.
- Helmet's 12 security headers on every response, CORS only for `CLIENT_ORIGIN`, JSON bodies up
  to 20 KB, login and registration limited to 20 attempts per 15 minutes per client address.
- Tokens: HS256 only, `sub`, `iat` and `exp` required. Passwords: bcrypt cost 12, compatible with
  version 1's hashes.
- Errors and logs carry safe one-line descriptions only: no tokens, bodies, emails, SQL,
  connection strings or tracebacks.
- Health check: `GET /api/health` runs `SELECT 1`; 200 `ok`/`ok`, or 503 when the database is
  unreachable (as version 1).

## Resources (measured locally, not a promise for Render)

On an Apple-silicon laptop against a local TLS PostgreSQL 18 with 380 matches: startup to the
first healthy response about 0.7 s; about 95 MB for the Python process (115 MB with the `uv`
wrapper) after startup and 130 MB under load; median latency 1-8 ms per endpoint; 50
simultaneous analyses in about 0.3 s; at most 10 database connections. A login costs one bcrypt
check of about 230 ms of CPU here (version 1's bcryptjs: about 270 ms), so on Render's 0.1 CPU a
login may take a few seconds, as it already does in version 1. Render's free plan has 512 MB of
memory and spins down after 15 minutes without traffic.
