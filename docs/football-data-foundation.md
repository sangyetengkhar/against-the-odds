# Football data foundation

The design of the project's own football data (Phase 1): several competitions and seasons, from
several sources, kept so that a forecast for a past match can only use what was known before it.
It is being built in milestones. **The live application does not use any of it yet**, and it runs only
on local databases.

| Milestone | Content | State |
| --- | --- | --- |
| 1 | Sources and permissions, competitions, seasons and their rules, team identity, participation, safe imports | exists |
| 2 | Fixtures and results for the six competitions from openfootball, corrections, data issues, a check against the existing matches | exists |
| 3 | Standings, two-legged ties, points deductions, rules checked against official regulations, results checked against independent sources | planned |

Scope: Premier League, La Liga, Bundesliga, Serie A, Ligue 1 and the UEFA Champions League
(without qualifying rounds), seasons 2021-22 to 2025-26, plus 2020-21 as a warm-up season.

## Principles

- **Existing data stays.** `users`, `matches` and `predictions`, their ids, the API and the
  prediction engine are unchanged. The canonical fixtures are meant to become the authoritative
  source; `matches` will then be linked to them for compatibility, not kept as a second,
  independent source.
- **Own identifiers.** A source's identifier appears only in a mapping table.
- **Nothing is guessed.** An unresolved team name, a missing score or a disagreement between
  sources is kept visible and decided by a person, never filled in or overwritten.
- **Facts carry their origin**: source, exact revision, and when they became available.

## Tables

| Table | Holds |
| --- | --- |
| `data_sources`, `source_permissions` | Each source, its licence and origin, and a decision for each of five operations |
| `source_revisions` | The exact file or response a fact came from: location, revision, SHA-256, retrieval time |
| `ingestion_runs` | One row per committed or failed import |
| `competitions`, `competition_external_ids` | The six competitions and their identifiers in each source |
| `seasons`, `stages`, `stage_outcomes` | Each season's phases with that season's own rules, and what each table position leads to |
| `teams`, `team_names`, `team_external_ids` | Our teams, and how each source spells or numbers them |
| `season_teams` | Which teams took part in which season; one row per competition |
| `stage_rule_evidence` | How far each rule of a stage has been checked |
| `fixtures` | A match's lasting identity: season, stage, home team, away team, occurrence |
| `fixture_schedules` | Every version of its date, time, round and group |
| `fixture_results` | Every version of its outcome and scores |
| `data_issues` | Missing scores, cancellations, awards, corrections and conflicts, open until resolved |

Revision `0002_canonical_foundation` adds the first seven rows, `0003_historical_fixtures` the others.

### Season rules

Rules are data, per season and stage, so a rule change never becomes a condition in code:

- Table stages: points, the ordered tie-breakers, whether head-to-head counts only after all
  meetings, and the outcome of each position (advances, another competition, relegation play-off,
  relegated). Champions League: eight groups until 2023-24, one 36-team league phase since.
- Knockout stages: one or two legs, the away goals rule (last used in 2020-21), extra time,
  penalties, neutral venue.
- Each stage names the page revision its rules were read from.
- Not stored yet: which league positions led to European places (that depends on cup winners,
  so storing it as a season rule would leak later knowledge) and points deductions (dated
  events). Both belong to milestone 3.

Promotion and relegation are not stored: they are the difference between two seasons' teams
(`app/canonical/participation.py`), and unknown when the earlier season is missing.

### How reliable the rules are

**The rules are preliminary.** They were read on Wikipedia, at fixed page revisions, and none has been
checked against a competition's own regulations. `stage_rule_evidence` records this for every rule of
every stage:

| Status | Meaning | Rules now |
| --- | --- | ---: |
| `official` | Checked against the competition's regulations | 0 |
| `secondary` | Read on another page, which is named with its revision | 293 |
| `assumed` | The page does not say; the assumption is written down | 15 |

Only `official` may be called verified. Open questions for milestone 3, to be settled with the official
regulations where they can be obtained:

- **When head-to-head starts to count** (all 15 assumptions): the Premier League in every season, the
  Bundesliga until 2023-24 and Ligue 1 in 2020-21 are assumed to wait until both meetings are played;
  the Champions League groups are assumed to use the same criteria before the group is finished.
- **More than two teams level**: whether head-to-head is computed among all of them and restarted for
  those still level.
- **What the page order leaves out**: the last criteria of some competitions (play-off, draw, fair
  play, coefficients), and for which positions a deciding match is played.
- **The away goals rule** in 2020-21: whether it also applied in extra time.

## Permissions

Each source has a separate decision (`allowed`, `denied` or `unknown`) for collecting, storing,
displaying, deriving forecasts and training models. `require_permission` refuses anything that is
not explicitly allowed, including a missing decision, and a combined value needs every
contributing source to allow the operation.

| Source | Collect | Store | Display | Derive | Train | Use |
| --- | --- | --- | --- | --- | --- | --- |
| openfootball (CC0) | yes | yes | yes | yes | yes | History |
| Wikidata (CC0) | yes | yes | yes | yes | yes | Later: managers, venues |
| OpenLigaDB (ODbL) | yes | yes, separately | no | no | no | Checking other sources only |
| football-data.org | yes | unknown | unknown | unknown | unknown | Blocked for this data until the provider answers |

openfootball also keeps files copied from OpenLigaDB. They are not imported, but agreement between
those two sources must not be counted as independent confirmation.

This is a record of the project's decisions, not legal advice. The decisions do not switch off
anything in the live application, which keeps serving its already saved football-data.org data as
before (see the [provider review](football-data-providers.md)).

## Questions about the past

Every fact a forecast could use has a status, a time and the basis for that time:

| Status | Meaning | Strict mode | Reconstructed mode |
| --- | --- | --- | --- |
| verified | Evidence that it was public by that time | used | used |
| reconstructed | The time follows from a stated assumption | not used | used |
| unknown | No usable time | never used | never used |

A question must state its moment (with a time zone) and its mode. An assumption such as "the
result was known three hours after kick-off" is `reconstructed`, never `verified`. Data imported in
bulk was first observed at the import, so strict mode finds almost nothing in history: any
backtest in reconstructed mode has to say so. Season rules are recorded as reconstructed, known on
the first day of the season.

Facts that can change (schedules and results now; standings, deductions and managers later) are stored
as versions, so a correction adds a version instead of rewriting what was known earlier. The same two
modes apply to all of them.

## Fixtures and results

A fixture is identified by its stage, home team, away team and occurrence number: 1 normally, 2 for a
replay or a league that meets four times. The date is not part of it, because a postponed match is
still the same match.

**Scores** are kept apart: half-time, full-time (after 90 minutes), extra time (after 120 minutes) and
penalties (the shoot-out alone). Outcomes are `played`, `awarded`, `cancelled` and `not_reported`. An
awarded score has no half-time score and is never read as played on the pitch. The source gives no
half-time score for goalless matches; it stays empty although it could only have been 0-0.

**Kick-off precision** is stored with each schedule: `time`, `time_carried` (the Champions League files
omit the time of a match that starts with the one before), `date` or `unknown`. The files name no
time zone. The one used is recorded per competition with its basis, as an assumption; the date and
time as written are kept next to the computed instant.

**When a fact counts as known** (all `reconstructed`, or `unknown` where there is no usable basis):

| Fact | Known from | Why |
| --- | --- | --- |
| Schedule, teams of a knockout match | Start of the match day | The files have final dates, not the date of the announcement. Late rather than early, so a draw or a postponement never leaks |
| Played result | Kick-off + 3 hours; without a time, 3 hours after the end of the day | An assumption, not a publication time |
| Awarded, cancelled, not reported | Never | The date of the decision is not in the source |
| Correction by the same source | The import that first saw it (`verified`) | We observed it then |

**Versions and disagreements.** Each version names its source revision. The accepted versions come from
one source; the newest accepted one is current. A changed value in a later revision of that source is a
new version and a `correction` issue. Another source never replaces a value: its version is stored as
not accepted, and a difference is a `conflict` issue for a person. A revision that no longer contains a
stored match or team is refused.

Every row comes from exactly one source, so the row's source is also the source of each of its fields.
Combining sources within one row would need provenance per field, and is not done.

`app/canonical/fixtures.py` has the two ways to read: `season_fixtures_as_of` (a moment and a mode) and
`current_season_fixtures` (today's data, never for a forecast of the past).

### Team identity

`app/canonical/openfootball_teams.json` lists the 177 teams and all 202 spellings (a name and its
country code) that the files use, each with its evidence. 200 spellings come from openfootball's own
club list, two were decided by hand:

- `Olympiakos Piraeus` is the club the list calls Olympiacos Piraeus.
- `Paphos FC` appears under one spelling only, so nothing was merged.

AS Monaco has the country code FRA in Ligue 1 and MCO in the Champions League; both are one team. An
import never creates or merges a team by itself: a name that is not in the list stops it.

### The application's matches

`python -m app.canonical.report` compares the database with the manifest and computes, without storing
anything, which existing `matches` have a canonical fixture. A match is linked by competition, season
and the exact names of both teams, or not at all. The saved matches belong to 2026-27 and the import
ends with 2025-26, so none has a fixture yet. Of their 20 teams, 4 have exactly the same name here, 14
differ only by an "FC" or "AFC" and need a reviewed spelling before they can be linked, and 2 (Coventry
City and Hull City) played in none of the imported seasons. football-data.org's identifiers are not stored here,
because its permission to store is `unknown`.

## Imports

`run_import` (`app/canonical/ingestion.py`) is the only way in: a dry run unless told otherwise, one
import at a time (advisory lock), one transaction, refused unless the schema is at the latest
revision. A repeated import changes nothing. A failure leaves the data untouched and records only a
safe description, never the refused values.

Reference data (sources, permissions, competitions, seasons, rules) is written by hand in
`app/canonical/reference.py`. From `backend/`, on the development database only:

```bash
uv run --locked python -m app.db.development inspect
uv run --locked python -m app.canonical.load_reference            # dry run
uv run --locked python -m app.canonical.load_reference --apply
uv run --locked python -m app.canonical.import_openfootball --files <folder>            # dry run
uv run --locked python -m app.canonical.import_openfootball --files <folder> --apply
uv run --locked python -m app.canonical.report
```

The folder keeps the 36 source files. Missing ones are downloaded from GitHub at the pinned revision,
without an account; the checksum decides. All files are one transaction: everything the manifest
promises, or nothing.

The tests use small synthetic files. With `OPENFOOTBALL_FILES=<folder>`, the database tests also run the
complete import on the protected test database.

## Import manifest

`app/canonical/openfootball_manifest.json` fixes what may be imported: 36 files at two pinned
revisions, each with its SHA-256 and the number of teams, matches and scores it must contain. A
test checks that each season's rules produce exactly its file's number of matches.

| Season | Leagues | Champions League | Total | Without a score |
| --- | ---: | ---: | ---: | ---: |
| 2020-21 (warm-up) | 1,826 | 125 | 1,951 | 0 |
| 2021-22 | 1,826 | 125 | 1,951 | 0 |
| 2022-23 | 1,826 | 125 | 1,951 | 0 |
| 2023-24 | 1,752 | 125 | 1,877 | 0 |
| 2024-25 | 1,752 | 189 | 1,941 | 10 |
| 2025-26 | 1,752 | 189 | 1,941 | 1 |
| **Total** | **10,734** | **878** | **11,612** | **11** |

The totals fall and rise with the formats: Ligue 1 went from 20 to 18 teams in 2023-24, and the
Champions League from 125 to 189 matches in 2024-25. The missing scores are ten matches of Serie A's
last round in 2024-25, which the file lacks, and one cancelled Ligue 1 match in 2025-26. They are
stored without a score. Three matches are marked as awarded, which must not be read as results
played on the pitch.

## Uniqueness

A season is unique per competition and start year, a stage per season, a team per country and name.
A fixture is unique
per stage, home team, away team and occurrence, whatever its date (see above). A neutral venue is a
property of the stage and does not change who is listed as home.
