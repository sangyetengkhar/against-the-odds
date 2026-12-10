# Implementation & grading checklist

Status key: ✅ done and verified locally · 🟡 needs your account/credentials · ⬜ not started

## MVP acceptance criteria
| # | Criterion | Status |
|---|---|---|
| 1 | Open the deployed application | 🟡 deploy to Vercel/Render/Neon |
| 2 | Register an account | ✅ |
| 3 | Log in | ✅ |
| 4 | Browse real football fixtures | 🟡 needs `FOOTBALL_API_KEY` (verified with labelled dev data + mocked API tests) |
| 5 | Open a match details page | ✅ |
| 6 | View statistical match analysis | ✅ |
| 7 | Create a personal prediction | ✅ |
| 8 | View saved predictions | ✅ |
| 9 | Update a prediction | ✅ |
| 10 | Delete a prediction | ✅ |
| 11 | Refresh and verify persistence | ✅ |
| 12 | Log out | ✅ |
| 13 | Desktop and mobile | ✅ (checked at 1440px and 375px) |

## Rubric
| Area | Evidence |
|---|---|
| Frontend (15) | React + Router CSR, responsive Tailwind layouts, semantic landmarks/skip link/focus states, loading/empty/error/success states on every page |
| Backend (15) | Express routes/controllers/models/services, GET/POST/PUT/DELETE, validation middleware, status codes 200/201/204/400/401/403/404/409/429/500/503, central error handler |
| Database (10) | `database/schema.sql` — PKs, FKs (cascade), UNIQUE, NOT NULL, CHECK constraints, indexes; full CRUD on `predictions` |
| External API (10) | `footballService.js` — API-Football, DB-backed cache, rate-limit + plan-error handling, key only on server |
| Authentication (10) | bcrypt (12 rounds), JWT, register/login/logout/me, `requireAuth`, `ProtectedRoute`, ownership checks (403) |
| Deployment (10) | `render.yaml`, `client/vercel.json`, Neon instructions in README — 🟡 needs your accounts |
| Presentation (20) | `docs/DEMO_SCRIPT.md` |
| Reflection (10) | README sections; **Learning outcomes must be written by you** |

## Remaining steps for you
1. Get an API-Football key → put it in `server/.env` → `cd server && npm run check:api`.
2. Push to GitHub, then follow README → Deployment (Neon → Render → Vercel).
3. Paste the live URLs into the README, add screenshots, write Learning outcomes.
