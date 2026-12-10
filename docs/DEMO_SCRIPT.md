# Five-minute demo script

**Before you start:** open `https://<render>/api/health` ~1 minute early (Render free tier cold start), have the app open in one tab and the GitHub repo in another, and be logged out.

| Time | Show | Say |
|---|---|---|
| 0:00–0:30 | Landing page | "Against the Odds is a football analytics app: real Premier League fixtures, a transparent statistical forecast for each match, and your own predictions." Point at the live featured-match preview. |
| 0:30–1:15 | Match Centre | Filter Upcoming / Results, search a team, change matchday. Point at the **"Live from API-Football / cached"** badge: "The browser never calls API-Football — my Express server fetches the whole season in one request and caches it in PostgreSQL, so we stay inside the 100-requests/day free limit." |
| 1:15–2:30 | Match analysis | Probabilities, predicted score, xG. Factor chart: "Five weighted factors — form 35, attack 25, defence 20, home 10, head-to-head 10 — produce an edge; the edge splits expected goals; a Poisson model sums all 121 scorelines into win/draw/loss that always total 100%. If data is missing its weight is redistributed. It's deterministic and unit-tested — not AI." |
| 2:30–3:30 | Auth + CRUD | Click Log in → Register (show a validation error), create account. Save a prediction (**POST**), go to My Predictions (**GET**), edit to a draw (**PUT**), refresh to show persistence, delete with confirmation (**DELETE**). |
| 3:30–4:15 | Backend & DB | In the repo: `routes → controllers → models`, `predictionEngine.js`, `schema.sql` (unique user+match, CHECK that score matches outcome, FKs). Optionally run `npm test` (47 passing) or show a 403 when one user edits another's prediction. |
| 4:15–4:45 | Security | bcrypt hashing, JWT on protected routes, ownership checks, parameterized SQL, rate-limited login, secrets only in env vars. |
| 4:45–5:00 | Deployment | Vercel (frontend) → Render (API, `/api/health`) → Neon (Postgres). Log out; show `/predictions` redirects to login. |
