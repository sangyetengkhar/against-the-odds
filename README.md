# Against the Odds

**Predict the unpredictable.**

Against the Odds is a full-stack football analytics app. It shows Premier League fixtures from a real football API and gives each match a transparent statistical forecast. Users can also create, edit and delete their own match predictions.

> Built for the CSC372 final term project. This is an analytics app, **not** a gambling or betting service.

**Live app:** _add your Vercel URL here after deploying_
**API:** _add your Render URL here_ (health check: `/api/health`)

---

## Contents

1. [Features](#features)
2. [Tech stack](#tech-stack)
3. [Architecture](#architecture)
4. [Prediction engine](#prediction-engine)
5. [Database schema](#database-schema)
6. [REST API](#rest-api)
7. [Local setup](#local-setup)
8. [Environment variables](#environment-variables)
9. [Deployment (Neon + Render + Vercel)](#deployment)
10. [Football data providers and limits](#football-data-providers-and-limits)
11. [Testing](#testing)
12. [Design choices](#design-choices)
13. [Challenges and solutions](#challenges-and-solutions)
14. [Learning outcomes](#learning-outcomes)
15. [Future improvements](#future-improvements)

---

## Features

| Area | What it does |
| --- | --- |
| **Landing page** | A hero section with a live preview of the next fixture's forecast, a feature overview, an explanation of the model and calls to action. |
| **Match Centre** (`/dashboard`) | Upcoming, live and finished fixtures with crests, competition, matchday, kickoff time and status. You can filter by status and matchday and search by team. The next three fixtures are featured at the top. |
| **Match analysis** (`/matches/:id`) | Scoreboard, win/draw/loss probabilities, predicted score, expected goals and data confidence. Also factor contribution bars, a team comparison with paired bars, form guides, recent results, head-to-head and a collapsible explanation of the method. Finished matches show whether the model called the result. |
| **Your predictions** | Logged-in users pick home, draw or away and can add an exact score. Picks can be edited until kickoff and deleted at any time. One prediction per user per match. |
| **My Predictions** (`/predictions`) | Every saved pick with match info, status, actual result, a Correct / Missed / Exact score label, accuracy stats, filters, inline editing and a delete confirmation. |
| **Authentication** | Register, log in and log out. Passwords are hashed with bcrypt and sessions use JWTs. Pages and API routes are protected, and the session survives a page refresh. |
| **Data transparency** | Every page says whether the football data is *live*, *cached* or *development sample data*. Stale data shows a warning. |

## Tech stack

- **Frontend:** React 19, Vite, Tailwind CSS v4, React Router, Lucide icons (JavaScript, client-side rendering)
- **Backend:** Node.js, Express 5, `pg` (plain parameterized SQL, no ORM), `jsonwebtoken`, `bcryptjs`, `helmet`, `cors`, `express-rate-limit`, `dotenv`
- **Database:** PostgreSQL (Neon in production)
- **External API:** [football-data.org](https://www.football-data.org/) API v4 (default, free plan). [API-Football](https://www.api-football.com/) v3 is supported as an optional alternative.
- **Hosting:** Vercel (client), Render (API), Neon (database)
- **Testing:** Node's built-in test runner (`node:test`), plus ESLint for both apps

## Architecture

```
against-the-odds/
├── client/                 React app (Vite)
│   └── src/
│       ├── components/     MatchCard, ProbabilityBar, PredictionForm, ConfirmDialog, States…
│       ├── context/        AuthContext (session state)
│       ├── hooks/          useApi (loading / error / data for any request)
│       ├── layouts/        AppLayout (skip link, navbar, footer)
│       ├── pages/          Landing, Dashboard, MatchDetails, Predictions, Auth, NotFound
│       ├── services/       api.js (fetch wrapper; the only place that knows the API URL)
│       └── utils/          format.js (dates, statuses, outcomes)
├── server/                 Express API
│   ├── src/
│   │   ├── config/         env.js (validated config), db.js (pg pool)
│   │   ├── routes/         URL → middleware → controller
│   │   ├── controllers/    HTTP in / JSON out
│   │   ├── models/         SQL queries only
│   │   ├── services/       footballService (caching), predictionEngine, devFixtures
│   │   │   └── providers/  footballDataOrg, apiFootball, rateLimiter (one adapter per data source)
│   │   ├── middleware/     auth (JWT), validate, errorHandler
│   │   └── utils/          AppError
│   ├── scripts/            initDb.js, checkFootballApi.js
│   └── tests/              engine unit tests, API integration tests, football service tests
├── database/schema.sql     Tables, constraints, indexes
├── render.yaml             Render blueprint for the API
└── client/vercel.json      SPA routing for Vercel
```

**Request flow:** `route → validation middleware → (auth middleware) → controller → model / service → PostgreSQL or the football data provider`. Every error goes to one error handler, which returns `{ "error": { "message", "details?" } }` with the correct status code. Successful responses use `{ "data", "meta?" }`.

**Football data flow:** the browser never calls a football API, and the provider token never leaves the server. The provider is chosen with `FOOTBALL_PROVIDER`:

| `FOOTBALL_PROVIDER` | Source | Notes |
| --- | --- | --- |
| `football-data` (default) | football-data.org v4 | Free plan covers the current Premier League season (2026/27) |
| `api-football` | API-Football v3 | Optional alternative. Its free plan only covers past seasons |
| `fixtures` | `devFixtures.js` | Fictional development data. Only used when chosen explicitly |

Each provider has an adapter in `server/src/services/providers/` that converts its responses into the same internal match format. The controllers, the prediction engine and the frontend never need to know which provider is active. Here is what the Express server does:

1. One request (`GET /v4/competitions/PL/matches?season=2026` for football-data.org) fetches **the whole season**, including results.
2. The server upserts those matches into the `matches` table, which works as a persistent cache. Each row records its `provider`, so data from different providers (and the fictional league) can never mix.
3. Until the copy is older than `FOOTBALL_CACHE_TTL_MINUTES` (default 60), every request is served from PostgreSQL. That is at most about 24 season requests a day.
4. Head-to-head history (`GET /v4/matches/{id}/head2head`) is fetched for each pairing when needed and cached in memory for 12 hours. Meetings are counted from the individual match records; the response's `aggregates` totals are ignored because they were found to be wrong.
5. Requests are throttled on the server to the free plan's **10 per minute**. Head-to-head lookups always leave 2 requests a minute free for the season sync. Concurrent requests for the same data share one provider call.
6. If the provider fails (HTTP 403 or 429, network error, invalid response), the API serves the last saved data **from the same provider, competition and season** and marks it `stale` with a warning that the UI shows. After a failure it waits up to 5 minutes before trying again. With no saved data it returns `429` or `503` with a clear message. It never switches to another provider, another season or the fictional data, and match data is never invented.

The fictional "Development League" in `devFixtures.js` (made-up clubs, fixed random seed) is only used when `FOOTBALL_PROVIDER=fixtures`. The UI shows a yellow "Development sample data" badge whenever it is in use. If the selected real provider's token is missing, the API reports that clearly instead of falling back to fictional data.

## Prediction engine

File: [`server/src/services/predictionEngine.js`](server/src/services/predictionEngine.js). It uses no machine learning. The same inputs always give the same output, and it is unit-tested.

1. **Team profiles.** Only finished matches that kicked off *before* the fixture are used, so there's no peeking at the future. For each team the engine measures:
   - recent form: points per game over the last 5 matches
   - goals scored per game
   - goals conceded per game

   Small samples are pulled toward the league average, with a prior worth 3 matches. So a team with no matches yet gets league-average numbers, not a division by zero.
2. **Factor scores.** Each factor becomes a number from −1 (favours the away side) to +1 (favours the home side):

   | Factor | Weight | Formula |
   | --- | --- | --- |
   | Recent form | 35% | `(ppgHome − ppgAway) / 3` |
   | Attack | 25% | `(gfHome − gfAway) / (gfHome + gfAway)` |
   | Defence | 20% | `(gaAway − gaHome) / (gaHome + gaAway)` |
   | Home advantage | 10% | always `+1` for the home team |
   | Head-to-head | 10% | `(homeWins − awayWins) / meetings` (last 10) |

   The weighted sum is the **edge**. If a factor has no data (usually head-to-head), its weight is shared among the others in proportion, so the weights that are used still add up to 100%. The proposed weights were kept as they were; redistribution is the only change.
3. **Expected goals.** The expected total goals is `(homeAttack + awayDefence)/2 + (awayAttack + homeDefence)/2`, clamped between 1.2 and 4.8. The edge decides how that total is split: `homeShare = 0.5 + 0.3 × edge`.
4. **Probabilities.** Goals for each side are modelled as independent Poisson variables. All 121 scorelines from 0–0 to 10–10 are summed into home/draw/away, then normalised. They are rounded with the largest-remainder method, so they **always add up to exactly 100%**. The predicted score is the most likely scoreline within the most likely outcome, so the score and the pick always agree.
5. **Explanation.** Each factor gets a plain-English sentence. The engine also returns a summary naming the biggest factor, a data-confidence level and a disclaimer.

## Database schema

Defined in [`database/schema.sql`](database/schema.sql) and safe to run more than once.

```
users (id PK, name, email, password_hash, created_at)
  └─ unique index on LOWER(email)

matches (id PK, provider, external_match_id, league_id, season, competition, competition_logo, round, venue,
         home_team_id, home_team, home_team_logo, away_team_id, away_team, away_team_logo,
         kickoff_at, status, home_score, away_score, updated_at)
  ├─ UNIQUE (provider, external_match_id)  ids are only unique within one provider
  ├─ CHECK provider IN ('football-data', 'api-football', 'fixtures')
  └─ CHECK scores ≥ 0, CHECK home_team_id <> away_team_id, index (provider, league_id, season, kickoff_at)

predictions (id PK, user_id FK→users ON DELETE CASCADE, match_id FK→matches ON DELETE CASCADE,
             predicted_outcome CHECK IN ('HOME','DRAW','AWAY'), predicted_home_score, predicted_away_score,
             created_at, updated_at)
  ├─ UNIQUE (user_id, match_id)            one prediction per user per match
  ├─ CHECK both scores given or neither
  └─ CHECK score agrees with outcome       e.g. HOME requires home > away
```

**Upgrading an existing database:** running `npm run db:init` again adds the `provider` column, labels existing rows (`fixtures` for league 9999, `api-football` for everything else, since those were the only two sources before), and swaps the old single-provider unique key for the per-provider one. Match ids are kept, so existing predictions stay linked, and no rows are deleted.

**Changes from the original proposal:** `matches` gained `provider`, `league_id`, `season`, `round`, `venue`, `competition_logo`, `home_team_id` and `away_team_id`. The team ids are needed to compute team statistics. Names alone aren't reliable keys. `provider` keeps each data source's ids separate: football-data.org and API-Football number matches and teams differently, so the same number can mean different matches. Season queries always filter by provider, league and season. The other columns are used for filtering and display. Every query uses `$1, $2…` placeholders, so none is open to SQL injection.

## REST API

Base URL: `http://localhost:4000/api` (local) or `https://<render-service>.onrender.com/api`.
🔒 = requires `Authorization: Bearer <token>`.

| Method | Endpoint | Description | Success | Errors |
| --- | --- | --- | --- | --- |
| GET | `/health` | API, database and football-provider status (provider, season, request budget, last error) | 200 | 503 |
| GET | `/provider` | Active data provider and its attribution text (used by the footer) | 200 | — |
| POST | `/auth/register` | `{ name, email, password }` → `{ user, token }` | 201 | 400, 409, 429 |
| POST | `/auth/login` | `{ email, password }` → `{ user, token }` | 200 | 400, 401, 429 |
| POST | `/auth/logout` 🔒 | Ends the session (client discards the token) | 204 | 401 |
| GET | `/auth/me` 🔒 | Current user | 200 | 401, 404 |
| GET | `/matches` | Fixtures. Query: `status=upcoming\|live\|finished\|all`, `team`, `round` | 200 | 429, 503 |
| GET | `/matches/:id` | One fixture | 200 | 400, 404 |
| GET | `/matches/:id/analysis` | Fixture + statistical forecast | 200 | 400, 404 |
| GET | `/predictions` 🔒 | My predictions (optional `?matchId=`) | 200 | 400, 401 |
| POST | `/predictions` 🔒 | `{ matchId, predictedOutcome, predictedHomeScore?, predictedAwayScore? }` | 201 | 400, 401, 404, 409 |
| PUT | `/predictions/:id` 🔒 | `{ predictedOutcome, predictedHomeScore?, predictedAwayScore? }` | 200 | 400, 401, 403, 404, 409 |
| DELETE | `/predictions/:id` 🔒 | Delete my prediction | 204 | 401, 403, 404 |

- `409` on predictions means one of two things: you already have a prediction for that match, or the match has kicked off (predictions lock at kickoff).
- `403` means the prediction belongs to another user.
- Validation errors (`400`) include per-field messages in `error.details`.

Example:

```bash
curl -X POST http://localhost:4000/api/predictions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"matchId": 171, "predictedOutcome": "HOME", "predictedHomeScore": 2, "predictedAwayScore": 1}'
```

## Local setup

Requirements: Node.js 20+ and PostgreSQL 14+.

```bash
# 1. Install
cd server && npm install
cd ../client && npm install

# 2. Create a database
createdb against_the_odds

# 3. Configure
cp server/.env.example server/.env    # then edit DATABASE_URL, JWT_SECRET, FOOTBALL_DATA_ORG_TOKEN
cp client/.env.example client/.env

# 4. Create tables
cd server && npm run db:init

# 5. (Optional) check your token, season coverage and the endpoints the app uses
npm run check:api

# 6. Run (two terminals)
cd server && npm run dev        # http://localhost:4000
cd client && npm run dev        # http://localhost:5173
```

Get a free football-data.org token at <https://www.football-data.org/client/register>. To work without any token, set `FOOTBALL_PROVIDER=fixtures` to use the clearly labelled fictional league.

## Environment variables

**server/.env**

| Variable | Required | Description |
| --- | --- | --- |
| `DATABASE_URL` | ✅ | PostgreSQL connection string. For Neon, include `?sslmode=require`. |
| `JWT_SECRET` | ✅ | Long random string for signing tokens: `node -e "console.log(require('crypto').randomBytes(48).toString('hex'))"` |
| `JWT_EXPIRES_IN` | | Token lifetime (default `7d`) |
| `CLIENT_ORIGIN` | ✅ in prod | Allowed frontend origin(s), comma-separated (CORS) |
| `FOOTBALL_PROVIDER` | | `football-data` (default), `api-football`, or `fixtures` (fictional development data) |
| `FOOTBALL_DATA_ORG_TOKEN` | ✅ in prod | football-data.org API token (free plan is enough) |
| `FOOTBALL_COMPETITION` | | football-data.org competition code, default `PL` (Premier League) |
| `FOOTBALL_COMPETITION_ID` | | Numeric competition id; only needed for codes other than `PL` (PL = `2021`) |
| `FOOTBALL_SEASON` | | Starting year of the season, default `2026` (= 2026/27) |
| `FOOTBALL_CACHE_TTL_MINUTES` | | How long synced fixtures stay fresh (default `60`) |
| `FOOTBALL_DATA_ORG_REQUESTS_PER_MINUTE` | | Server-side throttle, default `10` (the free plan limit) |
| `FOOTBALL_API_KEY` | only for `api-football` | API-Football key from dashboard.api-football.com |
| `FOOTBALL_LEAGUE_ID` | | API-Football league id, default `39` (Premier League) |
| `LOCK_STARTED_MATCHES` | | `true` (default) blocks creating or editing predictions after kickoff |
| `TEST_DATABASE_URL` | | Separate database for `npm test`. **The tests drop and recreate its tables.** |
| `PORT` | | Default `4000` (Render sets this automatically) |

**client/.env**

| Variable | Description |
| --- | --- |
| `VITE_API_URL` | API base URL without `/api`, e.g. `https://against-the-odds-api.onrender.com` |

`.env` files are git-ignored. Only the `.env.example` files with placeholders are committed.

## Deployment

### 1. Database — Neon
1. Create a project at [neon.tech](https://neon.tech) and copy the **connection string** (it ends with `?sslmode=require`).
2. The tables are created automatically: Render's build command runs `npm run db:init`, which applies `database/schema.sql`. The script only uses `IF NOT EXISTS`, so it is safe to run on every deploy. To create them by hand instead, run `psql "<connection string>" -f database/schema.sql`.

### 2. API — Render
1. Push the repository to GitHub.
2. In Render, go to **New → Blueprint** and select the repository. It reads [`render.yaml`](render.yaml), which sets the root directory to `server`, the build command to `npm ci && npm run db:init` (installs dependencies and creates the tables), the start command to `npm start` and the health check to `/api/health`.
3. Enter the prompted values:
   - `DATABASE_URL`: the Neon string
   - `FOOTBALL_DATA_ORG_TOKEN`: your football-data.org token
   - `FOOTBALL_API_KEY`: optional, only if you ever switch `FOOTBALL_PROVIDER` to `api-football` (you can leave it empty)
   - `CLIENT_ORIGIN`: put a placeholder for now and update it after step 3

   `JWT_SECRET` is generated automatically.
4. After it deploys, open `https://<service>.onrender.com/api/health` and check that it reports `"database": "ok"`, `"id": "football-data"`, `"season": 2026` and `"configured": true`.
   *The free Render plan sleeps when idle, so the first request after a while can take about 50 seconds. Open the health URL a minute before your demo.*

### 3. Frontend — Vercel
1. Import the GitHub repository in Vercel and set **Root Directory** to `client`. Vite is detected automatically, with build command `npm run build` and output `dist`.
2. Add the environment variable `VITE_API_URL=https://<service>.onrender.com`.
3. Deploy. [`client/vercel.json`](client/vercel.json) rewrites all paths to `index.html`, so routes like `/matches/123` work on refresh.
4. Copy the Vercel URL into Render's `CLIENT_ORIGIN` (no trailing slash). Render redeploys automatically.

### 4. Production smoke test
Register → browse fixtures → open a match → save a prediction → edit it → delete it → refresh (still logged in, data persists) → log out → `/predictions` redirects to `/login`.

## Football data providers and limits

### football-data.org (default)
Checked with a free token on 10 December 2026:
- `GET /v4/competitions/PL/matches?season=2026` returned all 380 matches of the **2026/27** Premier League: 140 finished and 240 upcoming, with match and team ids, team names, crest URLs, UTC kickoff times, statuses, matchdays and full-time scores.
- `GET /v4/matches/{id}/head2head` works on the free plan, but only returned **Premier League meetings since 2020**. Its `aggregates` totals were wrong (for example "0 wins, 15 draws" for both teams), so the app counts meetings from the match list instead.
- Past seasons (2025/26, 2023/24) were also available.
- **Limits:** 10 requests per minute; no daily cap was stated for registered users. The free plan's scores are described as "delayed", but the length of the delay is not published. Venues are not included, so the match page hides the venue line.
- **Terms:** football-data.org's terms (on <https://www.football-data.org/about>, dated 1 June 2018) ask apps to show "Football data provided by the Football-Data.org API". The footer shows this, linked to football-data.org. The same terms say club crests and logos are copyrighted by their owners, and that a token covers one application and must not be stored in open-source code repositories. Tokens here live only in server environment variables.

Run `npm run check:api` (2 requests) to check the token, season coverage, finished/upcoming counts and the head-to-head endpoint.

### API-Football (optional)
Set `FOOTBALL_PROVIDER=api-football` and `FOOTBALL_API_KEY`. When checked on 10 December 2026, the free plan returned "Free plans do not have access to this season, try from 2022 to 2024", so it cannot serve 2026/27 without a paid plan. The adapter is kept, tested and ready if that changes. Switching providers needs no code change, and each provider's cached matches stay separate.

## Testing

```bash
cd server && npm test     # 75 tests: engine unit tests, API integration tests (real Postgres), mocked provider tests, rate limiter
cd server && npm run lint
cd client && npm run lint && npm run build
```

What the automated tests cover:
- probabilities sum to 100
- determinism
- missing-data handling with no NaN
- head-to-head perspective
- no future data used
- register, login and logout with validation, duplicate email (409) and wrong password (401)
- protected routes (401)
- full prediction CRUD
- ownership enforcement (403)
- predictions locked at kickoff (409)
- 404s and malformed JSON (400)
- football-data.org normalisation, every status mapping, shoot-out scores, missing scores, undecided teams
- provider isolation: the same external id from two providers, provider/league/season-scoped queries, fixtures never mixed with real data
- caching (60-minute TTL), concurrent request de-duplication, the 10-per-minute throttle and head-to-head reserve
- HTTP 403, 429, network errors and unreadable responses, with stale fallback or 429/503 when nothing is cached
- head-to-head counted from match records (wrong aggregates ignored), fallback to same-season meetings
- the schema upgrade from the single-provider version (ids and predictions kept, safe to re-run)
- the API-Football adapter (normalisation, quota tracking, errors inside HTTP 200 bodies)

Manual browser checks were first done on the development data, then repeated on real 2026/27 football-data.org data: landing page with a real upcoming fixture, match centre opening on Upcoming, crests, the provider badge and footer attribution, match analysis with real head-to-head, register → create → edit → delete a prediction, persistence after reload, logout and login, the protected-route redirect, the kickoff lock (finished match shows "Predictions close at kickoff" and the API returns 409), and the mobile layout at 375px with no horizontal scrolling.

The prediction engine was also run over all 380 real 2026/27 fixtures: every output was valid (probabilities summing to 100, no NaN, predicted score agreeing with the favoured outcome), and no prediction changed when later matches were removed, confirming no future results are used.

## Design choices

- **Visual identity.** A minimalist, near-neutral dark green palette (`#0e1211` / `#151a18`). Lime (`#C7FA54`) is used sparingly for the home side and key actions, and sky blue for the away side, so comparisons read the same everywhere. Inter is used for the interface; Barlow Condensed only for the wordmark, scores and a few headline figures. Headings are sentence case. There are no decorative patterns, entrance animations, gradients or frosted glass.
- **Lightweight comparison bars instead of a chart library.** Factor contributions and team statistics are drawn with plain CSS bars, and every value is also shown as text. This keeps the match page small and accessible.
- **The analysis page is the centrepiece.** It goes from the headline numbers (probabilities, predicted score) to *why* (factor bars plus sentences) to the evidence (team stats, recent results, head-to-head).
- **Accessibility:**
  - semantic landmarks and a skip link
  - visible focus rings
  - the native `<dialog>` for confirmations
  - radio inputs for picking an outcome
  - `aria-live` regions for loading and errors
  - text alternatives for the comparison bars (every bar's value is also shown as text)
  - support for `prefers-reduced-motion`
- **JWT in an `Authorization` header (not cookies).** The client (Vercel) and API (Render) run on different domains. Cross-site cookies need `SameSite=None` and are blocked by some browsers. Bearer tokens work reliably across domains. The trade-off: the token lives in `localStorage`, so the app avoids rendering untrusted HTML, and React escapes output by default.
- **PostgreSQL as the API cache.** It survives Render restarts and keeps API usage predictable. It also gives predictions a real foreign key to a match.
- **No ORM, TypeScript or extra state library.** This keeps the code small and easy to explain, as the brief asked.

## Challenges and solutions

These are technical problems that came up while the code was being built. Add your own experiences here as well.

| Challenge | Solution |
| --- | --- |
| Free API quotas (10 requests/minute), while every page needs football data | One season-wide request, stored in PostgreSQL with a TTL, all statistics computed locally, and a 5-minute back-off after failures |
| API-Football's free plan blocked the current season | Moved to football-data.org behind a provider adapter, kept API-Football as an option, and added a `provider` column so the two sources' ids can never collide |
| Building and testing before an API key was available | A seeded, clearly labelled fictional league (`devFixtures.js`), plus mocked-`fetch` tests for each real provider's code path |
| A forecast could disagree with its own predicted score (for example 0–0 shown while a home win was favoured) | The predicted score is the most likely scoreline *within the most likely outcome* |
| Rounded probabilities summing to 99 or 101 | Largest-remainder rounding, covered by unit tests |
| Tailwind v4 refuses to `@apply` a custom class (`btn`) | Defined it with `@utility btn { … }` |
| A blank page caused by `useEffect(() => window.scrollTo(0, 0))`: newer Chromium returns a Promise from `scrollTo`, and React treated it as a cleanup function | Used a block body so the effect returns nothing |

## Learning outcomes

_To be written by the project author. Describe what you learned in your own words. Some prompts:_
- _What did designing a layered Express API (routes, controllers, models, services) teach you?_
- _What did you learn about authentication, JWTs and protecting user-owned data?_
- _What was it like turning raw football statistics into probabilities?_
- _What did deploying across three platforms (Neon, Render, Vercel) involve?_

## Future improvements

- More competitions (La Liga, Champions League) with a competition switcher
- Shorter cache TTL during live matches so live scores update more often
- A leaderboard comparing users' accuracy, and a points system for exact scores
- Back-testing the model against past seasons and tuning the weights with real accuracy data
- httpOnly-cookie sessions behind a same-domain proxy, and refresh tokens
- End-to-end browser tests (for example Playwright)

## Screenshots

_Add screenshots of the landing page, match centre, match analysis and My Predictions here after deployment._
