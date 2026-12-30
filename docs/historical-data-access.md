# Historical data access

How later forecasts, models and experiments read the [football data foundation](football-data-foundation.md):
what was known before a match, how good that information is, and how to name the exact data that was used.
Nothing here predicts anything, and the live application does not use it. The application's own way in is
`app/historical/` ([From saved matches to canonical data](application-integration.md)).

| Module (`backend/app/canonical/`) | Purpose |
| --- | --- |
| `history.py` | What could be known before a cutoff |
| `eligibility.py` | Which match may be used for what |
| `training.py` | The outcomes themselves, as labels. The only place that gives them |
| `dataset.py` | The identity of the data, the decisions, the policy and the query settings |
| `quality.py` | A reproducible report on completeness, exclusions and gaps |

They read the existing tables through the existing functions. There is no new table, cache or service.

Experiments go through all seasons at once with a faster reader that must give the same answers
([How forecasts are evaluated](prediction-evaluation.md)).

## Asking a question

```python
query = Query(cutoff, QueryMode.RECONSTRUCTED, purpose=Operation.TRAIN)
history = History(connection, query)
match = history.pre_match(fixture_id)
if match.home.rest.value is None:
    print(match.home.rest.reasons)
```

A query has no defaults for the two things that decide its meaning: the **cutoff**, with a time zone, and the
**mode**. The purpose is to derive forecasts or to train, and only sources that allow it are read.

| Question | Content |
| --- | --- |
| `pre_match` | Everything below for one match, for both teams. Refuses a cutoff after its kick-off |
| `team_matches`, `meetings`, `season_matches` | Earlier matches across the six competitions: the scores after 90 minutes, after extra time and of the shoot-out, and each match's conditions |
| `standings`, `points_decisions` | Tables with the points decisions that applied and were public |
| `participation` | Competitions and stages reached, and whether the team is new there |
| `tie` | A knockout tie before this match: leg, aggregate, away goals and whether they count |
| `rest` | Days since the last match, and hours when both kick-offs are exact |
| `manager` | Who was in charge, since when |
| `ground`, `home_ground` | Where the match is, the team's own ground, position and capacity. No distance is computed |

Every answer states:

- `status`: **sufficient**, **partial** (usable, but read the reasons) or **insufficient** (no value at all);
- `reasons`: for example `result_missing`, `disputed`, `no_manager`, `source_not_allowed`;
- `sources`, the weakest kind of time behind it (`availability`), and the `assumptions` it rests on.

Reasons, sources, assumptions and conditions describe our data, and in part what we learned later (a dispute, or
that a score was entered with a later ruling). They are for filtering and for reports, **not inputs for a model**.

## The two modes

**Strict** accepts only facts whose time of publication is verified. **Reconstructed** also accepts documented
assumptions. Unknown times are used by neither, and strict mode never falls back: it answers `insufficient`. When
strict mode has something, a list is at most `partial`, because it cannot know what else there was.

Strict mode is honest but nearly empty today. The only verified times are those of 7 rulings and 12 points
decisions. Everything imported in bulk was first seen by us in December 2026.

> An evaluation in reconstructed mode is an approximation. It is **not proven free of leakage**, and every
> result based on it must say so.

| Fact | Assumed to be known | Weakness |
| --- | --- | --- |
| Result | 3 hours after kick-off | an assumption, not the time of publication |
| Date and kick-off | from the start of the match day | the source has the final date only |
| Season, its rules and teams | on the first day of the season | often public earlier |
| Group members, where the source does not state them | when the matches known so far connect all teams of a group | derived from who plays whom; the draw is earlier |
| Manager or ground, start and end | at the end of the stated day | often announced earlier, and a date may be the contract's |
| Ground of a season | on the first day of the season | confirmed after the season |

## Time

Four times are kept apart: when something **happened** (kick-off), from when it **applies** (the first day of a
spell, a deduction's effective day), when it became **available** (compared with the cutoff), and when **we first
saw it** (the source revision). A correction becomes available when it was seen, never earlier.

- **The cutoff itself is excluded.** A fact counts if it was available *before* it. With the kick-off as the
  cutoff, a match that starts at the same time, or whose result became available at that very moment, stays out.
- Cutoffs without a time zone are refused. All comparisons and returned kick-offs are in UTC.
- If only the day of a match is known, its cutoff cannot be later than the start of that day.
- With a cutoff before the match day, the date is unknown, and so is the rest before the match. Whether
  it had been planned for another day is not in the data.
- An end or a departure that was not public yet is not mentioned. A manager who has left stays in charge in the
  answer until then.

## What a match may be used for

A match has conditions, and a policy says which of them rule out which use. A match without a usable score can
still say when a team played.

| Condition | Label | Past performance | Table | Was played (rest) | Exact kick-off |
| --- | --- | --- | --- | --- | --- |
| Disputed score | no | no | yes, marked | yes | yes |
| Awarded, or confirmed after abandonment | no | no | yes | yes | yes |
| Abandoned, no decision known yet | no | no | no | yes | yes |
| Cancelled | no | no | no | no | yes |
| Result missing although due | no | no | no | no | yes |
| Not played yet | no | no | no | no | yes |
| No date (or a new date not known) | yes | yes | yes | no | no |
| Only the day known, or a time the source gives once for several matches | yes | yes | yes | yes | no |

Managers and grounds:

- a manager is named only when exactly one person is certain. A gap (`no_manager`) means the source has none, not
  that the team had none. Two at once give no name. Without an exact first day there is no tenure;
- a ground needs a date in Wikidata itself. A check against Wikipedia confirms one, but does not replace it
  (`ground_undated`);
- a manager, ground, position or capacity whose only named origin is Wikipedia is left out (`origin_unclear`,
  `position_left_out`, `capacity_left_out`), although Wikidata publishes it as CC0
  ([why](football-data-foundation.md#managers-and-grounds));
- a match known to be elsewhere has no ground. An undated capacity is unknown.

Missing is never zero, false or unchanged. In particular `joined` is unknown, not false, when the season before is not
in the data.

## Labels

`outcome_labels` gives three separate outcomes: after 90 minutes, at the end (extra time and shoot-out
included) and who advanced from the tie. `pre_match` never contains them. 11,605 of 11,612 matches have one
([why](football-data-validation.md#usable-results-11605-of-11612)).

## Naming the data of an experiment

```bash
uv run --locked python -m app.canonical.dataset
```

`dataset_identity` reduces every canonical row to one SHA-256 value, in about a second. Generated row numbers and
import times are left out, so the same sources and decisions give the same identity in any database: a complete
import into the empty test database gave the same one as the development database.

| Part | Covers |
| --- | --- |
| sources | terms, permissions and every pinned source revision with its checksum |
| decisions | rulings, points, evidence for the rules, groups, ground checks, team spellings, open issues |
| facts | everything else |
| schema | the migration revision |

`experiment_record` adds the query version, the mode, the purpose, the rule for the cutoffs and the fingerprint of the
policy, and gives the whole an id. Keep the record with the result. A changed row, permission, decision or rule gives
another id. A changed policy must raise `POLICY_VERSION`, which a test enforces, and a query that
answers differently must raise `QUERY_VERSION`, which is up to the author. The code itself is named by its Git commit.

The dataset of 29 December 2026: `d515a4efcfc0134a8f71013232497dc59b91fe3d7492b2c563a688c56b6d717a`, 43,796 rows, 681
source revisions, policy 2, query version 3. No earlier one was used for an experiment: `ab995235…` still held two scores of
UEFA and six numbers of football-data.org, and `df325be9…` UEFA's letters for the 32 group places of 2023-24.
`app/canonical/expected_dataset.json` holds this identity and the rows of each table: a [release](phase-1-release.md)
loads exactly this, and a test keeps it current.

## Quality report

```bash
uv run --locked python -m app.canonical.quality
```

It reads the development database only, and the same dataset gives the same report: every season's completeness,
matches left out with reasons, coverage of managers and grounds, facts by kind of time, open issues, the largest gaps,
source permissions, and the answers of both modes for ten matches of each season. Results for the dataset above:

| | Matches | Usable |
| --- | --- | --- |
| Label, and past performance | 11,612 | 11,605 (5 rulings, 2 disputed) |
| Table, and rest | 11,612 | 11,612 |
| Exact kick-off | 11,612 | 11,149 (463 Champions League times are given once for several matches) |
| Ground known | 11,612 | 11,460 |
| Ground usable for models | 11,612 | 2,816 |
| Exactly one manager (two per match) | 23,224 | 22,518 |
| Manager usable for models | 23,224 | 21,478 |

Just before kick-off, for 360 matches (two teams each):

| Answer | Strict | Reconstructed: sufficient / partial / insufficient |
| --- | --- | --- |
| Team matches | none | 699 / 4 / 17 |
| Rest | none | 619 / 84 / 17 |
| Manager | none | 653 / 13 / 54 |
| Meetings | none | 279 / 0 / 81 |
| Standings | none | 360 / 0 / 0 |
| Ground | none | 41 / 42 / 277 (partial: without a position) |

## Limits that matter for an evaluation

- **Missing matches.** Domestic cups, the Europa and Conference League, qualifying rounds and friendlies are not in
  the data. Rest is therefore an upper limit, and form covers six competitions.
- **Short history.** It starts with 2020-21. 40 of 177 teams appear in the Champions League only, so their league form
  is unknown. Early matches of 2020-21 have little to look back on: use it as a warm-up season.
- **Gaps are not random.** Missing managers concentrate in a few teams (Augsburg alone has 204 of the 706
  doubtful cases), and usable grounds favour clubs with a well-kept Wikidata page. Dropping such matches would
  bias an evaluation towards large clubs.
- **Final dates only.** Postponements and the time of their announcement are unknown.
- **Appointment dates** may be the announcement, the contract or the first day. Few caretakers are marked as such.
- **Quality flags are today's.** An open dispute marks the match in answers for earlier cutoffs too. This can only
  take a value away, never add one.
- **Silent corrections** the sources made before our import cannot be seen.

## How leakage is tested

`backend/tests/test_historical_access.py` checks the exact boundary (a microsecond either way), simultaneous matches,
changes of manager and ground, points decisions, both legs of a tie, rulings, corrections, gaps and permissions.
With the complete import, everything available at or after eight moments is changed or removed, and
all answers for matches starting at or before each moment must stay identical, while later answers must change.
The tests were also run against deliberately broken versions (a cutoff that includes its own moment, one an hour
late, and today's tables instead of those of the time): each one failed them.

For speed, on the development machine: about 30 ms for `pre_match` (median; 95% within 45 ms), 16 ms for a season's
tables and 0.5 s for the labels of all 36 seasons.
