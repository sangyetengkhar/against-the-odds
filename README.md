# Against the Odds

*Predict the unpredictable.*

Against the Odds is a full-stack football analytics web app. It shows real Premier League fixtures and results, gives each match a statistical forecast, and lets users save and track their own predictions. It was built as my term project for CSC 372. It is an analytics project, not a betting service.

- Live app: <https://againsttheodds.vercel.app>
- Backend API: <https://against-the-odds-api.onrender.com/api/health>
- Source code: <https://github.com/sangyetenphel/against-the-odds>

## Features

- Real 2026/27 Premier League fixtures and results from football-data.org, browsable by matchweek with status filters and team search
- A statistical forecast for every match: win/draw/loss probabilities, predicted score and expected goals
- Match analysis showing how each factor affected the forecast, plus team season statistics, recent form and head-to-head results
- User registration, login and logout
- Create, view, edit and delete personal predictions, with accuracy tracking (predictions lock at kickoff)
- Responsive layout for desktop and mobile

## Technology Stack

- Frontend: React 19, Vite, React Router, Tailwind CSS v4 (JavaScript)
- Backend: Node.js, Express 5, `pg` (plain SQL, no ORM), JWT, bcrypt
- Database: PostgreSQL
- External API: football-data.org (free plan)
- Hosting: Vercel (frontend), Render (backend), Neon (database)

The browser never calls football-data.org directly. The backend fetches the whole season in one request, saves it in PostgreSQL for 60 minutes and limits itself to the free plan's 10 requests per minute. If the API is unavailable, it serves the last saved data with a warning.

## Prediction Model

The forecast is a weighted statistical formula, not machine learning. Nothing is trained, and the weights were chosen by hand.

For each match, the model looks only at league games played before kickoff and compares the two teams on five factors:

| Factor | Weight |
| --- | --- |
| Recent form (points per game, last 5 matches) | 35% |
| Attack (goals scored per game) | 25% |
| Defence (goals conceded per game) | 20% |
| Home advantage | 10% |
| Head-to-head (last 10 meetings) | 10% |

The weighted factors give one team an edge, which decides how the expected goals are split between the teams. Each team's goals are then modelled with a Poisson distribution, and the probabilities of every scoreline from 0–0 to 10–10 are added up into win, draw and loss chances. If a factor has no data, its weight is shared among the others. The code is in `server/src/services/predictionEngine.js` and is covered by unit tests.

Accuracy: I tested the model on the 140 finished 2026/27 matches available on 10 December 2026, using season data only (without head-to-head). It picked the correct result for 63 of them (45%). Always picking the home team would have been right 42% of the time. The model never predicted a draw, even though 30% of those matches ended level, so its forecasts should be treated as rough estimates.

## Database and REST API

The PostgreSQL database has three tables:

- `users`: name, email and a bcrypt password hash
- `matches`: fixtures and results saved from football-data.org, which also act as a cache
- `predictions`: each user's predicted result and optional score, limited to one prediction per user per match

The schema is in `database/schema.sql`.

| Method | Endpoint | Description | Login required |
| --- | --- | --- | --- |
| GET | `/api/health` | API, database and data provider status | No |
| GET | `/api/provider` | Data provider and attribution text | No |
| POST | `/api/auth/register` | Create an account | No |
| POST | `/api/auth/login` | Log in and receive a token | No |
| POST | `/api/auth/logout` | Log out | Yes |
| GET | `/api/auth/me` | Current user | Yes |
| GET | `/api/matches` | Season fixtures (filter by status, team or round) | No |
| GET | `/api/matches/:id` | One fixture | No |
| GET | `/api/matches/:id/analysis` | Fixture with its statistical forecast | No |
| GET | `/api/predictions` | The user's predictions | Yes |
| POST | `/api/predictions` | Create a prediction | Yes |
| PUT | `/api/predictions/:id` | Update a prediction | Yes |
| DELETE | `/api/predictions/:id` | Delete a prediction | Yes |

Passwords are hashed with bcrypt, and logged-in requests send a JWT in the `Authorization` header. Users can only view, edit or delete their own predictions, and predictions cannot be created or changed after kickoff. All SQL queries are parameterized, and login attempts are rate-limited.

## Getting Started

Prerequisites: Node.js 26 (the version in `.nvmrc`; with nvm, run `nvm use`), PostgreSQL 14 or newer, and a free API token from <https://www.football-data.org/client/register>.

```bash
git clone https://github.com/sangyetenphel/against-the-odds.git
cd against-the-odds

# Install dependencies
cd server && npm install && cd ..
cd client && npm install && cd ..

# Copy the example environment files
cp server/.env.example server/.env
cp client/.env.example client/.env
```

In `server/.env`, set `DATABASE_URL`, `JWT_SECRET` and `FOOTBALL_DATA_ORG_TOKEN`. The default `client/.env` already points to `http://localhost:4000`.

Create the database and tables, then start the backend:

```bash
createdb against_the_odds
cd server
npm run db:init
npm run dev        # http://localhost:4000
```

In a second terminal, from the project folder, start the frontend:

```bash
cd client
npm run dev        # http://localhost:5173
```

Warning: the integration tests drop and recreate their tables. Before running them, set `TEST_DATABASE_URL` in `server/.env` to a separate test database. The tests refuse to run unless it points to a database on your own machine whose name ends in `_test` and which is not the `DATABASE_URL` database. Before changing any tables, each test file also takes the same PostgreSQL advisory lock as the Python database tests and holds it until the file finishes; if another test run holds it, the tests stop without touching the database.

To run the tests, lint checks and production build from the project folder:

```bash
cd server && npm test && npm run lint && cd ..
cd client && npm run lint && npm run build && cd ..
```

### Python backend (in development)

A FastAPI backend is being built in `backend/` alongside the Express backend in `server/`. It is not deployed, and the live app still uses Express. So far it has its HTTP foundation (`GET /`, `GET /api/health` and `GET /api/provider`), accounts (`POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout` and `GET /api/auth/me`), matches (`GET /api/matches` with its status, team and round filters, `GET /api/matches/:id` and `GET /api/matches/:id/analysis`), predictions (`GET`, `POST`, `PUT` and `DELETE` under `/api/predictions`), its database connection layer and repositories, the football data service, the safeguards for its database tests, and Python versions of the prediction engine, the football data request limiter and the fictional development fixtures. It serves every endpoint of the Express API, but it never calls the football data API: while Express is the live backend, only Express synchronises matches (`FOOTBALL_SYNC_ENABLED` is `false` by default).

The Python prediction engine (`backend/app/prediction/`) is a port of the same weighted statistical model with a Poisson goal model; it is not machine learning. It uses only Python's standard library and must give exactly the same results as the JavaScript engine. To check that, a Node.js script runs the unchanged JavaScript code on deterministic fictional and synthetic matches (including a complete fictional season) and saves the results in `backend/tests/golden/`; the Python tests compare their own results with these files. Integers, text and every rounded value must match exactly; only unrounded intermediate values may differ, by at most one part in 10¹³.

Prerequisites: [uv](https://docs.astral.sh/uv/) (for example `brew install uv`). uv installs and uses its own Python 3.14 and keeps the project's packages in `backend/.venv`.

```bash
uv python install 3.14
cd backend
uv sync --locked                                       # install the exact versions in uv.lock
cp .env.example .env && chmod 600 .env                 # then fill in the two database URLs
uv run uvicorn app.main:app --reload --port 8000 --no-server-header --no-proxy-headers --no-access-log
                                                       # http://localhost:8000/api/health
```

`backend/.env` needs `DATABASE_URL` and `TEST_DATABASE_URL`, the same URLs as in `server/.env`, and a `JWT_SECRET` of at least 32 bytes for signing login tokens: generate a separate one for local development rather than copying another environment's (see `backend/.env.example`; the file is ignored by Git). The application connects with SQLAlchemy Core (synchronous, no ORM) and psycopg 3. Its connection settings are deliberately strict, so that a missing or ambiguous value can never send it to another database:

- Every value must be in the URL: host `localhost`, `127.0.0.1` or `::1` over TCP, port `5433`, database `against_the_odds`, role `ato_dev` and its password. libpq never fills anything in from `PGHOST`, `PGPORT` or other `PG*` variables, and variables that could redirect the connection (`PGHOSTADDR`, `PGSERVICE`, `PGSERVICEFILE`, `PGSYSCONFDIR`, `PGOPTIONS`) or change how dates and text are formatted (`PGTZ`, `PGDATESTYLE`, `PGCLIENTENCODING`) are refused.
- Each new connection confirms its database, role, loopback address and port, and that the role is an ordinary one (no superuser or administrative privileges, no membership in another role).
- The engine is created when the application starts and disposed when it stops. It keeps up to 10 connections (5 plus 5 overflow), waits at most 10 seconds for a free one, and tests each connection before use. Reads roll back anything uncommitted; writes run in transactions that commit together or roll back together.
- Production connections are not enabled yet.

The repositories (`app/auth/repository.py`, `app/matches/repository.py`, `app/predictions/repository.py`, and the `SELECT 1` health query in `app/db/health.py`) are Python versions of the Express models. They run the same parameterised SQL through SQLAlchemy Core (no ORM) and return rows with the same camelCase field names. Every query that reads or changes a prediction filters by its owner in the SQL itself, the password hash is returned only by the login lookup, and a batch of matches is saved in one transaction (all or nothing). Database errors are not caught, so their PostgreSQL error codes (for example `23505` for a duplicate) stay available to the API layer.

The football data service (`app/football/`) is the Python version of the Express football service and its football-data.org provider, with the same behaviour:

- `football_data_org.py` requests the whole season in one call (and head-to-head history per pairing) and converts each match to the app's format: statuses, scores after extra time or a penalty shoot-out, team names without a trailing "FC", and matches whose teams are not decided yet are skipped. A response for another competition or season is refused. The token is sent only in the `X-Auth-Token` header and never appears in errors or logs. Requests are throttled to the plan's limit per minute, with two kept free for the season sync; the provider's own quota headers and HTTP 429 replies are respected.
- `http.py` holds the HTTP client (HTTPX2). One client is shared by all requests; it keeps no cookies, ignores proxy settings from the environment and does not follow redirects. Each phase of a request (connecting, sending, each wait for data) is limited to 10 seconds, and a response that is still arriving 10 seconds after the request started is abandoned. That deadline is checked only between network reads, so there is no guaranteed total time: a server that keeps sending a little data at a time can stretch one request far beyond 10 seconds. Express aborts the whole request at exactly 10 seconds. Callers waiting for another request's sync give up after 60 seconds.
- `service.py` keeps the season in PostgreSQL as its cache: the provider is called again only when the stored copy is more than 60 minutes old. If the provider fails, the last stored copy of the same provider, competition and season is served, marked stale with a warning; with nothing stored, the request fails (503, or 429 for a rate limit). After a failure the provider is not called again for 5 minutes, or for its retry time if that is shorter. Head-to-head history is cached in memory for 12 hours; if it cannot be fetched, the service uses an older cached copy, then the two teams' meetings earlier in the same season, and otherwise reports it as unavailable. Fictional data is never substituted for real data.
- Several requests at once (FastAPI runs synchronous code in a thread pool) share one provider call for the season and one per head-to-head pairing. Shared state is protected by a lock that is never held during network or database work, every waiting request gets the result or the failure, and a request never holds a database connection while it waits for the provider.
- With `FOOTBALL_SYNC_ENABLED=false` (the default), the service never calls a provider and never writes matches, including the fictional fixtures: a fresh cache is served normally, a stale one with a warning, an empty one is reported as unavailable, and head-to-head uses its fallbacks.

The HTTP layer (`app/api/`) keeps the Express API contract that the frontend relies on:

- `GET /` describes the API, `GET /api/health` reports the database (`ok`, or `unavailable` with HTTP 503) and the football provider's status, and `GET /api/provider` names the active provider and its attribution. None of them calls the football provider.
- Successful responses are `{ "data": ... }`, errors `{ "error": { "message": ... } }`, as compact UTF-8 JSON with the same field names, numbers and timestamps (UTC with milliseconds) as Express. Responses carry the same weak ETags, so a matching `If-None-Match` gets `304 Not Modified` for successful `GET` and `HEAD` requests only.
- Paths match without regard to letter case and with an optional trailing slash, `HEAD` is answered wherever `GET` is, and an unknown path or method gets `404` "Route not found" (without the query string). There are no redirects.
- JSON bodies are limited to 20 KB (20,480 bytes, also when no length is announced: `413`), must be UTF-8 and uncompressed (otherwise `415`), and malformed JSON is `400`, checked before routing as in Express.
- The same security headers as Express (Helmet) are sent on every response, CORS allows only the configured `CLIENT_ORIGIN` list, and unexpected errors return a generic `500` message. Logs name only the request method, path and error type or PostgreSQL error code: never request bodies, tokens, passwords or database error text.
- The application owns one database engine, one HTTP client and one football service, created when it starts and closed when it stops (also when startup fails part-way). Starting it opens no database connection and makes no provider request.

Interactive API documentation is available at <http://localhost:8000/docs> in development only (`APP_ENV=development`), with its own content security policy. To run the tests and checks from `backend/`:

```bash
uv run pytest
uv run ruff check
uv run ruff format --check
uv run mypy
```

The prediction, limiter and fixtures tests need neither PostgreSQL nor a network connection. After any change to the JavaScript engine, limiter or fixtures, regenerate the expected results with Node.js from the repository root, or check that they are current:

```bash
node backend/tests/golden/generate_golden.mjs           # rewrite backend/tests/golden/*.json
node backend/tests/golden/generate_golden.mjs --check   # fail if they are out of date
```

Unit tests need no database or network: a unit test that tries to open either fails. Tests that use PostgreSQL are marked `database` and are skipped unless `APP_ENV=test` is set. Because database tests drop and recreate the application tables (with the Alembic migrations, see below), they are stricter than the Express tests:

- `TEST_DATABASE_URL` is required (it never falls back to `DATABASE_URL`) and must be a single `postgresql://` URL that sets the host, port, database and user itself: host `localhost`, `127.0.0.1` or `::1` over TCP (no Unix sockets), port `5433`, database `against_the_odds_test`, role `ato_test`. Ambiguous URLs (a value set twice, several hosts, extra parameters such as `service` or `options`) are refused, as are the libpq variables `PGHOSTADDR`, `PGSERVICE`, `PGSERVICEFILE`, `PGSYSCONFDIR` and `PGOPTIONS`.
- All of this is checked before a connection is opened. After connecting, the tests confirm the database, role, loopback address and port, refuse superuser connections and roles with extra privileges, take a PostgreSQL advisory lock and refuse to continue while any other session is connected to the test database.
- The Express tests take the same advisory lock (key `0x41544F5F54455354`), so whichever suite starts second stops before changing anything. PostgreSQL releases the lock when its connection closes, so a crashed or interrupted run never leaves it held.
- The Python run holds the lock on a dedicated connection before it opens any other, and every further connection also takes its own shared hold on the same lock. So if one connection is lost, the database stays claimed for as long as any connection of the run is open: another run cannot start resetting tables underneath it. Losing the dedicated connection still stops the run: no further test, connection or reset is allowed. The lock is released only after every other connection has closed.
- Error messages never include the connection string, and `--showlocals` is refused when `APP_ENV=test`.

Even so, run the Express and Python test suites one after the other, not at the same time: the second one will refuse to start. To run every Python test, including the database tests:

```bash
APP_ENV=test uv run pytest      # TEST_DATABASE_URL from the environment or backend/.env
```

The repository tests write only synthetic records, and only to the test database. One of them also compares the Python repositories with the unchanged Express models: Node.js 26 (`nvm use` in the repository root) runs the steps in `backend/tests/repository_parity/scenario.json` through the Express models, then Python runs the same steps; each starts from freshly recreated tables and takes the shared lock, one after the other. Without Node.js 26 on the `PATH`, that test is skipped. The unit tests also check that each Python query is exactly the SQL of the Express model it replaces.

The repository and football comparisons also keep Express's results as committed recordings (`expected_express.json` in `backend/tests/repository_parity/` and `backend/tests/football_parity/`), so, like the API contract, they need no Node.js and keep working after Express is retired. While Express exists, a live test checks with Node.js 26 that each recording is current (`--check`).

The football tests never contact football-data.org: every reply comes from a mocked transport (HTTPX2's `MockTransport`) with fictional clubs, and a synthetic token. The unit tests cover conversion, HTTP errors, timeouts, rate limits, caching, cooldowns and head-to-head with an injected clock, and use real threads to check that simultaneous requests share one provider call, that failures reach every waiting request, and that the rate limit holds. The database tests enable synchronisation only for the services they create, and check the cache, all-or-nothing writes, that nothing is written while synchronisation is disabled, and that other providers' rows are left untouched. A further comparison runs the steps in `backend/tests/football_parity/scenario.json` through the unchanged Express football service (with a mocked `fetch`) and through the Python service, each on freshly recreated tables, and requires identical results.

The API tests send requests to the application in-process, with fake resources and synthetic secrets. The API contract tests compare it with the Express API: `backend/tests/api_contract/scenario.json` lists the requests, `expected_express.json` holds the responses recorded from the unchanged Express API, and `differences.json` lists the intentional differences with their reasons (for example the query string left out of the not-found message, and compressed bodies refused). Both backends start from freshly recreated test tables loaded with the same synthetic matches (`seed.sql`), and run with their clocks fixed at the same moment, so login tokens, rate limit counters and every match analysis can be compared exactly. The comparison itself needs only the test database, so it keeps working after Express is retired. While Express exists, a further test checks that the recording is current (with Node.js 26); to record it again after an approved change, run from the repository root (never while other database tests run):

```bash
node backend/tests/api_contract/record_express.mjs
```

Accounts work as in Express, so existing users can log in with either backend: passwords are hashed with bcrypt (cost 12, compatible with the bcryptjs hashes already stored) and login tokens are the same HS256 JWTs. Python is stricter about tokens: it accepts only HS256 and requires the subject, issue time and expiry. Registration and login share a limit of 20 attempts per 15 minutes per client address (IPv6 addresses grouped by /56). The address is the connection's own unless `TRUSTED_PROXY_HOPS` says how many proxies to trust, so a client cannot choose it with an `X-Forwarded-For` header. Responses with a token are sent with `Cache-Control: no-store`, and other signed-in responses with `private, no-cache`. To check compatibility without Express, `backend/tests/auth_compat/vectors.json` holds password hashes and tokens made by bcryptjs, jsonwebtoken and `ms`. While Express exists, `node backend/tests/auth_compat/generate_vectors.mjs --check` confirms they are current. bcrypt uses only the first 72 bytes of a password (as bcryptjs does), so characters after that do not count. This is kept for compatibility with existing accounts, and changing it is listed as future hardening.

To use the frontend with the Python backend, set `VITE_API_URL=http://localhost:8000` in `client/.env` and start both servers. To try sign-up and predictions without writing to the development database, serve the API from the protected test database instead: from `backend/`, `APP_ENV=test PYTHONPATH=. uv run --locked python tests/serve_test_api.py` recreates the test tables, serves fictional fixtures and synthetic settings on port 8000, holds the shared test-database lock while it runs (so never run it during database tests), and releases it when stopped with Ctrl+C.

The Python backend manages the schema with Alembic migrations, written by hand and reviewed (`backend/migrations/`, with a guide in `backend/migrations/README.md`). The first revision is an immutable baseline: exactly the schema that `database/schema.sql` creates, which a test checks. A database created by `schema.sql`, as every V1 database is, can be adopted: its catalog (tables, columns, constraints, indexes, sequences) must be identical to the baseline, and then only Alembic's version row is added, with no table or row touched. Anything else (a missing or extra column, a changed constraint, an unknown revision) is refused, with every difference listed and nothing changed. Upgrades run in one transaction under an advisory lock, so a failure leaves the database as it was and two upgrades never overlap. The Alembic command line cannot reach a database: migrations run only through `app.db.migrations`, and for now only on the protected test database. Production keeps using `schema.sql` until a future release adopts it.

Predictions work as in Express: every request under `/api/predictions` needs a valid token before anything else is checked (also an unknown path or method there, which then gives 404), users see and change only their own predictions (403 for someone else's, enforced again in every SQL query), one prediction per match (409), and predictions lock at kick-off or once a match is no longer scheduled (`LOCK_STARTED_MATCHES`, on by default). One stricter check: a `matchId` beyond PostgreSQL's integer range in `GET /api/predictions?matchId=` is refused with 400 instead of failing with 500. `backend/tests/predictions_compat/vectors.json` records what Express's own validators make of a range of request bodies (numbers as text, arrays, booleans, empty scores), and the Python validators must give the same results; while Express exists, `node backend/tests/predictions_compat/generate_vectors.mjs --check` confirms the file is current.

## Deployment and Testing

- Vercel hosts the React frontend (root directory `client`).
- Render hosts the Express backend, configured by `render.yaml`. Its build step also creates the database tables.
- Neon hosts the PostgreSQL database.

Development uses Node.js 26. The deployed backend on Render still runs Node.js 22, set by `NODE_VERSION` in `render.yaml`, and will be moved to Node.js 26 with the next production release.

The backend runs on Render's free plan, which sleeps after about 15 minutes without traffic, so the first request after that can take around 50 seconds.

All 97 automated tests pass, both lint checks are clean and the production build succeeds. The tests cover the prediction model, authentication, prediction CRUD and ownership checks, the kickoff lock, the football data caching and error handling, and the test database safeguards. I also tested the deployed app by hand: registering, logging in, browsing matches, viewing an analysis, creating, editing and deleting a prediction, refreshing to check that data persists, logging out, and using the app on mobile.

## Project Reflection

### Motivation

I chose this project because I enjoy football and have always been interested in how statistics can be used to predict match outcomes. I wanted to combine my interest in football with software development and build something that I would personally enjoy using.

### Design Choices

I already had experience with React and PostgreSQL, but I had always wanted to explore Node.js and Express for backend development. This project gave me an opportunity to build on my existing knowledge while learning a new backend technology.

For the frontend, I chose a minimalist design because I wanted the application to be simple, easy to navigate and focused on football data rather than unnecessary visual elements.

### Challenges

One of the biggest challenges was finding a free football API that provided current-season fixtures, results and historical data. The original API had limitations on its free plan, so I switched to football-data.org and used caching to reduce unnecessary API requests.

Another challenge was developing the prediction model and deciding how different factors, such as recent form, attacking performance, defensive performance and home advantage, should influence the predicted outcome.

### What I Learned

Through this project, I gained a better understanding of Node.js, Express and REST API development. I also learned more about integrating external APIs, managing API rate limits, caching data, implementing authentication and connecting a frontend to a backend and database.

Deploying the application using Vercel, Render and Neon also helped me understand how different parts of a full-stack application work together in a production environment.

### Future Improvements

The part I am most proud of is the prediction model and its integration with real football data. Although the model has its limitations, it provides understandable predictions based on actual team performance.

If I had more time, I would focus on improving prediction accuracy by testing the model against more historical data and refining its statistical approach. I would also expand the application to support Europe's top five football leagues and the UEFA Champions League.

## Data Attribution

- Football data provided by the [Football-Data.org](https://www.football-data.org/) API.
- Club names, crests and logos belong to their respective owners.
- Forecasts are statistical estimates, not betting advice.
