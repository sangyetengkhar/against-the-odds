# Release rehearsal

Tools that rehearse a release on this machine with synthetic data only. They never touch
the development database, the protected test database or production. They run on a throwaway
PostgreSQL 18 cluster that accepts only TLS, has its own certificate authority and synthetic
credentials, and refuses ports 5432 and 5433.

| File | What it does |
| --- | --- |
| `disposable_server.sh start <dir> [port]` / `stop <dir>` | Creates or stops the cluster in `<dir>` (default port 5434). Writes `<dir>/rehearsal.env` (mode 600) with the rehearsal URLs; never prints a password. |
| `check_tls.py <dir>` | The production TLS rules with real libpq connections: verify-full checks the chain and the host name, the system CA bundle rejects a private CA, `sslmode=require` and IP hosts are refused, errors reveal no credentials. |
| `rehearse_migrations.py <dir>` | The release migration command (`python -m app.db.release`) as a separate process, in eight scenarios (see `migrations/README.md`). |
| `serve_production.py <dir> [--port]` | Starts the API with render.yaml's command and `APP_ENV=production` against the cluster (binding 127.0.0.1), the football provider pointed at `https://localhost:9`, where nothing listens. It uses the configuration after both follow-up switches (`FOOTBALL_SYNC_ENABLED=true`, `TRUSTED_PROXY_HOPS=3`), so the failing-provider path and proxy hop counting are exercised; the cutover itself starts with both off (release checklist D4, D5). |
| `rehearse_release.py prepare\|journey\|rollback\|all <dir> --v1 <copy>` | The release end to end: V1's state and a verified `pg_dump` backup, adoption, the V2 journey with measurements, then V1 again on the adopted database, recovery from the backup and undoing the adoption (on copies). |
| `rehearse_data_release.py release\|live\|network <dir> --main <copy> --v1 <copy> --files <folder> --snapshot <file>` | The release of Phase 1 ([record](../../../docs/phase-1-release.md)): from the version and schema of production to the newest schema with the historical data, with every kind of interruption, then both versions and V1 on the result. `live`: with visitors during the real steps. `network`: the load with a delay (`slow_network.py`, `--round-trip-ms`). |

Run from `backend/`, with Node 26 installed by nvm for the V1 steps:

```bash
tests/release_rehearsal/disposable_server.sh start /path/to/scratch/rehearsal
mkdir /path/to/scratch/v1 && git -C .. archive v1.0.0 server database | tar -x -C /path/to/scratch/v1
ln -s "$PWD/../server/node_modules" /path/to/scratch/v1/server/node_modules   # V1's installed packages
PYTHONPATH=. uv run --locked python tests/release_rehearsal/check_tls.py /path/to/scratch/rehearsal
PYTHONPATH=. uv run --locked python tests/release_rehearsal/rehearse_migrations.py /path/to/scratch/rehearsal
(cd tests/release_rehearsal && PYTHONPATH=../.. uv run --locked python rehearse_release.py all /path/to/scratch/rehearsal --v1 /path/to/scratch/v1)
# The release of Phase 1, with a copy of the version that production runs:
mkdir /path/to/scratch/main && git -C .. archive origin/main backend | tar -x -C /path/to/scratch/main
ln -s "$PWD/.venv" /path/to/scratch/main/backend/.venv
(cd tests/release_rehearsal && PYTHONPATH=../.. uv run --locked python rehearse_data_release.py release /path/to/scratch/rehearsal \
  --main /path/to/scratch/main/backend --v1 /path/to/scratch/v1 --files <openfootball folder> --snapshot <Wikidata file>)
tests/release_rehearsal/disposable_server.sh stop /path/to/scratch/rehearsal
```

The V1 copy comes from `git archive`, so it has no `.env`: V1 never sees a real credential.
Keep scratch directories outside the repository.
