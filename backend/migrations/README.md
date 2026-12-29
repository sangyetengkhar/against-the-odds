# Database migrations

The Python backend manages the PostgreSQL schema with Alembic. Migrations are written by hand
and reviewed; nothing is generated from models (there are none).

`database/schema.sql` created version 1's schema. It is kept for the rollback to version 1 and must
not change: a test checks that it still creates exactly the baseline.

## Files

| Path | Purpose |
| --- | --- |
| `alembic.ini` | Script location and file names only. It names no database. |
| `migrations/env.py` | Runs a migration only on a connection passed in by `app.db.migrations`. From the command line, `upgrade`, `downgrade`, `stamp`, `current`, `check`, `--sql` and `--autogenerate` stop with `MigrationTargetError`. |
| `migrations/versions/20261218_0001_baseline.py` | The baseline: the schema of `schema.sql` at v1.0.0, written out once. Immutable (a test pins its hash). |
| `migrations/versions/20261226_0002_canonical_foundation.py` | New tables for the [football data foundation](../../docs/football-data-foundation.md). Adds tables only. |
| `migrations/versions/20261226_0003_historical_fixtures.py` | Fixtures, versioned schedules and results, data issues and rule evidence. Adds tables, and columns to two canonical tables. |
| `migrations/versions/20261226_0004_standings.py` | Points adjustments, rulings on results, groups, and the edition behind official rule evidence. Adds tables, two columns, and two allowed tie-breaker names. |
| `migrations/versions/20261227_0005_match_events.py` | The course of a match (planned kick-off to end), matches no usable source has, and decisions about open issues. Adds a table and two columns. |
| `migrations/versions/20261227_0006_managers_venues.py` | Managers and grounds with their history, checks of the home grounds, and one more kind of open issue. Adds tables. |
| `migrations/versions/20261228_0007_statement_origin.py` | Where Wikidata says that a ground's details come from. Adds five columns. |
| `migrations/catalog/<revision>.json` | What the database catalog must look like at each revision. Written from PostgreSQL by `tests/write_catalog_snapshot.py`, never by hand. |
| `app/db/migrations.py` | Inspection, adoption and upgrade (see below), and the list of tables the migrations create. Reads no settings and opens no connection. |

## How a database is classified

`inspect_schema(connection)` only reads. It compares the catalog of the `public` schema with
the snapshot of the expected revision: tables, columns (type, nullability, default, identity),
constraints and indexes (PostgreSQL's own definitions), sequences, and any views, triggers,
functions or types. It ignores the column order and the current sequence values.

| State | Meaning | `upgrade()` |
| --- | --- | --- |
| empty | No application tables and no other objects | Builds the schema from the migrations |
| unmanaged | Created by `schema.sql`, no `alembic_version`, catalog identical to the baseline | Refuses unless `adopt=True`; then records the baseline without touching any table, and upgrades |
| managed | `alembic_version` holds one known revision and the catalog matches its snapshot | Upgrades to the head (nothing to do if already there) |
| incompatible | Anything else: a missing, extra or changed table, column, constraint, index or sequence; an unknown or repeated revision; other objects in the schema | Refuses and changes nothing; the error lists every difference |

`upgrade()` runs in the caller's transaction. It first takes a transaction-level advisory lock
(`ATO_MIGR`), so two upgrades never overlap: the second waits, then finds the work done. After
any change it checks the catalog against the snapshot of the revision reached. PostgreSQL runs
DDL in transactions, so a failure at any point leaves the database as it was.

Adoption never runs `schema.sql` and never stamps blindly: only a database whose catalog is
identical to the baseline is stamped. Both V1 histories are covered by tests: a database created
by the current `schema.sql`, and one created by the first version (`c2777b3`, before multi-provider
support) and then upgraded in place by later deploys.

## Where migrations run

- The protected local test database: the test lifecycle (`tests/database_lifecycle.py`) drops
  the application tables and builds them with `upgrade()`, after the guard's identity,
  privilege, lock and `current_database()` checks.
- The local development database, through `app/db/development.py` below. It accepts no other target.
- Production, only at an approved release, through the release command below, which refuses every
  local development and test database, role and server.
- The Alembic command line never connects anywhere (`env.py` refuses).

## The development command (`app/db/development.py`)

Run from `backend/`; settings come from `backend/.env` and must say `APP_ENV=development`:

```bash
pg_dump -Fc ...   # first: a backup outside the repository
uv run --locked python -m app.db.development inspect
uv run --locked python -m app.db.development adopt --confirm against_the_odds    # created by schema.sql
uv run --locked python -m app.db.development upgrade --confirm against_the_odds  # later revisions
```

It runs the release command's checks: one transaction under the migration lock, rolled back if any
existing row count or sequence value changes. To go back, create the tables with `schema.sql` in an
empty database and restore the data only (`pg_restore --data-only`): a full restore gives the same
rows, but PostgreSQL rewords two of the baseline's checks, and adoption then refuses the database.

## The release command (`app/db/release.py`)

Run from `backend/` on the owner's machine (Render's free plan has no shell, pre-deploy command or
one-off jobs), with production's direct-endpoint URL in the process environment only; never put
it in `backend/.env`, which the command does not read:

| Step | Command | Changes the database |
| --- | --- | --- |
| Look | `APP_ENV=production DATABASE_URL=<direct URL> uv run --locked python -m app.db.release inspect` | no (READ ONLY transaction) |
| Adopt a schema.sql database | `... python -m app.db.release adopt --confirm <database>@<host>` | adds `alembic_version` and its row |
| Later revisions, or an empty database | `... python -m app.db.release upgrade --confirm <database>@<host>` | runs the new revisions |

- The URL must pass the production rules (`app/db/production.py`): `sslmode=verify-full`, the
  system CA bundle or an explicit certificate file, no local database. Neon's pooled `-pooler`
  host is refused: use the direct endpoint.
- `--confirm` must name exactly the database and host in the URL, so a URL for the wrong
  environment is refused before connecting. `inspect` needs no confirmation.
- `adopt` accepts only `unmanaged` (catalog equal to the baseline); `upgrade` accepts `empty` or
  `managed`. `incompatible` is always refused, with every difference listed: it needs a reviewed
  plan, never a stamp. Running either again when there is nothing to do changes nothing (exit 0).
- One transaction: the migration lock is taken first (a second run waits, then sees the result),
  `lock_timeout` 5 s (a session holding a conflicting lock makes it fail instead of hang),
  `statement_timeout` 120 s, an abandoned transaction ends after five minutes, and row counts and
  sequence values are compared before and after; any difference rolls everything back.
- Use the newest version's command: an older one reports a newer schema as `incompatible`.
- Output: database, host, port, role, PostgreSQL version, session time zone, schema state and
  differences, row counts and sequence values. Never the URL, the password or raw error text
  (database errors show only their class and SQLSTATE). Exit status 0 done, 1 refused or
  failed with nothing changed, 2 usage.

Rehearsal (synthetic data, a disposable TLS-only server on this machine, never ports 5432/5433):

```bash
tests/release_rehearsal/disposable_server.sh start <dir> 5434
PYTHONPATH=. uv run --locked python tests/release_rehearsal/check_tls.py <dir>
PYTHONPATH=. uv run --locked python tests/release_rehearsal/rehearse_migrations.py <dir>
tests/release_rehearsal/disposable_server.sh stop <dir>
```

`rehearse_migrations.py` runs the command as a separate process through eight scenarios: fresh
build; adoption of an empty schema.sql database; adoption with synthetic users, matches and
predictions (rows, hashes, ids and sequences unchanged, new ids continue); incompatible and
partially migrated schemas refused unchanged; a failure part-way (read-only database) rolled
back; a held migration lock and two simultaneous adoptions; schema.sql run again on the adopted
database (what V1's build does after a rollback) and repeated runs; and a database with data at the
baseline, which is production's state, upgraded to the latest revision.

## Commands

All from `backend/`, with no Express database tests running at the same time:

| Task | Command |
| --- | --- |
| Migration tests (rolled back, plus three with their own lifecycle) | `APP_ENV=test uv run pytest tests/test_migrations.py` |
| Check the snapshots are current | `APP_ENV=test PYTHONPATH=. uv run --locked python tests/write_catalog_snapshot.py --check` |
| Write the snapshots after adding a revision | `APP_ENV=test PYTHONPATH=. uv run --locked python tests/write_catalog_snapshot.py` |
| Start a new revision file | `uv run alembic revision -m "short description" --rev-id 0007_short_name` |

The snapshot writer works in one transaction that is always rolled back, so it leaves the test
database as it found it.

## Adding a revision

1. Start the file with the command above and write `upgrade()` with `op.execute` and plain SQL.
   Say in the docstring what happens to existing rows. Prefer changes that are safe while the
   previous version of the app is still running (add before you remove).
2. Write `downgrade()` only for disposable databases; it may drop data. Production is never
   downgraded (see the limits below).
3. Run the snapshot writer, review the new JSON as carefully as the migration, and run the tests.
4. Add new tables to `CANONICAL_TABLES` in `app/db/migrations.py`: the test reset drops exactly the
   listed tables, and a test compares the list with the catalog.
5. Write text columns as `TEXT`. PostgreSQL rewords an `IN` check on a `VARCHAR` column after a dump
   and restore, so the restored database would no longer equal its snapshot; a test checks this.
6. Never edit a revision once it is on `develop`, and never edit the baseline.

After switching to a branch without the latest revision, the test database still has the newer
tables and the next test run refuses it. Drop those tables in `against_the_odds_test` (never in another
database) and run the tests again.

## Backups and rollback limits

- Adoption adds only the `alembic_version` table and its one row. Undoing it means dropping
  that table; no application data is touched.
- A failed upgrade rolls back completely (tested with a revision that fails half-way and with
  one whose result differs from its snapshot).
- A committed upgrade is not undone with `downgrade()` on a database whose data matters:
  downgrades can drop data. Recover with a backup taken just before, or with a new forward
  revision. Undoing all revisions down to the baseline fails while historical data is stored, and
  changes nothing. The application never needs it: version 2.0.0 and version 1 run on the newest
  schema ([rehearsed](../../docs/phase-1-release.md)).
- Sequences keep their values through adoption and upgrades (tested), so new ids continue
  after the existing ones.

## Production adoption (done at the v2.0.0 release)

Production has been managed at `0001_baseline` since 24 December 2026. Later revisions reach it only
with a release that is approved for them, through `upgrade`. The ordered steps, backups, stop
conditions and rollback of the adoption are in `docs/release-checklist.md`. In short: back up (Neon snapshot or branch plus `pg_dump` over the
direct endpoint), `inspect` (must say `unmanaged` with no differences, otherwise stop), `adopt`
with the confirmation, `inspect` again (`managed at 0001_baseline`, same row counts), then switch
Render to the Python service. Express keeps working on the adopted database (rehearsed), so
rolling back the runtime needs no database change.
