# Releasing Phase 1

How the football data infrastructure of Phase 1 can reach production, whether it should do so now, and how to go
back. Prepared and rehearsed on local databases on 29 December 2026. **Nothing here has been done in production, and
every step there needs the owner's approval.**

What Phase 1 is: [summary](phase-1-summary.md). The release of version 2.0.0, whose procedure this follows:
[release checklist](release-checklist.md).

## Recommendation: wait for the first forecast that uses it

| | Release Phase 1 now | Release it with the first useful Phase 2 improvement |
| --- | --- | --- |
| Benefit for users | None: no page, endpoint or forecast reads the data | The improvement itself |
| What is learned | That migrations, loading and an automatic deploy work in production | The same, when it matters |
| Production steps | Backup, migration, load, deploy; then again for every later change | Once |
| A later version of the dataset | Must replace the first one. Corrections are added, not overwritten, so an updated database is not identical to a freshly loaded one, and the load refuses it. The tables would have to be emptied first | Not needed: one version is loaded, the one the forecast was evaluated with |
| Going back | Easy, no database change | The same |
| Storage and memory | About 11 MB more, about 12 MB more memory, for nothing yet | The same, with a use |
| Risk while waiting | | `develop` moves further from `main`. An urgent fix still goes to `main` and then into `develop`, as before |
| Cost | $0 | $0 |

**Keep Phase 1 on `develop`.** It is the simpler and the safer way. Backtesting and training happen offline, on the
development database, so Phase 2 does not need the data in production either. It may turn out that production needs
only a small part, for example ratings and parameters; loading everything now would decide that too early.

Reasons to release earlier would be: a page that shows finished seasons, or a security fix that `main` can only get
together with `develop`. The code alone could also be released: it runs unchanged on production's present schema.

## What a release would change

`main` compared with `develop` (with the preparation described here):

| Area | Change | Effect on the live application |
| --- | --- | --- |
| Migrations `0002` to `0007` | 35 new tables. No statement touches `users`, `matches` or `predictions` | None. Needs no pause: users read and wrote during it in the rehearsal |
| `app/canonical/`, `app/historical/` | New. The application creates one internal object at startup, without a query | About 12 MB more memory |
| `app/db/` | Commands for migrations | Not loaded by the application |
| API, authentication, predictions, prediction engine, football service, configuration | None, except that `api/lifespan.py` creates that object | None: 85 answers of both versions are byte for byte the same |
| Frontend, `render.yaml`, dependencies, CI | None | Vercel skips the build. No Blueprint sync |

`develop` contains `main` and merges without a conflict.

### Compatibility

| | Production's schema today (`0001_baseline`) | Upgraded, with the data |
| --- | --- | --- |
| Version in production (`main`) | as today | works, all answers the same |
| New version (`develop`) | works, all answers the same | works, all answers the same |
| Version 1 (Express) | works | works, its build step included |

So the order of database and code does not matter, and going back never needs a change of the database. Accounts, password
hashes, tokens, predictions and match ids stay as they are.

One exception, which matters only to whoever runs commands: the **older** release command reports the newer schema as
unknown and stops. Always use the newest version's command.

### Hosting

- **GitHub:** `main` needs a pull request with the checks "Backend (Python)" and "Frontend"; no approval is
  required, and the owner can bypass both. No force pushes, no deletion.
- **Render:** a merge that changes `backend/` should deploy by itself. This has not been observed yet
  ([after the release](post-release.md), section 4), so watch for it and deploy by hand if nothing starts. The build
  installs the locked dependencies only: it migrates nothing and downloads no football data. Startup does neither.
- **Vercel:** builds `main` only when `client/` changed.
- **Settings and secrets:** no new variable. `FOOTBALL_SYNC_ENABLED` stays `false`.

## How the data gets there

One command loads everything, from a trusted computer straight into the database:

```bash
APP_ENV=production DATABASE_URL=... uv run --locked python -m app.canonical.release check \
  --files <folder> --snapshot <file> --confirm <database>@<host>
```

| Action | What it does |
| --- | --- |
| `verify` | Only reads. Is the expected dataset there, and from which sources do its rows come? |
| `check` | The complete load, rolled back at the end |
| `load` | The complete load. It commits only if the result is exactly the expected dataset. If it is already there, nothing is written |

Why it can be trusted:

- **Pinned input.** 37 openfootball files at fixed revisions and the Wikidata snapshot, each with its SHA-256 in the
  repository. All are read and checked before a connection opens. Nothing is downloaded.
- **Decisions with the code.** Permissions, rules, spellings, rulings and reviewed statements are files in the repository.
- **One transaction.** Reference data, matches, decisions, managers and grounds: all or nothing. The locks of the
  migrations and of the imports are held, so neither can run at the same time.
- **A known result.** `backend/app/canonical/expected_dataset.json` holds the number of rows of every table and the
  [identity](historical-data-access.md#naming-the-data-of-an-experiment) of the dataset. Any difference rolls back.
- **Permissions.** Rows from a source that does not allow storing are refused, without an exception.
- **Users' data.** The transaction must not have written to `users`, `matches` or `predictions`. What users do at the same
  time is not affected.
- **The release command's rules**: production settings from the environment only, verified TLS, the direct endpoint, an
  exact confirmation, limits on waiting, no secrets in the output.
- If the computer or its connection disappears, the server ends the transaction after five minutes and frees its locks. The
  migration command now has this limit too.

The alternatives were weighed and left out:

| | Why not |
| --- | --- |
| Restoring a dump of the tables | Fast, but it skips every check of the imports, and its row numbers can collide. Keeping it in step with the code would be another task |
| Loading during the build or at startup | A deployment would depend on the data and could change it. The free service has no shell or one-off jobs |
| The files in the repository | 4.6 MB that change rarely. Checksums are enough; the files are kept with the backups |
| A job in GitHub Actions | It would need production's credentials in GitHub |

**The source files exist only on the owner's computer.** The openfootball files can be downloaded again at their pinned
revisions. The Wikidata snapshot cannot: a new download gives today's statements. Since 29 December there is a second copy of it,
checked byte for byte and used for the final rehearsal. Both copies are on the same computer, so its loss would take
both: a copy on another disk is still missing.

## Rights

A permission for one use says nothing about another. For the rows that would be stored:

| Source | Rows | Store | Display | Derive forecasts | Train |
| --- | ---: | --- | --- | --- | --- |
| openfootball (CC0) | 24,276 | yes | yes | yes | yes |
| Wikidata (CC0) | 4,399 | yes | yes | yes, by our rules for each statement | yes, the same |
| The project's own decisions | 6 with a source entry (three open issues and their links); also the rules, rulings, permissions and checks | yes | yes | yes | yes |
| UEFA (its own terms) | 0 | no | not decided | no | no |
| football-data.org | 0 | not stated | not stated | not stated | not stated |
| Wikipedia, OpenLigaDB | 0 | no / yes, separately | no | no | no |

Rows without a source of their own (teams, fixtures, managers and so on) belong to rows in the table.

- **Wikipedia:** no sentence, name, date or number was copied. What is kept are 62 links to season pages, and for 782
  team-seasons whether the page confirms our ground. 657 values are marked as coming from Wikipedia *according to
  Wikidata*; they are Wikidata's statements, and no model may use them.
- **UEFA:** its terms allow private viewing only. Two results that had been entered by hand as evidence were removed on 29
  December 2026. The project's own note remains: these two matches are disputed, with a link to each report. The groups
  of 2023-24, once entered as UEFA drew them, have been removed as well: they follow from our fixtures.
  UEFA's regulations are linked as the evidence for rules.
- **football-data.org:** its numbers for the six competitions were removed too, because its terms do not say that they may be
  stored. The saved matches need only the Premier League's, which the application's configuration has had since version 1.
- **People:** 575 coaches with name, Wikidata number, clubs and dates of appointment. No birth dates, no pictures.
- Nothing becomes public with this release. Showing any of it is a separate decision for each source.

This is a record of the project's decisions, not legal advice.

## Rehearsal (29 December 2026)

On a disposable PostgreSQL 18 server that accepts only verified TLS, with synthetic accounts, matches and predictions, starting
from production's state: the version of `main`, its schema at `0001_baseline`. All 109 checks passed, and all three with
visitors during the real upgrade and load ([tools](../backend/tests/release_rehearsal/README.md)).
Everything was repeated with the final dataset, after the corrections of the same day, with the same results.
Repeated on 30 December 2026 with today's dataset (43,796 rows, without the entered groups): all checks passed again. The times below
are those of 29 December.

| Rehearsed | Result |
| --- | --- |
| Backup with `pg_dump`, restored and compared row by row | identical |
| New version on the old schema | same 85 answers as the version in production |
| Upgrade without its lock; upgrade killed halfway | nothing changed; the next attempt works |
| Upgrade `0001` to `0007`, with visitors | 0.5 s; their slowest request 13 ms |
| Load before the upgrade, or with another confirmation | refused |
| Load killed, stopped with Ctrl-C, connection closed by the server, database server crashed | nothing stored; users unaffected; the next load works |
| Connection silent in the middle of a load | a second load is refused; the server ends the first by itself |
| Load, with visitors | the complete expected dataset (43,828 rows that day); their slowest request 70 ms |
| Load again | nothing written |
| One score changed by hand | `verify` reports it, and a load over it is refused |
| Accounts, matches, predictions and their sequences after every step | unchanged |
| Older and new version on the result: registration, login, predictions, ownership, locks | all work |
| Version 1, its build step included, and back again | works |
| Undoing the revisions, on a copy | refused while they hold data; after emptying the tables it works and users keep everything |

## Time and resources

**Measured** on an Apple-silicon laptop with a local database unless stated otherwise; **estimated** where production is
concerned.

| | Measured | Estimated in production |
| --- | --- | --- |
| Upgrade | 0.5 s | a few seconds |
| Load | 4 s locally. 5 min 51 s with an added delay of 26 ms per round trip, which is what this computer measures to the database's region (11,096 statements) | about 6 minutes from the owner's computer; `check` takes as long again |
| Memory of the load, on the computer that runs it | 133 MB | the same |
| Storage | 9.7 MB for the new tables, 3.7 MB of it indexes; the database grows by 11 MB | the same. The project uses 33 MB of 1 GB today |
| Space left behind by loads that were rolled back | 8 MB after one complete and five partial ones, until PostgreSQL reuses it | similar: run `check` once, not repeatedly |
| Change history written by the load | 16 MB | the same; the free plan keeps 1 GB |
| Application startup | 0.70 s, before 0.63 s | a cold start stays at 20 to 30 s, most of it Render's own |
| Application memory after startup / under load, with its launcher | 126 / 136 MB, before 114 / 127 | of 512 MB |
| Requests: matches, analysis, predictions | 8.1, 5.8, 1.4 ms, as before | unchanged |
| Historical questions (internal) | 6 to 19 ms, 3 to 14 queries each and 3 to open | no request asks any |
| Neon compute | 7 of 100 CU-hours used this month | less than 0.5 more, once |

Free plans, read on 29 December 2026 ([Neon](https://neon.com/docs/introduction/plans),
[Render](https://render.com/docs/free), [Vercel](https://vercel.com/docs/plans/hobby)): nothing comes near a limit, and
**the monthly cost stays $0**.

What to watch:

- **Cold starts** are unchanged. Render also says that it may restart a free service at any time.
- **Connection pooling:** the load needs one direct connection for its whole duration. The pooled endpoint is refused.
- **A long transaction** over the internet can break. Then nothing is stored and it is run again.
- **Import timeouts:** a single statement may take 120 s; the longest took 0.06 s.
- Neon ends idle computes after five minutes. The load is never idle that long.

## Checklist

Only after an explicit approval of this release. Who: **O** the owner, **C** can be done in a session with approval.
Secrets as in the [release checklist](release-checklist.md): typed into a silent prompt, never into a file, a command
line or a chat.

Before:

1. [x] **O** Decide on UEFA's two results: removed on 29 December 2026 ([rights](#rights)).
2. [ ] **C** `develop` is green, contains `main`, and holds the improvement that is the reason for the release.
3. [ ] **C** If data, decisions, rules or schema changed: a new `expected_dataset.json`, and the rehearsal again.
4. [ ] **C** `check` and `load` on the disposable server with the files that will be used.
5. [ ] **C** Production is healthy: `/api/health` is `ok`/`ok`, no errors in the logs.

Database (the live version keeps running):

6. [ ] **O** A restore point: a new Neon branch without expiry. The two of 24 December stay.
7. [ ] **C** `pg_dump` over the direct endpoint, its checksum, and a comparison of the rows.
8. [ ] **O/C** `app.db.release inspect`: must say `managed at 0001_baseline`, without differences, `next: upgrade`.
   Otherwise stop.
9. [ ] **O/C** `app.db.release upgrade --confirm ...`: must end with `committed`. Then `inspect` again.
10. [ ] **C** The live application: health, matches, a login.
11. [ ] **O/C** `app.canonical.release load ...`: must end with `committed`. Then `verify`.
    If the connection broke, run `verify` first: it says whether the data is there.

Application:

12. [ ] **O/C** Pull request `develop` to `main`, checks green, merge with a merge commit.
13. [ ] **C** Render's Events for three minutes. If no deploy starts, **O** deploys by hand.
14. [ ] **C** Smoke tests as in the [release checklist](release-checklist.md#6-smoke-tests), with a test account that is
    deleted afterwards. Then compare the existing rows with step 7.
15. [ ] **O** Tag and GitHub release. **C** Watch for a week as [after version 2.0.0](post-release.md).

## Going back

| What went wrong | What to do | Database |
| --- | --- | --- |
| Upgrade or load failed | Nothing: it was rolled back. Find the reason, try again, or stop here. The application does not need either | unchanged |
| The upgrade worked, the load did not | Leave it. Empty tables disturb nothing | unchanged |
| The new version misbehaves | Revert the merge on `main` in a pull request; Render builds the previous version again within minutes. Faster, if still offered: **Rollback** at the previous deploy. It needs that deploy's build, which the free plan keeps for 7 days, and it turns automatic deploys off. The revert is needed in both cases | stays upgraded, with its data |
| Back to version 1 | `hotfix/restore-v1-2`, as described in the [release checklist](release-checklist.md#9-rollback), section 9. It conflicts with `develop` in the same two files as with `main` | stays upgraded |
| Users' data is damaged (no step here writes it) | The restore point of step 6, then the dump of step 7. Everything written since is lost | replaced |
| The historical tables must go | Not a rollback. Emptying them and undoing the revisions deletes data and needs its own approval | rehearsed on a copy |

Render's own [rollback](https://render.com/docs/rollbacks) was not tried here.
