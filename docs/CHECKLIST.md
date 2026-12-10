# Project checklist

Live app: <https://againsttheodds.vercel.app> · API: <https://against-the-odds-api.onrender.com/api/health>

## MVP acceptance criteria

| # | Criterion | Status |
|---|---|---|
| 1 | Open the deployed application | Done (Vercel + Render + Neon) |
| 2 | Register an account | Done |
| 3 | Log in | Done |
| 4 | Browse real football fixtures | Done (2026/27 Premier League from football-data.org) |
| 5 | Open a match details page | Done |
| 6 | View statistical match analysis | Done |
| 7 | Create a personal prediction | Done |
| 8 | View saved predictions | Done |
| 9 | Update a prediction | Done |
| 10 | Delete a prediction | Done (with confirmation dialog) |
| 11 | Refresh and verify persistence | Done |
| 12 | Log out | Done |
| 13 | Desktop and mobile layouts | Done (checked at desktop width and 375px) |
| — | Predictions locked after kickoff | Done (message in the UI, API returns 409) |

## Rubric evidence

| Area | Evidence |
|---|---|
| Frontend (15) | React + React Router (client-side rendering), responsive Tailwind layouts, skip link and focus states, loading, empty, error and success states |
| Backend (15) | Express routes → controllers → models/services, GET/POST/PUT/DELETE, validation middleware, consistent status codes (200, 201, 204, 400, 401, 403, 404, 409, 429, 503), central error handler |
| Database (10) | `database/schema.sql`: primary and foreign keys with cascade, UNIQUE, NOT NULL and CHECK constraints, indexes; full CRUD on `predictions` |
| External API (10) | football-data.org adapter in `services/providers/`, season cached in PostgreSQL for 60 minutes, 10-per-minute throttle, stale-data fallback, token only on the server, attribution in the footer |
| Authentication (10) | bcrypt (12 rounds), JWT, register/login/logout/me, protected API routes and pages, ownership checks (403), rate-limited login |
| Deployment (10) | Live on Vercel (frontend), Render (API, `render.yaml`) and Neon (database); `/api/health` reports database and provider status |
| Presentation (20) | `docs/DEMO_SCRIPT.md` |
| Reflection (10) | Done: "Project Reflection" section in the README (motivation, design choices, challenges, what I learned, future improvements) |

## Final verification (10 December 2026)

- Server tests: 75 passing. Server and client lint: clean. Production build: succeeds.
- Production `/api/health`: status ok, database ok, provider football-data.org, season 2026, token configured.
- Production `/api/matches`: 380 matches (140 finished, 240 scheduled).
- CORS: the Vercel origin is allowed; other origins are not.
- Frontend: loads live data from the Render API, deep links work after a refresh, `/predictions` redirects to login when logged out.

## Remaining before submission

1. Open `/api/health` about a minute before the demo so the free Render instance is awake.
