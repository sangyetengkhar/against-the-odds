# How forecasts are evaluated

The rules for every experiment with a forecast model, written down before the first one. They apply to
`backend/research/`, which runs offline on a development machine. The live application does not use it, and its
forecasts have not changed.

> Every result obtained this way is **reconstructed**. When a result or a schedule became known is partly an assumption
> ([which ones](historical-data-access.md#the-two-modes)). An evaluation is not proven free of leakage and must
> never be presented as if it were.

## The question

A model gives probabilities for a home win, a draw and an away win **after 90 minutes**, using only what was
known before the match. Which model gives the better probabilities for matches it has not seen?

## Seasons

| Fold | Parameters fitted on | Scored | Matches |
| --- | --- | --- | --- |
| Warm-up | nothing | never | (2020-21) |
| 1 | 2021-22 | 2022-23 | 1,951 |
| 2 | 2021-22 and 2022-23 | 2023-24 | 1,877 |
| 3, confirming | 2021-22 to 2023-24 | 2024-25 | 1,937 |
| **Final test, locked** | 2021-22 to 2024-25 | 2025-26 | 1,940 |

- 2020-21 only builds up what a model knows about the teams. Most of it was played without spectators, so nothing
  lasting is fitted on it.
- Folds 1 and 2 are for exploring. Fold 3 is run (`--confirm`) only when a milestone decides: every look at a season
  makes it less independent. All looks are in the ledger.
- Every model is scored on the same matches: all that the [data policy](historical-data-access.md#what-a-match-may-be-used-for)
  allows as labels. A model that leaves one out is refused.

**Fitting and learning are different things.** *Fitting* chooses lasting parameters from the outcomes of the seasons in the
second column. *Learning* is what any forecaster does during a season: it takes note of a result once that is known,
for example by changing a team's rating. Learning goes on through the scored season, also through the final one. It never
changes parameters, settings or the choice of a model.

## The locked season

The outcomes of 2025-26 may not influence features, preprocessing, settings, calibration or the choice of a model.
Everything that leads to results asks `protocol.require_readable` first: reading matches, reading outcomes, forecasting,
scoring and comparing. The ledger refuses that season as well. It opens only with all three of these:

1. a freeze file that names the final model, committed as it is;
2. the SHA-256 of exactly that file in `APPROVED_FREEZES`, a list in the code that is **empty** today and may only be
   extended after the owner's approval in milestone 2.7;
3. a command that names the file. None exists yet.

No option, experiment file or other setting reaches it. Tests try each of these ways and check that only `dataset.py`
opens the database. This prevents mistakes. It does not stop somebody who changes the code on purpose, but
a review would show that.

One limit: 2025-26 is in the database, and the reports of Phase 1 counted its matches and checked its tables. Nobody has
evaluated a forecast on it. It is untouched by models, not unseen.

## What is known when

`replay.py` goes through all matches once, in the order in which facts became known.

- The cutoff is the kick-off, and what became known at that very moment is excluded. Matches with the same cutoff
  are forecast together, before any of their results.
- The Champions League files give one time for several matches of an evening. For those only the day is certain, so they are
  forecast as the day starts, and their results count 3 hours after its end.
- A result is learned once, with the score of the day. A ruling months later does not take it back.
- Unknown is never zero or false: no result is not 0-0, a gap in the managers is not "no manager", and who joined a
  league is unknown if the season before is missing.
- **Rest is the time since the last recorded match.** National cups, the Europa and Conference League, friendlies and
  national teams are not in the data, so it is an **upper bound** of the real rest.
- Group letters are not in the data. The groups of 2023-24 follow from who played whom, once those matches are known.

`app/canonical/history.py` stays the reference. For every one of the 9,671 matches from 2020-21 to 2024-25, the replay gave
the same answers about past matches, meetings, participation, managers and rest, in both modes (30 December
2026). A sample of this comparison is a test, as is changing everything that became known later and
finding every earlier forecast input unchanged. 2025-26 was left out of the comparison and is checked when it is opened.

**Two things we only learned later can still be seen in the facts.** Two Champions League matches of 2025 have a disputed score. The
replay leaves them out as evidence, although nobody would have in 2025. The conditions of past matches name such cases,
so a model may use them to leave a match out, never as an input.

## Metrics

| Metric | Use |
| --- | --- |
| **Log loss** (natural logarithm, mean per match) | **Decides.** One third for each outcome gives 1.0986. Lower is better |
| Ranked probability score, Brier score (sum over the outcomes) | Second opinion |
| Mean forecast against frequency of each outcome; calibration slope; groups from low to high forecasts | Calibration. A slope below 1 means too bold, above 1 too cautious |
| Accuracy, precision and recall for each outcome | To explain, never to choose |

All of them are also given by season and competition. Those parts are small and always shown with their number of
matches. An accuracy above 55% is unusual for football. It is not proof of a mistake, but it is a reason to repeat the leakage
checks before believing it, and the command says so.

## Comparing two models

The unit is the difference in log loss on the same match. Matches are not independent, so an ordinary interval would be too
narrow. One interval allows for both reasons:

- **Teams.** All matches that share a team count as related, in every competition and however far apart.
- **Weeks.** All matches of a week, in every competition, count as related, and those of the 11 weeks around it
  less and less.

Both variances are added, and the limits come from a t distribution with few degrees of freedom, because three
seasons contain only about nine separate stretches of 12 weeks.

This replaced the first plan, a bootstrap of blocks of weeks beside a second interval for teams. Both had been tried
on invented differences without any true effect, on the real calendar. A 95% interval should be wrong in about 5% of the cases:

| What the invented differences share | Ordinary interval | First plan | Chosen interval |
| --- | --- | --- | --- |
| Nothing | 2% | 1% | 1% |
| Teams, for a season | 32% | 8% | 2% |
| Weeks, lasting for weeks | 51% | 21% | 7% |
| Both | 47% | 21% | 3% |

(300 repetitions for the first two columns, 400 for the last.) The price is width. If single differences vary by 0.1, the
interval reaches from ±0.003 to ±0.006. **Small real improvements will often stay unproven**, above all those of a single
contextual factor. That is a statement about our data, not about football. An effect that lasts for years cannot
be seen with three seasons at all.

## When a model is accepted

All of these, on the three folds together unless stated:

| Rule | Limit |
| --- | --- |
| Improvement of log loss | at least 0.001 |
| The interval lies above zero | at 95%, stricter with every variant tried (Bonferroni) |
| Improves in most folds | 2 of 3 |
| 2024-25 is not worse | by more than 0.002 |
| Calibration | each outcome's mean forecast within 0.02 of its frequency, slope from 0.85 to 1.15; or not further off than the reference |
| Premier League is not worse | by more than 0.002, and its 90% interval stays above -0.01 |
| Still better if every forecast is made at the start of the day, and if results are known only after 24 hours | difference above 0 in both |

- Anything unchecked counts as not passed. If the rules are not met, the simpler reference stays.
- **Every variant counts**, also those that failed or were removed. A family of experiments names its variants before it
  runs (`experiments/<family>.toml`).
- **Exploratory** are all results of folds 1 and 2, and every finding about a single competition. **Selection** is a decision
  by these rules: careful, but made on seasons that were looked at repeatedly. **Confirmatory** is only the final test, once.
- "Not accepted" means not shown to be better. It does not mean shown to be useless.

`protocol.py` holds these numbers. Their fingerprint is part of every run, and a test fails if they change unnoticed.

## Running an experiment

```bash
cd backend
uv sync --locked --group research
uv run --locked --group research python -m research.run <family>                       # folds 1 and 2
uv run --locked --group research python -m research.run <family> --confirm             # and 2024-25
uv run --locked --group research python -m research.run <family> <variant> --compare --confirm
uv run --locked --group research python -m research.run <family> --check               # the same forecasts again?
uv run --locked --group research python -m research.ledger                             # everything ever tried
```

The database is only read. Each run writes to `research/ledger.jsonl` before it starts and when it ends, also when it
fails. Every line contains the hash of the line before it, and the committed lines must stay the beginning of the file. A run
records the identity of the data, the rules, the settings, the code (a hash of its files, which survives a squash merge),
the lock file, the versions of Python and the libraries, the kind of system, the result and the hash of all forecasts. The
forecasts themselves stay in `research/output/`, which Git ignores. A run is official only from committed code and
on the expected dataset.

| Module (`backend/research/`) | Purpose |
| --- | --- |
| `protocol.py` | Seasons, limits and the lock |
| `dataset.py` | Reads matches and, separately, outcomes. The only module that uses the database |
| `replay.py` | What was known at each cutoff |
| `models.py` | What a model has to offer, and outcome frequencies |
| `metrics.py`, `compare.py` | How good, and whether better |
| `experiment.py`, `run.py`, `ledger.py` | One experiment, the command, the list of all |

NumPy and SciPy are in the dependency group `research`, which production does not install. The application never imports
this package. Tests check both, and that the application starts without them. In CI the experiments run on small
fictional seasons only.

## The first model

Outcome frequencies: how often each outcome happened in the fitted seasons, the same forecast for every match or one for
each competition. It knows nothing about the teams. It checks the whole path and is the mark that every model must beat.

| 2022-23 to 2024-25, 5,765 matches | Log loss | RPS | Brier | Accuracy |
| --- | --- | --- | --- | --- |
| The same for all competitions | 1.0704 | 0.2308 | 0.6475 | 44.1% |
| By competition | 1.0700 | 0.2309 | 0.6474 | 44.1% |

By competition is better by 0.0004 (-0.0019 to +0.0027): **not accepted**, as it should be for so little. The numbers of folds 1
and 2 were calculated again from the tables without this package and agree in all six decimals. These figures say nothing about
the live forecasts, which have not been evaluated here.

With the data of 30 December 2026: reading five seasons takes 0.3 seconds, a replay 0.4, every fact about every match 4,
a complete run about 3 (227 MB of memory).

## Limits

- Six competitions, five seasons. Results of other competitions are missing.
- Times of publication are assumptions, tested with two others.
- Seasons before the final one are looked at many times. Correcting for the number of variants does not undo that.
- The intervals rest on simulations with invented effects, not on knowledge of how real errors are related.
