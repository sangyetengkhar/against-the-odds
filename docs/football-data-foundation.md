# Football data foundation

The design of the project's own football data (Phase 1): several competitions and seasons, from
several sources, kept so that a forecast for a past match can only use what was known before it.
It is being built in milestones. **The live application does not use any of it yet**, and it runs only
on local databases.

| Milestone | Content | State |
| --- | --- | --- |
| 1 | Sources and permissions, competitions, seasons and their rules, team identity, participation, safe imports | exists |
| 2 | Fixtures and results for the six competitions from openfootball, corrections, data issues, a check against the existing matches | exists |
| 3 | Standings, two-legged ties, points deductions, rules checked against official regulations, results checked against independent sources ([results](football-data-validation.md)) | exists |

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
| `data_issues` | Missing scores and matches, cancellations, awards, corrections and conflicts, open until resolved, with the decision taken meanwhile |
| `standings_adjustments` | Points taken from a team or given back, with the dates of decision, publication and effect |
| `fixture_rulings` | Decisions that set, confirmed or annulled a match's result, with the score that counted before |
| `stage_groups` | The groups of a season whose source lists its group matches without them |
| `fixture_events` | Planned kick-off, kick-off, abandonment, resumption and end, for matches where one time hides a difference |

Revision `0002_canonical_foundation` adds the first seven rows, `0003_historical_fixtures` the next
five, `0004_standings` three and `0005_match_events` the last one. Tables, ties and aggregate scores are computed, never stored.

### Season rules

Rules are data, per season and stage, so a rule change never becomes a condition in code:

- Table stages: points, the ordered tie-breakers, whether head-to-head counts only after all
  meetings, and the outcome of each position (advances, another competition, relegation play-off,
  relegated). Champions League: eight groups until 2023-24, one 36-team league phase since.
- Knockout stages: one or two legs, the away goals rule (last used in 2020-21), extra time,
  penalties, neutral venue.
- Each stage names the page revision its rules were read from.
- Not stored: which league positions led to European places. That depends on cup winners, so as a
  season rule it would leak later knowledge.

Promotion and relegation are not stored: they are the difference between two seasons' teams
(`app/canonical/participation.py`), and unknown when the earlier season is missing.

### How reliable the rules are

`stage_rule_evidence` records for every rule of every stage how it was checked:

| Status | Meaning | Rules |
| --- | --- | ---: |
| `official` | Read in the organiser's regulations for that season; the edition and the day are stored | 253 |
| `secondary` | Read on another page, or likely from the neighbouring editions, with a note | 51 |
| `assumed` | No text says so; the assumption is written down | 4 |

Only `official` may be called verified. A computed table names its rules that are not
(`unconfirmed_rules`). `app/canonical/regulations.py` lists every document. What is not official:

- **Champions League groups, 2020-21 to 2023-24 (the four assumptions):** the regulations only rank a
  finished group. Before that, the table here uses the same criteria.
- **Serie A:** the tie-breakers are official. The format, points, relegation places and the use of
  head-to-head during the season come from Wikipedia.
- **La Liga:** when head-to-head starts to count, in every season; and 2020-21's format, points and
  relegation places.
- **Ligue 1 2022-23:** that edition was not found. Those before and after have the same tie-breakers.
- **Champions League 2020-21:** the group tie-breakers and the knockout format. The away goals rule,
  also in extra time, is official.

The check corrected rules that Wikipedia had led to: Ligue 1's tie-breakers in 2020-21 and from 2025-26,
the deciding match in La Liga, and that Bundesliga teams are only separated by head-to-head once both
matches are played. The regulations of La Liga leave open whether a table of several level teams starts again
for those still level; here it does not.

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
| UEFA.com (its own terms) | no | two results entered by hand | not decided | no | no | Evidence that two results are wrong ([validation](football-data-validation.md#open-discrepancies)) |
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
awarded score has no half-time score and is never read as played on the pitch.

The source gives no half-time score for goalless matches, and the stored row stays that way. When
fixtures are read, a match that was **played** normally and ended 0-0 gets the half-time score 0-0,
marked `half_time_basis: goalless_match`; a score from the source is marked `stated`. Awarded,
abandoned and cancelled matches never get one.

**Kick-off precision** is stored with each schedule: `time`, `time_carried` (the Champions League files
omit the time of a match that starts with the one before), `date` or `unknown`. The files name no
time zone. The one used is recorded per competition with its basis, as an assumption; the date and
time as written are kept next to the computed instant. That a missing time means "as the match before"
is documented in the format's own guide (openfootball/awesome-football, "Football.TXT Quick Reference").

**When a fact counts as known** (all `reconstructed`, or `unknown` where there is no usable basis):

| Fact | Known from | Why |
| --- | --- | --- |
| Schedule, teams of a knockout match | Start of the match day | The files have final dates, not the date of the announcement. Late rather than early, so a draw or a postponement never leaks |
| Played result | Kick-off + 3 hours; without a time, 3 hours after the end of the day | An assumption, not a publication time |
| Awarded, cancelled, not reported | Never | The date of the decision is not in the source |
| Points decision, ruling | The end of the day it was published (`verified`) | The hour is rarely documented; a match of that day must not see it |
| Correction by the same source | The import that first saw it (`verified`) | We observed it then |

**Versions and disagreements.** Each version names its source revision. The accepted versions come from
one source; the newest accepted one is current. A changed value in a later revision of that source is a
new version and a `correction` issue. Another source never replaces a value: its version is stored as
not accepted, and a difference is a `conflict` issue for a person. A revision that no longer contains a
stored match or team is refused.

A season's own second file (a *supplement*, listed in the manifest) may only supply results the first
one lacks, and must agree with it on every other match. A match with an open conflict is `disputed`
wherever it is read; that says something about our data today, not about what was known then.

**Training.** No model exists yet. `training_results` in `app/canonical/training.py` is the way to get
results for one: it requires the permission to train from every source involved, and leaves out disputed
results, results set or confirmed by a decision, and matches without a result, each with the reason.

Every row comes from exactly one source, so the row's source is also the source of each of its fields.
Combining sources within one row would need provenance per field, and is not done.

`app/canonical/fixtures.py` has the two ways to read: `season_fixtures_as_of` (a moment and a mode) and
`current_season_fixtures` (today's data, never for a forecast of the past).

### Team identity

`app/canonical/openfootball_teams.json` lists the 177 teams and all 202 spellings (a name and its
country code) that the files use, each with its evidence. 200 spellings come from openfootball's own
club list, two were decided by hand:

- `Olympiakos Piraeus` is the club the list calls Olympiacos Piraeus. The same club: Wikidata
  [Q19628](https://www.wikidata.org/wiki/Q19628) has both names, and UEFA describes the Olympiacos of
  2025-26 as the club of the 2020-21 group stage.
- `Paphos FC` is Wikidata's [Q17442894](https://www.wikidata.org/wiki/Q17442894), UEFA's club from Cyprus in
  2025-26. It appears under one spelling only, so nothing was merged.

Both Wikidata identifiers are stored with the date they were reviewed.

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

## Standings and ties

`app/canonical/standings.py` and `ties.py` compute both from the fixtures, rulings and points decisions
known at a moment, with that season's rules. `standings_as_of` and `ties_as_of` take a moment and a mode;
`current_standings` and `current_ties` use today's data and are never for a forecast of the past.

**A table** is `final`, `in_progress`, or `incomplete` when a result that was due is missing, because its
positions may then be wrong. An abandoned match waits for its ruling and is listed separately. Teams that
the rules or the data cannot separate share a position and name the criterion that is missing: fair play
points, coefficients, lots and deciding matches are not in the data. What a position leads to (relegation,
the next round) appears only in a final table.

**Rulings** are dated. Until the decision, a table uses the score that counted then: Union Berlin v Bochum
in December 2024 was 1-1 until 9 January 2025 and 0-2 afterwards. A ruling entered by hand also says what was
public before it (that a match was abandoned, or its score), so its later outcome is never visible earlier.

**A match has up to three outcomes**, kept apart: after 90 minutes, after extra time, and who went through.
A tie says how it was decided: normal time, extra time, away goals or penalties. A first leg never has a
winner, and results that contradict each other are reported as a problem instead of naming one.

**No look into the future** is tested on all 36 seasons: for nine moments, everything that became known
later is removed (rulings are altered) and every table and tie must stay the same.

`decisions.py` holds what was entered by hand, each with its reference: 12 points decisions, 7 rulings, the
groups of 2023-24 from UEFA's draw, and 2 results on which UEFA contradicts the source. The points decisions
agree with the final tables of all 30 league seasons. For rulings there is no complete list to compare with.

### Limits for backtesting

Backtests on this history are **reconstructed, not proven free of leakage**. Result times are assumed
(kick-off + 3 hours), kick-off dates are the final ones, and a silent correction made by the source
before our import cannot be seen. Strict mode, which accepts only verified times, returns nothing here.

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
uv run --locked python -m app.canonical.load_decisions --apply    # after the import
uv run --locked python -m app.canonical.report
```

The folder keeps the 36 source files and the supplement. Missing ones are downloaded from GitHub at the pinned revision,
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
stored without a score, next to what later supplied it: the ten results come from the supplement,
openfootball's own file for that season in its Italian repository (also CC0; it agrees on the other
370 matches), and the cancelled match was given 0-0 by the league. Three matches are marked as awarded,
which must not be read as results played on the pitch.

## Uniqueness

A season is unique per competition and start year, a stage per season, a team per country and name.
A fixture is unique
per stage, home team, away team and occurrence, whatever its date (see above). A neutral venue is a
property of the stage and does not change who is listed as home.
