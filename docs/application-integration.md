# From saved matches to canonical data

The application has two records of football:

- the **saved matches** (table `matches`): football-data.org's current season, as version 1 stored it. Every page,
  every prediction and the forecast read it;
- the **canonical data** ([foundation](football-data-foundation.md)): six completed seasons of six competitions, with
  sources, rules and dates.

This document says how they relate, what the application can now ask of the canonical data, and what has to happen
before that data becomes the authority. **No page, endpoint, prediction or forecast uses it yet**, and production
does not have its tables.

## What still depends on the saved matches

| Part | What it reads | Why it cannot move yet |
| --- | --- | --- |
| `GET /api/matches`, `/:id`, `/:id/analysis` | `matches` through the football service | The canonical data ends with 2025-26, the pages show 2026-27 |
| Predictions | `predictions.match_id` is a foreign key to `matches.id`; the lock reads `status` and `kickoff_at` | Every user's prediction hangs on these ids |
| Prediction engine | Rows in the shape of `matches`, one season, statuses such as `FT` and `NS` | Other inputs give other forecasts. That needs an evaluation of its own |
| Head-to-head | The provider's client, else the saved season | The same |
| Synchronisation (off) | Writes `matches`, one provider scope | The provider's rights are open |
| Frontend | The ids, team names, round names and image addresses of the API contract | The contract stays |

## How they are related (`backend/app/historical/identity.py`)

The relation is **computed when asked and never stored**. football-data.org's permission to store is `unknown` in our
register, so none of its identifiers or results may enter the canonical tables, and a second copy of them would have to be
kept in step. The one number needed, the Premier League's, is already in the application's configuration. Computing it for all 380 matches takes a few milliseconds.

### Teams

A team is identified by the provider's id. Its spellings are looked up in `existing_teams.json`, where a person decided
each one, and then among the exact spellings that the canonical sources use in the same country. Nothing is matched by
similarity.

| State | Meaning | Today |
| --- | --- | --- |
| `linked` | It is this one of our teams | 18 |
| `without_team` | Reviewed: the club is in none of the imported seasons | 2: Coventry City, Hull City |
| `not_reviewed` | Nobody has decided | 0 |
| `ambiguous` | Contradicting evidence: two teams for one id, one team for two ids, or a team where the review expected none | 0 |

The evidence for each of the 18: the spelling is a name of that club's reviewed Wikidata item, and of no other English club in
our data. A test checks this against the saved snapshot. 14 of them differ from our name by an "FC" or "AFC".

A club keeps its provider id in every competition, so one known from its league is also known in a cup. A cup alone does not
say which country a club is from, so it links nobody.

### Matches

A match is linked if the application is configured for its competition, the season was imported, both teams are linked, and exactly one fixture has them at home
and away. `authority` then says which record counts: `canonical` for a linked match, `saved_match` for all others.

| State | Today |
| --- | --- |
| `season_not_imported` | 380 |
| `linked`, `team_not_linked`, `no_fixture`, `several_fixtures`, `competition_not_linked`, `provider_not_linked` | 0 |

So **all 380 matches of 2026-27 keep the saved row as their only record**. That is the intended state, not an error: no fixture is
made up for them, and the application works as before. The fictional matches of local development and version 1's old
api-football rows are never linked.

`python -m app.historical.report` prints both lists. It fails if a team needs a person.

## Reading the history (`backend/app/historical/service.py`)

The application creates one `HistoricalData` at startup, next to the football service. It is internal: a test makes sure that no
route, and no service behind one, imports it.

```python
with resources.history.read() as reader:            # one consistent, read-only view
    reader.standings("serie-a", 2022)                # as known today
    reader.before(cutoff, QueryMode.RECONSTRUCTED)   # only what was known before a moment
    reader.before_saved_match(match_id, QueryMode.RECONSTRUCTED)
```

| Question | Answer | Meaning |
| --- | --- | --- |
| `seasons`, `teams`, `fixtures` | Competitions and seasons, teams with every spelling, matches with scores and conditions | As known today |
| `standings`, `ties` | Tables and knockout ties with the season's own rules | As known today |
| `managers`, `grounds` | For every match, with the certainty of each answer | At each kick-off, in the mode given |
| `quality`, `sources` | Completeness, exclusions, licences, revisions and how well the times are known | About our data |
| `before` | [`History`](historical-data-access.md) unchanged: its cutoff, modes, eligibility and reasons | Before a moment |
| `saved_teams`, `saved_match` | The identities above | |
| `before_saved_match` | Earlier matches, managers and meetings of both teams of a saved match, with or without a fixture | Before its kick-off |

- **As known today** is for looking at finished seasons. It is never an input for a forecast of them; only `before` is.
- A missing score is `None`, never 0-0. An unknown season is an error, not an empty list.
- For a match of 2026-27, `data_until` gives the last day in the data (30 May 2026). What happened since is not in the history, so
  no form or rest may be computed across that gap.
- The source's permission to display is checked first.
- Without the tables (production today) or without data, `state()` says so and `read()` refuses. The application starts and works
  the same.

## The way from one to the other

Each step is separate and needs its own approval.

1. **Side by side** (done): identities, internal reading, no visible change.
2. **The current season in the canonical data**, from a source whose rights allow it. Coventry City and Hull City then become
   teams through a reviewed import. Two ways are open: football-data.org grants the right to store, or an openly
   licensed source is approved for 2026-27.
3. **Comparison**: every saved match has a fixture, and differences in teams, kick-off, status and score are reported and
   resolved. Nothing changes for users.
4. **Reading**: the match service takes schedule and result from the canonical record of linked matches and from the
   saved row for all others, in the same response shape. The [recorded contract](../backend/tests/EXPRESS_RECORDINGS.md) decides whether
   that holds.
5. **The saved matches become the compatibility layer**: they keep their ids, because predictions and links use them, and take
   their content from the canonical data. The table is not deleted.

Changing what the forecast reads is not part of this. It belongs to the evaluation of forecasts
([roadmap](roadmap.md), Phase 2).

## Possible public endpoints (proposal, not built)

If finished seasons should become visible, they need their own paths. The existing ones promise matches that can be
predicted, so historical matches must not appear there.

| Path | Content |
| --- | --- |
| `GET /api/history/seasons` | Competitions and seasons, with completeness |
| `GET /api/history/:competition/:season/fixtures` | Matches with scores and conditions |
| `GET /api/history/:competition/:season/standings` | Tables, with undecided places marked |
| `GET /api/history/:competition/:season/ties` | Knockout ties |

All read only, without an account, in the usual `{ data, meta }` shape with the sources in `meta`, and 503 where the data is
not installed. Canonical ids would be named `fixtureId`, never `id`, so that nobody takes them for a match id. Managers and grounds would
follow later, because many of their dates are uncertain.

## Before a release

The code runs unchanged on production's present schema (`0001_baseline`), which the contract test also covers. How the tables and the data
can get there, and why that should wait, is in [Releasing Phase 1](phase-1-release.md). Which sources may be shown publicly is a
separate decision.
