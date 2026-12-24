# Recorded Express results

The Python backend is a port of the Express backend released as v1.0.0. Its behaviour is
compared with Express's own results, recorded into the JSON files below. Express was removed
from `develop` in Stage 7, but every comparison still runs: the Python tests read only the
recordings, never Express.

The recordings were made by Node.js scripts against the Express code of commit `7965024`, the
last `develop` commit that contains `server/`. That Express code is v1.0.0's application code;
the only additions after v1.0.0 are the test-database safeguards (the `TEST_DATABASE_URL` guard
in `env.js` and the shared advisory lock in the tests).

## The recordings

| File | Made by (at `7965024`) | What it holds |
| --- | --- | --- |
| `golden/*.json` | `golden/generate_golden.mjs` | Prediction engine, rate limiter and fictional fixtures outputs for deterministic synthetic inputs |
| `auth_compat/vectors.json` | `auth_compat/generate_vectors.mjs` | bcryptjs hashes (fixed salts), jsonwebtoken tokens (fixed time, synthetic secret), `ms` durations, and the tokens Express accepts that Python refuses |
| `predictions_compat/vectors.json` | `predictions_compat/generate_vectors.mjs` | What Express's prediction validators and JavaScript's `Number()` make of synthetic bodies |
| `repository_parity/expected_express.json` | `repository_parity/express_repositories.mjs` | The Express models' results for `repository_parity/scenario.json`, on freshly reset tables |
| `football_parity/expected_express.json` | `football_parity/express_football.mjs` | The Express football service's results for `football_parity/scenario.json` (fetch replaced) |
| `api_contract/expected_express.json` | `api_contract/record_express.mjs` | Express's HTTP responses to `api_contract/scenario.json`, with `seed.sql` loaded |
| `express_v1/*.js` | copied from `v1.0.0:server/src/` | The four model and controller files whose SQL `test_repository_queries.py` compares with the Python queries (hashes pinned in the test) |

Every input is synthetic or fictional. Nothing reached the network: the scripts replaced
`fetch` before any request.

How the recordings are normalised (the Python tests normalise their own results the same way):

- Times that differ between runs (PostgreSQL's `NOW()`, the service clock) are replaced by a
  placeholder after their ISO format is checked.
- API contract responses: the `date`, `connection` and `keep-alive` headers are dropped, header
  names are lowercase and sorted, and a step's `mask` hides only the values it names (the
  health check's timestamp and uptime, account creation times, and the ETag and Content-Length
  that depend on them), after checking their format. Both backends run with the clock fixed at
  2026-11-30T00:53:20.123Z, so login tokens and rate-limit seconds are compared unmasked.
- The contract recorder imported Express's routes with a non-test `NODE_ENV`, so the recording
  shows the production login limit (20 per 15 minutes), not the test limit of 1000.
- Head-to-head lookups failed as an unreachable provider would, so Express answered with its
  same-season fallback, which is what Python returns while football synchronisation is disabled.

## What can no longer be checked

While Express existed, live tests confirmed that each recording was current (`--check`) and that
Express's bcryptjs and jsonwebtoken accepted the hashes and tokens Python makes. Without Express
these cannot run. Python's hashes and tokens are still required to be byte-identical to the
recorded ones, which covers the same compatibility for the recorded cases.

## Making a recording again

Only after an approved change to the behaviour being compared, and never while other database
tests run (the scripts reset `against_the_odds_test` under the shared lock):

```bash
git worktree add ../ato-express 7965024        # outside this repository
cd ../ato-express && nvm use                     # Node.js 26
(cd server && npm ci)
cp <your server/.env> server/.env                # needs TEST_DATABASE_URL; never commit it
node backend/tests/golden/generate_golden.mjs
node backend/tests/auth_compat/generate_vectors.mjs
node backend/tests/predictions_compat/generate_vectors.mjs
node backend/tests/api_contract/record_express.mjs
(cd server && NODE_ENV=test node ../backend/tests/repository_parity/express_repositories.mjs)
(cd server && NODE_ENV=test node ../backend/tests/football_parity/express_football.mjs)
```

If a scenario changed, copy the new `scenario.json` into the worktree first. Then copy the
regenerated JSON files back into this folder, review every difference, and run the Python tests.
Remove the worktree with `git worktree remove ../ato-express` when done.
