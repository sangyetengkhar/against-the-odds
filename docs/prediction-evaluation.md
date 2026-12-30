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

The unit is the difference in log loss on the same match (paired). Matches are not independent, so an ordinary interval
would be too narrow. One interval allows for three reasons:

- **Teams.** All matches that share a team count as related, in every competition and however far apart.
- **Leagues.** All matches of one season of a competition count as related.
- **Weeks.** All matches of a week, in every competition, count as related, and those of the 23 weeks around it
  less and less.

The larger variance of the first two is taken, because most matches that share a team also share a league and a season. The
weeks are added. The limits come from a t distribution with few degrees of freedom, because three seasons contain only about
five separate stretches of 24 weeks.

### How this method was chosen

It is the fourth one. Each was tried on **invented differences without any true effect**, on the real calendar and teams of the
three folds. No outcome is read for that. The fourth was fixed on 30 December 2026, after the baselines and before any rating model had
seen a real match. A 95% interval should be wrong in 5% of the cases:

| What the invented differences share | Ordinary | First plan | Version 1 | Version 2 | **Now** | Now, two chains |
| --- | --- | --- | --- | --- | --- | --- |
| Nothing | 4.4% | 3.5% | 1.7% | 1.0% | 0.2% | 0.0% |
| Nothing, with extreme matches | 5.8% | 4.5% | 2.1% | 1.2% | 0.3% | 0.0% |
| Teams, for a season | 30.5% | 5.5% | 2.1% | 0.9% | 0.2% | 0.1% |
| Teams, for three seasons | 51.7% | 5.4% | 2.5% | 1.7% | 0.5% | 0.1% |
| A league, for a season | 33.9% | 24.9% | 13.0% | 2.5% | 1.1% | 0.2% |
| Weeks, half gone after 2 | 45.0% | 18.5% | 7.3% | 5.2% | 4.0% | 1.1% |
| Weeks, half gone after 4 | 65.9% | 36.2% | 12.4% | 8.4% | **5.6%** | 2.3% |
| Weeks, half gone after 14 | 85.5% | 61.0% | 24.9% | 16.6% | **10.7%** | 5.5% |
| Teams and weeks | 39.1% | 17.1% | 4.2% | 2.4% | 0.9% | 0.1% |
| Teams, weeks and leagues | 43.1% | 19.4% | 5.8% | 3.1% | 1.4% | 0.1% |

2,000 invented sets for each line, so chance moves a rate near 5% by up to 1.0 point and one near 20% by up to 1.8. Repeat it
with `python -m research.simulate intervals` (about a minute; the same seed gives the same table). A single match varies by
0.1, a team by 0.015 to 0.02, a league by 0.005 to 0.01, a week by 0.007 to 0.01.

- **The first plan** refilled each season with random blocks of four weeks (a bootstrap) and had a second interval for teams;
  a difference counted if both excluded zero. Blocks of four weeks treat weeks further apart than that as independent.
  An effect that is still 70% there a week later makes the variance of the mean 5.7 times as large as that of independent weeks,
  and blocks of four catch about half of it. Nor did it allow for how few separate stretches three seasons have.
- **Version 1** (milestone 2.1) had teams and 11 weeks around each. It was published here as wrong in "at most 7%". **That was
  true only for the cases tried then.** Only the two outcome frequencies were compared with it.
- **Version 2** (milestone 2.2) added leagues and 15 weeks around each. Several comparisons shared the 5% equally (Bonferroni).
  The [baselines](baseline-evaluation.md) were decided with it, and those decisions stay as they are.
- **Version 3** is what this page describes: 23 weeks around each, and chains of comparisons instead of equal shares.

### Several comparisons: chains

Dividing 5% by the number of comparisons sounds safe, but it leans on the far ends of the distribution, and with about five separate
stretches of time those ends are the least reliable part. With 15 comparisons, some false acceptance appeared in 16% of the invented
families instead of 2.5%, in the worst case of the table above.

So a family now announces its comparisons as **chains**. The level is divided by the number of *chains*. In a chain, a
comparison counts only if every one before it was accepted. That needs no further correction, because a false acceptance later in
the chain needs a decision there at the full level of the chain, and nothing after a failure counts, however good it
looks. The order is written down before the first run and says what matters most. A family without chains is decided as before.

### How often is the whole procedure wrong?

An interval is one of several rules. `python -m research.simulate acceptance` therefore makes the **complete decision** on
invented forecasts and outcomes: improvement, interval, folds, 2024-25, calibration, Premier League, both other assumptions about
when results are known, chains. A family has 8 comparisons in 2 chains, as the one for [Elo](elo-evaluation.md). No candidate is
really better. How many families accept at least one?

| What the forecasts have wrong in common | Version 2 | **Now** | Error of the mean through weeks, against independent matches |
| --- | --- | --- | --- |
| Nothing, or teams for a season | 0.0% | 0.0% | 0.9 |
| Home advantage of a league, for a season | 0.3% | 0.1% | 1.0 |
| Weeks, half gone after 2 | 0.8% | 0.6% | 1.5 |
| Weeks, half gone after 4 | 2.9% | 2.1% | 2.4 |
| Small effects of weeks, half gone after 14 | 4.4% | 2.4% | 1.8 |
| Weeks, half gone after 14 | 5.2% | **4.2%** | 4.3 |
| All together | 0.4% | 0.2% | 1.3 |
| All together, slow weeks | 5.4% | **2.8%** | 3.0 |

1,600 families for each line (chance: up to 1.1 points near 5%). Only improvements are accepted, so the intended rate is **2.5%**, half of
5%. **It is not guaranteed.** It holds in seven of the nine cases, is about reached in the eighth, and is exceeded in the one where something shared by all
matches lasts for months. More rules hardly help there: almost all of the protection comes from the interval. An effect that lasts
longer still would do more harm. What speaks against the bad cases is the last column: for the real comparisons of the baselines it
was 1.0 to 1.7, and 2.7 once. Every report shows it, so that a slow case would be noticed.

**What is missed?** How often a model that is really better is accepted (400 families, chance up to 5 points):

| True improvement of log loss | As the models assume | Teams change | Weeks, 4 | All, slow weeks |
| --- | --- | --- | --- | --- |
| Two different models: 0.01 | 14% | 3% | 6% | 5% |
| 0.02 | 84% | 60% | 21% | 14% |
| 0.03 | 98% | 92% | 41% | 24% |
| A model with one more part: 0.002 | 4% | 2% | 4% | 6% |
| 0.004 | 56% | 34% | 14% | 8% |

**Small real improvements will often stay unproven**, above all those of a single part or contextual factor. The caution costs that, and it is a
statement about our data, not about football. An effect that lasts for years cannot be seen with three seasons at all.

**With three chains**, as for the [goal models](goal-model-evaluation.md), each interval is at 98.33%. The same simulation then gives 0.0% to 3.4% wrong acceptances in the nine cases (at most 4.2% with two chains), and a little
less power: 77% instead of 84% for a true improvement of 0.02 when errors are as the models assume, 4% instead of 14% for 0.01, 36% instead of 56% for 0.004 by one more part.

The limits are the assumptions: all effects are invented, and nobody knows how real errors are related. No rule was moved because of the
result of a model, and the standards for production below did not change: they keep the interval of version 2 with 16 weeks.

## When a model is accepted

All of these, on the three folds together unless stated:

| Rule | Limit |
| --- | --- |
| Improvement of log loss | at least 0.001 |
| The interval lies above zero | at 95%, stricter with every chain announced (5% divided by their number) |
| Every comparison before it in its chain | was accepted |
| Improves in most folds | 2 of 3 |
| 2024-25 is not worse | by more than 0.002 |
| Calibration | each outcome's mean forecast within 0.02 of its frequency, slope from 0.85 to 1.15; or not further off than the reference |
| Premier League is not worse | by more than 0.002, and its 90% interval stays above -0.01 |
| Still better if every forecast is made at the start of the day, and if results are known only after 24 hours | difference above 0 in both |

- Anything unchecked counts as not passed. If the rules are not met, the simpler reference stays.
- **Every comparison is announced**, also of variants that fail. A family of experiments names its variants and
  its comparisons before it runs (`experiments/<family>.toml`). Others are refused.
- **Exploratory** are also all findings about parts of the matches (`slices.py` lists them, chosen beforehand), with ordinary 95%
  intervals: among so many, some look remarkable by chance.
- **Exploratory** are all results of folds 1 and 2, and every finding about a single competition. **Selection** is a decision
  by these rules: careful, but made on seasons that were looked at repeatedly. **Confirmatory** is only the final test, once.
- "Not accepted" means not shown to be better. It does not mean shown to be useless.

## What a model for production must fulfil

The rule about calibration above compares with a reference. That is enough to go on with research, but a model that is no worse than
a badly calibrated one is still badly calibrated. So the model that is to be released must also fulfil **fixed** standards,
whatever any reference does. They were set on 30 December 2026, before any candidate for production existed:

| | Three folds (5,765 matches) | Premier League, three folds (1,140) | Final test (1,940) |
| --- | --- | --- | --- |
| Mean forecast of each outcome against its frequency | within 0.02, and the 90% interval of the gap within 0.04 | within 0.04 | within 0.035 |
| Calibration slope | 0.9 to 1.1, and its 90% interval within 0.8 to 1.2 | 0.75 to 1.25 | 0.8 to 1.2 |
| Mean gap of ten equal groups from low to high forecasts, for each outcome | at most 0.03 | - | at most 0.045 |

The limits widen with fewer matches, because chance alone then moves the numbers more. The intervals allow for related matches as
in the comparison above, with 16 weeks. How often would a model pass, tried on 400 invented sets each
(`python -m research.simulate calibration`)?

| Forecasts | Three folds | Premier League | Final test |
| --- | --- | --- | --- |
| Right | 99% | 99% | 99% |
| Slightly too bold (slope 0.95) | 92% | 99% | 99% |
| Too bold (slope 0.8) | 0% | 69% | 34% |
| Too cautious (slope 1.25) | 0% | 46% | 22% |
| Home wins too likely by 0.02 | 48% | 92% | 89% |
| Home wins too likely by 0.04 | 0% | 46% | 22% |

A good model hardly ever fails by chance, and the three folds stop a clearly wrong one. **The Premier League alone and the final test
can only stop severe cases**: they have too few matches for more. These sets have independent outcomes; with real, related ones a
good model would fail somewhat more often. All three columns are needed for production, the last one once.

`protocol.py` holds all numbers of this page. Their fingerprint is part of every run, and a test fails if they change unnoticed.

## Running an experiment

```bash
cd backend
uv sync --locked --group research
uv run --locked --group research python -m research.run <family>                       # folds 1 and 2
uv run --locked --group research python -m research.run <family> --confirm             # and 2024-25
uv run --locked --group research python -m research.run <family> --compare --confirm   # what the family announced
uv run --locked --group research python -m research.report <family> --confirm          # tables and charts
uv run --locked --group research python -m research.run <family> --check               # the same forecasts again?
uv run --locked --group research python -m research.ledger                             # everything ever tried
```

The database is only read. Each run writes to `research/ledger.jsonl` before it starts and when it ends, also when it
fails. Every line contains the hash of the line before it, and the committed lines must stay the beginning of the file. A run
records the identity of the data, the rules, the settings, the code (a hash of its files, which survives a squash merge),
the lock file, what was fitted, the versions of Python and the libraries, the kind of system, the result and the hash of all forecasts. The
forecasts themselves stay in `research/output/`, which Git ignores. A run is official only from committed code and
on the expected dataset.

A family may announce a **gate**: what must be seen in the first two seasons before anything of it looks at 2024-25. A family may also be marked as **exploratory**, and then never does. `run.py` refuses `--confirm` in both cases.

**Uses of 2024-25** are counted by kind: *decisions* (announced comparisons), *exploratory* (forecasts and reports to read), *sensitivity* (other
assumptions about when results are known) and *identical repeats*, which show nothing new. The rules changed twice after the season had been used; decisions
made before are not made again under new ones, because that would be another look.

| Module (`backend/research/`) | Purpose |
| --- | --- |
| `protocol.py` | Seasons, limits and the lock |
| `dataset.py` | Reads matches and, separately, outcomes. The only module that uses the database |
| `replay.py` | What was known at each cutoff |
| `models.py` | What a model has to offer, outcome frequencies, one third each |
| `metrics.py`, `compare.py` | How good, and whether better |
| `experiment.py`, `run.py`, `ledger.py` | One experiment, the command, the list of all |
| `form.py`, `original.py`, `registry.py` | The other baselines, and the names of all models |
| `elo.py`, `ratings.py` | [Elo ratings](elo-evaluation.md), and what a report says about them |
| `goals.py`, `scorelines.py`, `average.py`, `goalreport.py` | [Goal models](goal-model-evaluation.md), distributions of scores, the average with Elo |
| `circumstances.py`, `assumed.py`, `context.py`, `contextreport.py` | [Circumstances of a match](context-evaluation.md): what is known, what is only assumed, the correction, its report |
| `slices.py`, `report.py`, `charts.py` | Parts of the matches, tables and charts of a family |
| `calibration.py`, `simulate.py` | The standards for production, and how often our own rules are wrong |

NumPy, SciPy and Matplotlib are in the dependency group `research`, which production does not install. The application never imports
this package. Tests check both, and that the application starts without them. In CI the experiments run on small
fictional seasons only.

## The first model

Outcome frequencies: how often each outcome happened in the fitted seasons, the same forecast for every match or one for
each competition. It knows nothing about the teams. It checks the whole path. ([All baselines and the original
algorithm](baseline-evaluation.md).)

| 2022-23 to 2024-25, 5,765 matches | Log loss | RPS | Brier | Accuracy |
| --- | --- | --- | --- | --- |
| The same for all competitions | 1.0704 | 0.2308 | 0.6475 | 44.1% |
| By competition | 1.0700 | 0.2309 | 0.6474 | 44.1% |

By competition is better by 0.0004 (-0.0019 to +0.0027, with the interval of version 1): **not accepted**, as it should be for so little. The numbers of folds 1
and 2 were calculated again from the tables without this package and agree in all six decimals. These figures say nothing about
the live forecasts, which have not been evaluated here.

With the data of 30 December 2026: reading five seasons takes 0.3 seconds, a replay 0.4, every fact about every match 4,
a complete run about 3 (227 MB of memory).

## Limits

- Six competitions, five seasons. Results of other competitions are missing.
- Times of publication are assumptions, tested with two others.
- Seasons before the final one are looked at many times. Correcting for the number of variants does not undo that.
- The intervals rest on simulations with invented effects, not on knowledge of how real errors are related.
- On 30 December 2026 one database test failed once while it filled its tables: a constraint of the test data was violated. It did not come back in 3 runs of the
  same test, 200 repeats of the same setup and all complete runs since. The cause is unknown and nothing was changed because of it. If it returns, the complete
  output has to be kept.
