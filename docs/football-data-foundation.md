# Football data foundation

The design of the project's own football data (Phase 1): several competitions and seasons, from
several sources, kept so that a forecast for a past match can only use what was known before it.
It is being built in milestones. **Milestone 1, the foundation described here as "exists", is
done; the live application does not use any of it yet**, and it runs only on local databases.

| Milestone | Content | State |
| --- | --- | --- |
| 1 | Sources and permissions, competitions, seasons and their rules, team identity, participation, safe imports | exists |
| 2 | Fixtures and results for the six competitions from openfootball, corrections, data issues, links to existing matches | planned |
| 3 | Standings, two-legged ties, points deductions, checks against independent sources | planned |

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

## Tables (revision `0002_canonical_foundation`)

| Table | Holds |
| --- | --- |
| `data_sources`, `source_permissions` | Each source, its licence and origin, and a decision for each of five operations |
| `source_revisions` | The exact file or response a fact came from: location, revision, SHA-256, retrieval time |
| `ingestion_runs` | One row per committed or failed import |
| `competitions`, `competition_external_ids` | The six competitions and their identifiers in each source |
| `seasons`, `stages`, `stage_outcomes` | Each season's phases with that season's own rules, and what each table position leads to |
| `teams`, `team_names`, `team_external_ids` | Our teams, and how each source spells or numbers them |
| `season_teams` | Which teams took part in which season; one row per competition |

### Season rules

Rules are data, per season and stage, so a rule change never becomes a condition in code:

- Table stages: points, the ordered tie-breakers, whether head-to-head counts only after all
  meetings, and the outcome of each position (advances, another competition, relegation play-off,
  relegated). Champions League: eight groups until 2023-24, one 36-team league phase since.
- Knockout stages: one or two legs, the away goals rule (last used in 2020-21), extra time,
  penalties, neutral venue.
- Each stage names the page revision its rules were read from. For the Premier League, the
  Bundesliga until 2023-24 and Ligue 1 in 2020-21, that page does not say whether head-to-head
  waits for both meetings; it is assumed to, as elsewhere.
- Not stored yet: which league positions led to European places (that depends on cup winners,
  so storing it as a season rule would leak later knowledge) and points deductions (dated
  events). Both belong to milestone 3.

Promotion and relegation are not stored: they are the difference between two seasons' teams
(`app/canonical/participation.py`), and unknown when the earlier season is missing.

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

Facts that can change (fixtures, results, standings, deductions, later managers) will be stored as
versions, so a correction adds a version instead of rewriting what was known earlier. The same two
modes apply to all of them.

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
```

## Import manifest

`app/canonical/openfootball_manifest.json` fixes what milestone 2 may import: 36 files at two pinned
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
last round in 2024-25, which the file lacks, and one cancelled Ligue 1 match in 2025-26. They will be
imported without a score. Three matches are marked as awarded, which must not be read as results
played on the pitch.

## Uniqueness

A season is unique per competition and start year, a stage per season, a team per country and name.
For fixtures (milestone 2), the date cannot be part of the identity, because a postponed match is
still the same match. The planned key is stage, home team, away team and an occurrence number: 1
normally, 2 for a replay or a league that meets four times. A neutral venue is a property of the
fixture and does not change who is listed as home.
