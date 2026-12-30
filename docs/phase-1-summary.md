# Phase 1 in summary

Phase 1 gave the project its own football data: six completed seasons of six competitions, with sources, rights, rules, and
what was known when. It exists on local databases. **The live application does not use it, and production does not have
it** ([why, and how it could get there](phase-1-release.md)).

State: 29 December 2026. The seven milestones of the core are complete, and a release is prepared and rehearsed. The release
itself is put off until Phase 2 has a forecast that uses the data.

## Milestones

| | Content | Details |
| --- | --- | --- |
| 1 | Sources and permissions, competitions, seasons and rules, team identity, safe imports | [foundation](football-data-foundation.md) |
| 2 | 11,612 fixtures and results, corrections, open issues | [foundation](football-data-foundation.md#fixtures-and-results) |
| 3 | Tables, two-legged ties, points deductions, rules checked in official texts, comparison with other sources | [validation](football-data-validation.md) |
| 4 | Managers and grounds with their history | [foundation](football-data-foundation.md#managers-and-grounds) |
| 5 | What was known before a match, what may be used, dataset identity, quality report | [historical data access](historical-data-access.md) |
| 6 | The saved matches related to this data, one internal way to read it | [application integration](application-integration.md) |
| 7 | Release: audit, one safe load, rehearsal, checklist, way back | [release](phase-1-release.md) |

## Design

- **Schema:** revision `0007_statement_origin`; 35 new tables beside `users`, `matches` and `predictions`, which are unchanged.
- **Facts are added, not overwritten.** Each has its source, the exact revision and the time from which it was known.
- **Decisions are files** in the repository: permissions, rules, spellings, rulings, reviewed statements.
- **Tables and ties are computed** with each season's own rules, never stored.
- **Two ways in:** imports for development, one complete load for a release. **One way out:** `app/historical/`, internal
  and read-only.
- No new service, no new dependency.

## The dataset

`d515a4efcfc0134a8f71013232497dc59b91fe3d7492b2c563a688c56b6d717a`: 43,796 rows, schema `0007`, policy 2, query version 3 (since the groups of
2023-24 are derived from the matches; before that `df325be9…`, 43,828 rows).

| | Rows | | Rows |
| --- | ---: | --- | ---: |
| Competitions / seasons / stages | 6 / 36 / 62 | Managers / appointments / statements | 575 / 979 / 1,434 |
| Teams / team-seasons | 177 / 782 | Grounds / team-ground links / statements | 182 / 184 / 358 |
| Fixtures / schedules / results | 11,612 / 11,612 / 11,622 | Names / capacities of grounds | 621 / 211 |
| Rule evidence | 308 | Home ground checks | 782 |
| Points decisions / rulings | 12 / 7 | Source revisions / open issues | 681 / 31 |

| Source | Pinned | May be |
| --- | --- | --- |
| openfootball (CC0) | 36 season files and one supplement, revision and SHA-256 each | stored, shown, used for forecasts and training |
| Wikidata (CC0) | one snapshot of 28 December 2026 (UTC), SHA-256; 641 items with their revision | the same, by our rules for each statement |
| Wikipedia, OpenLigaDB | nothing imported | used to check only |
| UEFA | nothing imported; two match reports linked | read to check only |
| football-data.org | nothing | undecided |

## Quality

| | Of | Usable for models |
| --- | ---: | ---: |
| Results as labels | 11,612 | 11,605 |
| Managers, two per match | 23,224 | 21,478 |
| Grounds | 11,612 | 2,816 |

Every season is complete and agrees with itself. All 30 league tables and 11,118 results equal Wikipedia's.
That is not a complete independent check: both may go back to the same published results
([what was not verified](football-data-validation.md#not-verified)).

**When something was known** decides whether it may enter a forecast of a past match:

- *strict* uses only times that are documented. Almost nothing has one: the rulings and the points decisions. A
  backtest in this mode is not possible;
- *reconstructed* also uses times derived by a stated rule, such as three hours after kick-off for a result.
  A backtest will use this mode, and must say so. It is not proven free of leakage.

### Known gaps

- PSV-Juventus and Inter-Barcelona (2025): the score after 90 minutes is disputed. Both stay open and out of training.
- Spezia-Verona, the deciding match of Serie A 2022-23, is missing. The two clubs share a place.
- Managers: 705 answers without one, Augsburg in every match. Few caretakers are marked. Dates may mean the announcement,
  the contract or the first day.
- Grounds: known for 98.7 % of the matches, usable for 24 %, mostly of large clubs. Capacities are not reliable.
- No domestic cups, no other European competitions, no friendlies: rest is an upper limit.
- 36 of 308 rules were not read in an official text.

No more data on managers and grounds is collected for now. Phase 2 first finds out whether they help.

## The application

- Accounts, predictions, matches, ids, tokens, API, forecasts and pages are as in version 2.0.0. The recorded API contract runs
  on the first schema, the newest one, and the newest one with the data.
- **Still tied to the saved matches of football-data.org:** every page, the predictions' ids and locks, the forecast, and
  head-to-head ([the way from one to the other](application-integration.md#the-way-from-one-to-the-other)).
- 18 of the 20 current teams are known here. Coventry City and Hull City are in none of the six seasons. No match of 2026-27 has
  a fixture here, because that season was not imported.

## Put off

| | Until |
| --- | --- |
| The current season from a source whose rights are clear, and the provider's synchronisation | the provider answers, or an open source is approved |
| Public pages or endpoints for finished seasons | something needs them |
| Players, line-ups, injuries, expected goals | a source is found that allows it; perhaps not without a paid plan |
| Production | the first forecast that uses the data ([recommendation](phase-1-release.md)) |

## Ready for Phase 2?

**For an evaluation: yes.** There are 11,605 labels, a warm-up season, one function that answers what was known before a
match, tests against leakage, and an identity for each experiment.

**With conditions:**

- compare every candidate with today's model on the same matches, and never choose on the season that is reported at the end;
- use reconstructed times and say so;
- managers and grounds are extra factors to be tested, not a base. Leaving out the matches without them would favour large
  clubs;
- today's model reads only the current season of the Premier League. A forecast for 2026-27 that uses history has a gap from 30
  May 2026 until that season is in the data: a rating can bridge it, form and rest cannot.

**For production: ready to be released, and nothing needs it yet.**
