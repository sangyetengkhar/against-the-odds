# Implementation & grading checklist

Status key: ✅ done and verified locally · 🟡 needs your account/credentials · ⬜ not started

## MVP acceptance criteria
| # | Criterion | Status |
|---|---|---|
| 1 | Open the deployed application | 🟡 deploy to Vercel/Render/Neon |
| 2 | Register an account | ✅ |
| 3 | Log in | ✅ |
| 4 | Browse real football fixtures | ✅ locally with real 2026/27 Premier League data from football-data.org (🟡 set `FOOTBALL_DATA_ORG_TOKEN` on Render) |
| 5 | Open a match details page | ✅ |
| 6 | View statistical match analysis | ✅ |
| 7 | Create a personal prediction | ✅ |
| 8 | View saved predictions | ✅ |
| 9 | Update a prediction | ✅ |
| 10 | Delete a prediction | ✅ |
| 11 | Refresh and verify persistence | ✅ |
| 12 | Log out | ✅ |
| 13 | Desktop and mobile | ✅ (checked at desktop width and 375px, on real data) |
| — | Predictions locked after kickoff | ✅ (UI message + API 409 on a finished real match) |

## Rubric
| Area | Evidence |
|---|---|
| Frontend (15) | React + Router CSR, responsive Tailwind layouts, semantic landmarks/skip link/focus states, loading/empty/error/success states on every page |
| Backend (15) | Express routes/controllers/models/services, GET/POST/PUT/DELETE, validation middleware, status codes 200/201/204/400/401/403/404/409/429/500/503, central error handler |
| Database (10) | `database/schema.sql` — PKs, FKs (cascade), UNIQUE, NOT NULL, CHECK constraints, indexes; full CRUD on `predictions` |
| External API (10) | football-data.org (default) and API-Football adapters in `services/providers/`, DB-backed cache scoped by provider, 10/min throttle, request de-duplication, 403/429/network handling with stale fallback, token only on server, attribution in the footer |
| Authentication (10) | bcrypt (12 rounds), JWT, register/login/logout/me, `requireAuth`, `ProtectedRoute`, ownership checks (403) |
| Deployment (10) | `render.yaml`, `client/vercel.json`, Neon instructions in README — 🟡 needs your accounts |
| Presentation (20) | `docs/DEMO_SCRIPT.md` |
| Reflection (10) | README sections; **Learning outcomes must be written by you** |

## Remaining steps for you
1. ✅ football-data.org token in `server/.env`, `npm run check:api` passes. Add the same token to Render as `FOOTBALL_DATA_ORG_TOKEN`.
2. Push to GitHub, then follow README → Deployment (Neon → Render → Vercel).
3. Paste the live URLs into the README, add screenshots, write Learning outcomes.
