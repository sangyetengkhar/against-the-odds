# Football data foundation

The design of the project's own football data (Phase 1): several competitions and seasons, from
several sources, kept so that a forecast for a past match can only use what was known before it.
It was built in milestones ([summary](phase-1-summary.md)). **The live application does not use any of it yet**, and it
exists only on local databases.

| Milestone | Content | State |
| --- | --- | --- |
| 1 | Sources and permissions, competitions, seasons and their rules, team identity, participation, safe imports | exists |
| 2 | Fixtures and results for the six competitions from openfootball, corrections, data issues, a check against the existing matches | exists |
| 3 | Standings, two-legged ties, points deductions, rules checked against official regulations, results checked against independent sources ([results](football-data-validation.md)) | exists |
| 4 | Managers and grounds from Wikidata, with their history, positions and what was known when | exists |
| 5 | One way to ask what was known before a match, rules for what may be used, dataset identity, quality report ([historical data access](historical-data-access.md)) | exists |
| 6 | The application's saved matches related to this data, and an internal way to read it ([application integration](application-integration.md)) | exists |
| 7 | One safe load into production, rehearsed, and how to go back ([release](phase-1-release.md)) | exists, not used: the release is put off until Phase 2 |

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
| `competitions`, `competition_external_ids` | The six competitions and their names in openfootball |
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
| `stage_groups` | Unused and empty. Groups that the source does not state follow from who plays whom (`standings.derived_groups`) |
| `fixture_events` | Planned kick-off, kick-off, abandonment, resumption and end, for matches where one time hides a difference. Empty: no usable source yet |
| `managers`, `manager_external_ids` | People who were in charge of a team, and their Wikidata items |
| `appointments`, `appointment_versions` | One spell of one manager at one team, and every statement and version of its dates and role |
| `venues`, `venue_external_ids`, `venue_details` | Grounds, their Wikidata items, position and opening date |
| `venue_names`, `venue_capacities` | Names and capacities, with the dates the source gives them |
| `team_venues`, `team_venue_versions` | Which ground was a team's home, or its temporary home, and when |
| `home_ground_checks` | For every team and season: does a second publication confirm the ground? |
| `fixture_venues` | The ground of a single match, where it is not the home team's (the finals) |

Revision `0002_canonical_foundation` adds the first seven rows, `0003_historical_fixtures` the next
five, `0004_standings` three, `0005_match_events` one and `0006_managers_venues` the rest. `0007_statement_origin` adds
columns only: where Wikidata says that a position, opening date, name, capacity or single match's ground comes from.
Tables, ties and aggregate scores are computed, never stored.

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
| `official` | Read in the organiser's regulations or decision; the edition and the day are stored | 272 |
| `secondary` | Likely from the neighbouring editions, with a note | 20 |
| `assumed` | No text says so; the assumption is written down | 16 |

Only `official` may be called verified. A computed table names its rules that are not
(`unconfirmed_rules`). `app/canonical/regulations.py` lists every document. What is not official:

- **Champions League groups, 2020-21 to 2023-24 :** the regulations only rank a
  finished group. Before that, the table here uses the same criteria (assumed).
- **La Liga and Serie A:** the regulations only rank a finished season. Before that, head-to-head waits here
  until the clubs have met twice (assumed, in every season).
- **La Liga 2020-21, Ligue 1 2022-23 and Champions League 2020-21:** those editions were not found or could not be
  read. The rules are those of the neighbouring editions, and the matches played fit them. Ligue 1's four
  relegation places and the Champions League's away goals rule are official.

Serie A's format, points and relegation places come from the federation's standing rules (NOIF, articles 49 and
51), read in the versions of 2019 and 2024, not in one text per season.

**No rule rests on Wikipedia.** Each stage keeps the address of its season page there (`reference_url`), because
the rules were compared with it.

Reading the regulations corrected rules first taken from Wikipedia: Ligue 1's tie-breakers in 2020-21 and from 2025-26,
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
| Wikidata (CC0) | yes | yes | yes | yes | yes | Managers, grounds |
| OpenLigaDB (ODbL) | yes | yes, separately | no | no | no | Checking other sources only |
| Wikipedia (CC BY-SA) | read by hand | no | no | no | no | Checking other sources; only the page and the outcome are kept |
| UEFA.com (its own terms) | read by hand | no | not decided | no | no | Two match reports are linked, without their scores, because they contradict two results ([validation](football-data-validation.md#open-discrepancies)) |
| football-data.org | yes | unknown | unknown | unknown | unknown | Blocked for this data until the provider answers: not even its numbers for the competitions are kept |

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

Facts that can change (schedules, results, points decisions, managers, grounds) are stored
as versions, so a correction adds a version instead of rewriting what was known earlier. The same two
modes apply to all of them.

Models and experiments ask through `app/canonical/history.py`: see [historical data access](historical-data-access.md).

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

The saved `matches` belong to 2026-27 and the import ends with 2025-26, so none has a fixture here. Which of our teams they mean,
and how the application moves from one record to the other, is described in
[From saved matches to canonical data](application-integration.md). football-data.org's identifiers are not stored here, because its
permission to store is `unknown`.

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
groups of 2023-24 as drawn, and links to 2 match reports of UEFA that contradict the source, without their
scores. Our own fixtures give the same eight groups; only their letters come from the draw. The points decisions
agree with the final tables of all 30 league seasons. For rulings there is no complete list to compare with.

### Limits for backtesting

Backtests on this history are **reconstructed, not proven free of leakage**. Result times are assumed
(kick-off + 3 hours), kick-off dates are the final ones, and a silent correction made by the source
before our import cannot be seen. Strict mode, which accepts only verified times, returns nothing here.

## Managers and grounds

Both come from [Wikidata](https://www.wikidata.org) (CC0), from one snapshot file with a pinned checksum.
Every row names the item and the item's revision. Wikidata states a link twice, on the club's page and on
the person's or the ground's page, and the two can differ: both statements are stored, one is accepted.

**Dates.** A date is stored as the days it can mean, so "2021" is 1 January to 31 December. Missing
dates stay missing. Wikidata does not say whether a start is the announcement, the contract or the first day
of work: `start_basis` is `not_stated` for every appointment, and `announced_on` is empty because no source
gave one. Between seasons many dates are contract dates (30 June, 1 July).

**When a spell counts as known** (all `reconstructed`): a start or an end from the end of the last day it can
mean. An end that was not known yet is not shown. A spell without a start is `unknown` and never used for the
past. What a later snapshot says about days before the previous one is a correction: it counts only from
when it was seen, and no earlier answer changes.

**Who was in charge** (`app/canonical/managers.py`) has four answers: `one`, `several` (statements overlap),
`uncertain`, or `none`. Only `one` names a manager to rely on, and `none` means that the data has a gap, not
that the team had nobody. The role is `caretaker` or `interim` only if the source says so; `not_stated`
does not mean permanent. An unfinished spell stops counting when somebody else starts. `tenure` gives the days
in charge only if the first day is known exactly.

**Where a match was played** (`app/canonical/venues.py`), in this order:

| Basis | Meaning |
| --- | --- |
| `match` | The match's own item names the ground (finals; marked neutral) |
| `moved` | A second publication places this match elsewhere: unknown here, with a `venue_unknown` issue |
| `dated` | Wikidata dates the team's stay at the ground |
| `season_check` | Wikidata links the ground, without dates that settle the season, and the season's Wikipedia article confirms it |
| `unknown` | Nothing usable, or that article names another ground |

Most of Wikidata's links between a club and its ground have no dates, and a current ground must not become a
historical one. So each of the 782 team-seasons was compared with its English Wikipedia article. Wikipedia's
licence (CC BY-SA) requires sharing alike, so nothing is copied from it: it confirms a ground or shows that ours
is wrong, and then the right one stays open.

**What a model may use.** Being confirmed by Wikipedia neither qualifies nor disqualifies a statement. Every ground
and manager is Wikidata's, and five questions are answered separately:

| Question | Answered by | Result |
| --- | --- | --- |
| Does the source's licence allow the use? | `source_permissions` | Wikidata: yes. Wikipedia: no, and no value here is Wikipedia's |
| Where does the statement itself come from? | `evidence` | A reference or no origin named: used. Only Wikipedia named: left out |
| Is it right? | the season's check, open issues | Contradicted seasons and moved matches have no ground at all |
| Did it hold at the time? | Wikidata's own dates | An undated link is left out, also when a check confirms it |
| Was it known by then? | `available_at` | As for every other fact ([modes](historical-data-access.md)) |

Two of these need an explanation:

- *Undated links.* The check says that a club played at a ground in a season. If Wikidata has no date, that season
  is known from Wikipedia alone, so using it would bring in a value of Wikipedia's. If Wikidata has a start and no end,
  the check only confirms what Wikidata already says.
- *Origin.* Wikidata's CC0 covers what its editors were free to give away. Whether that holds for facts taken from a
  Wikipedia edition, one by one or as a collection, is not settled here. Those statements stay in the database, marked,
  and feed no model until it is.

`app/canonical/eligibility.py` holds these rules, and the [counts](football-data-validation.md#usable-managers-and-grounds)
are part of the quality report.

**What a person decided** is in `app/canonical/wikidata_review.json`, each with its reason: the item and the
grounds of all 177 teams, coaches that only their own page links with a club (9 accepted, all
others left out, because such pages also list assistants and are often never closed), and 3 wrong statements.
People and grounds are never merged by name.

**Later use.** Tenure, a new manager's first matches, travel distance (positions) and changes of ground can be
computed from this. Capacities are too weak for a model: most have no date
([check](football-data-validation.md#managers-and-grounds)). Grounds for a model are limited to 2,816 matches, and
their positions to about half of those.

## Imports

`run_import` (`app/canonical/ingestion.py`) is the only way in: a dry run unless told otherwise, one
import at a time (advisory lock), one transaction, refused unless the schema is at the latest
revision. A repeated import changes nothing. A failure leaves the data untouched and records only a
safe description, never the refused values.

Reference data (sources, permissions, competitions, seasons, rules) is written by hand in
`app/canonical/reference.py`. From `backend/`, on the development database only (production has
[one command for everything](phase-1-release.md#how-the-data-gets-there)):

```bash
uv run --locked python -m app.db.development inspect
uv run --locked python -m app.canonical.load_reference            # dry run
uv run --locked python -m app.canonical.load_reference --apply
uv run --locked python -m app.canonical.import_openfootball --files <folder>            # dry run
uv run --locked python -m app.canonical.import_openfootball --files <folder> --apply
uv run --locked python -m app.canonical.load_decisions --apply    # after the import
uv run --locked python -m app.canonical.import_wikidata --snapshot <file> --apply    # without --apply: dry run
uv run --locked python -m app.canonical.report
uv run --locked python -m app.canonical.coverage                  # managers and grounds, and the gaps
uv run --locked python -m app.canonical.quality                   # what is usable for forecasts
uv run --locked python -m app.canonical.dataset                   # the identity of the data
```

The folder keeps the 36 source files and the supplement. Missing ones are downloaded from GitHub at the pinned revision,
without an account; the checksum decides. All files are one transaction: everything the manifest
promises, or nothing.

`python -m app.canonical.fetch_wikidata --to <new file>` downloads a new Wikidata snapshot in about ten
minutes, within Wikimedia's request limit for unidentified clients. It is imported only after its checksum
and the review list are updated. A statement that has disappeared stops the import until a person decides.

The tests use small synthetic files. With `OPENFOOTBALL_FILES=<folder>` and `WIKIDATA_SNAPSHOT=<file>`, the
database tests also run the complete imports on the protected test database.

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
