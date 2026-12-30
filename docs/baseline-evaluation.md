# Baselines and the original algorithm

What does a new forecast model have to beat, and how good is the algorithm that the application uses today? Seven models under the
[rules for every experiment](prediction-evaluation.md) (version 2 at the time): 5,765 matches of six competitions from 2022-23 to 2024-25, fitted only on
earlier seasons. 2025-26 stays locked.

> Every number here is **reconstructed**: when a result became known is partly an assumption. It is not proven free of leakage.
> Nothing here changes the live application.

## What was decided beforehand

This section and the code were committed before the first run.

| Model | Specification | Fitted |
| --- | --- | --- |
| One third each | The same for every match | nothing |
| **Outcome frequencies** (reference) | How often each outcome happened, for all competitions together | 3 counts |
| Frequencies by competition | The same for each competition | 3 counts for each |
| Recent form | Points per match over the last 5 matches in the data, in any competition, home minus away; five groups with fixed limits (-1.3, -0.5, 0.5, 1.3); the forecast is the frequency in the group. Fewer than 3 matches: the overall frequencies | 3 counts for each group |
| Original, without meetings | The application's engine, unchanged, without head-to-head | nothing |
| Original, with meetings | The same with earlier meetings in the data | nothing |
| Original, calibrated | The line above, then p -> p^slope times a factor for home wins and one for draws | 3 numbers |

**Always naming the home team** is shown as well, for accuracy only. It has no probabilities, so it is not a forecast in the sense of
these rules and has no log loss.

- **Calibration in order of time.** The three numbers for a fold are fitted on the engine's forecasts for the seasons before it. Those
  are real forecasts of matches it had not seen, because the engine has no fitted parameters. For fold 1 that is one season (1,951
  matches). With fewer than 500 the forecasts would stay as they are and be marked. No second method was tried.
- **Nothing was searched.** The window, the minimum and the limits of recent form were set once.
- **Nine comparisons:** each model with the reference, and three more: does head-to-head help, does calibration help, and is the
  calibrated algorithm better than form alone? Each interval is therefore at 99.44%.
- **The reference for the next milestone** is the accepted model with the lowest log loss, or a simpler one if the difference between
  the two is not proven.
- **Everything about parts of the matches is exploratory**: competitions, seasons, the start of a season, promoted and new teams, stages of
  the Champions League, numbers of meetings.

### The original algorithm in the past

`research/original.py` asks `app/prediction/engine.py` as the application does and changes nothing in it: no weight, no rounding, no
rule for missing data. What it is given differs on purpose:

| | Live application | Here |
| --- | --- | --- |
| Matches of the season | All that have finished and kicked off earlier | The same, by when the result was known; no awarded, disputed or abandoned ones |
| Score of cup matches | As the provider gives it, extra time included | After 90 minutes |
| Head-to-head | What the provider returns, also old meetings; while synchronisation is off, only those of the season | Meetings since 2020-21 in the six competitions |
| Competitions | Premier League | All six, each season of a competition by itself |
| Probabilities | Whole percentages | Before rounding |

The values before rounding are worked out from the engine's own answer, and each forecast is rounded again and must give that answer. For
all 45 recorded answers of the first version of the engine they equal the values inside it. And for all **9,671 matches** of 2020-21 to
2024-25 the forecasts equal those of the engine when it is given the whole season with exact kick-off times, as the application does
it. In 4,984 of them another match had kicked off without a known result; its later score was left out of the comparison by hand.

An independent calculation (plain SQL and plain Python, folds 1 and 2) gives the same metrics for all seven models, and the same inputs of
the engine in 3,559 of 3,566 league matches. The other 7 are pairings with a match of 2020 that was decided by a ruling, which the two
methods leave out differently.

## Results

5,765 matches: 44.1% home wins, 24.7% draws, 31.2% away wins. Lower is better for the three scores.

| Model | Log loss | Brier | RPS | Accuracy | Calibration slope |
| --- | --- | --- | --- | --- | --- |
| One third each | 1.0986 | 0.6667 | 0.2367 | 33.3% | - |
| Outcome frequencies (reference) | 1.0704 | 0.6475 | 0.2308 | 44.1% | - |
| Frequencies by competition | 1.0700 | 0.6474 | 0.2309 | 44.1% | 0.48 |
| Recent form | 1.0377 | 0.6236 | 0.2188 | 48.3% | 1.08 |
| Original, without meetings | 1.0469 | 0.6276 | 0.2209 | 50.4% | 1.17 |
| Original, with meetings | 1.0326 | 0.6189 | 0.2167 | 51.5% | 1.85 |
| Original, calibrated | **1.0233** | **0.6099** | **0.2119** | **51.6%** | 1.09 |
| *Always home (accuracy only)* | - | - | - | *44.1%* | - |

A slope of 1 is right, below 1 is too bold, above 1 too cautious. The slope of plain frequencies says little, because their
forecasts hardly differ from each other.

![Improvement of each model over outcome frequencies, with intervals](charts/improvement.svg)

### The nine comparisons

These, and only these, were announced beforehand. The improvement is in log loss per match; its interval is at 99.44%.

| Model | Against | Improvement | Interval | Better in | Decision |
| --- | --- | --- | --- | --- | --- |
| One third each | frequencies | -0.0282 | -0.0446 to -0.0119 | 0 of 3 seasons | not accepted: proven worse |
| Frequencies by competition | frequencies | +0.0004 | -0.0040 to +0.0048 | 2 of 3 | not accepted: too small, not proven |
| **Recent form** | frequencies | +0.0326 | +0.0102 to +0.0550 | 3 of 3 | **accepted** |
| Original, without meetings | frequencies | +0.0235 | -0.0126 to +0.0596 | 3 of 3 | not accepted: not proven |
| Original, with meetings | frequencies | +0.0377 | +0.0148 to +0.0607 | 3 of 3 | not accepted: proven better, but its calibration is worse |
| **Original, calibrated** | frequencies | +0.0471 | +0.0089 to +0.0853 | 3 of 3 | **accepted** |
| Original, with meetings | without | +0.0142 | -0.0078 to +0.0362 | 3 of 3 | not accepted: not proven, and its calibration is worse |
| Original, calibrated | with meetings | +0.0094 | -0.0086 to +0.0274 | 3 of 3 | not accepted: not proven |
| Original, calibrated | recent form | +0.0145 | -0.0156 to +0.0445 | 3 of 3 | not accepted: not proven |

"Not proven" does not mean "no difference". The matches cannot decide it at this level.

**Other assumptions about when results were known** (from the start of the day, or a day later) change no improvement by more than
0.0010, and none changes sign.

**Errors of related matches.** By the strictest of the three estimates, the error is 1.2 to 2.6 times what independent matches would
give. It is largest for the original without meetings, because of the first weeks of each season (below).

### Against the standards for production

**No baseline fulfils them**, and none was meant to.

| Model | Three folds | Premier League |
| --- | --- | --- |
| Recent form | fails narrowly: slope 1.08, but its interval (0.90 to 1.26) leaves the limit of 1.2 | passes |
| Original, without meetings | fails: slope interval 0.27 to 2.06, groups off by 0.068 | fails: slope 1.58 |
| Original, with meetings | fails: slope 1.85, home and away wins off by 0.02, groups off by 0.079 | fails: slope 2.27 |
| Original, calibrated | fails: slope interval 0.75 to 1.44, groups off by 0.044 | fails: slope 1.33 |

![Forecast against frequency, for the original algorithm with and without calibration](charts/calibration.svg)

### Outcomes

| Model | | Mean forecast | Frequency | Named | Right when named | Found |
| --- | --- | --- | --- | --- | --- | --- |
| Recent form | home | 43.5% | 44.1% | 3,929 | 50.3% | 77.8% |
| | draw | 25.4% | 24.7% | 0 | - | 0% |
| | away | 31.1% | 31.2% | 1,836 | 44.0% | 44.8% |
| Original, with meetings | home | 41.8% | 44.1% | 4,124 | 51.7% | 83.9% |
| | draw | 24.8% | 24.7% | 2 | 50.0% | 0.1% |
| | away | 33.4% | 31.2% | 1,638 | 51.0% | 46.4% |
| Original, calibrated | home | 44.0% | 44.1% | 4,052 | 52.1% | 83.0% |
| | draw | 25.0% | 24.7% | 48 | 22.9% | 0.8% |
| | away | 31.0% | 31.2% | 1,665 | 51.1% | 47.3% |

### Goals and scores

Only the engine gives a distribution of scores. The comparison is with the frequency of each score in the fitted seasons.

| | Without meetings | With meetings | Frequencies |
| --- | --- | --- | --- |
| Log loss of the exact score | 3.0370 | 3.0166 | 3.0713 |
| Mean absolute error of the total goals | 1.345 | 1.345 | 1.346 * |
| Mean absolute error of the goal difference | 1.374 | 1.350 | 1.428 * |

\* Always the mean of these same matches, which is known only afterwards: slightly too favourable to this column.

The engine says something about who scores more, and nearly nothing about how many goals a match will have. Its mean goals are close:
1.53 and 1.33 forecast, 1.57 and 1.28 scored. The most frequent scores are off by at most one percentage point.

## What is wrong with the original algorithm

Everything from here on is **exploratory**: it explains, it does not prove. The intervals are at 95% and not corrected for the number of
questions. In short, the algorithm knows something about the teams, but with too little confidence, and it is badly wrong when a team
has not played yet.

### 1. The first match of a season: far too many home wins

If a team has no result this season, the engine drops form, attack and defence for both teams, and the home advantage takes their
weight. That happens in 195 matches (3.4%).

![Forecast and frequency of home wins by the number of results known](charts/season-start.svg)

| Results known for the team with fewer | Matches | Home wins | Without meetings | With meetings | Calibrated |
| --- | --- | --- | --- | --- | --- |
| 0 | 195 | 42.1% | **75.3%** | **62.1%** | **71.4%** |
| 1 | 197 | 42.1% | 41.1% | 41.1% | 42.9% |
| 2 | 196 | 39.8% | 40.8% | 40.6% | 42.1% |
| 10 or more | 3,893 | 43.8% | 41.6% | 41.1% | 42.9% |

The log loss of these 195 matches is 1.4283 without and 1.1364 with meetings; one third each gives 1.0986. It is the same in all three
seasons (home wins forecast by the version with meetings: 64%, 60% and 62%; happened: 48%, 39% and 39%). After one result the problem
is gone. These few matches cost the version without meetings 0.012 of log loss per match over all 5,765: a third of the 0.035 that it gains
elsewhere.

### 2. Too cautious everywhere else

With at least one result for both teams (5,570 matches) the slope is 2.5: the differences between the teams should be about two and a half
times as large on the scale of log odds. In the tenth of matches with the highest home forecasts it says 58% and 66% happen; in the
lowest tenth 30%, and 19% happen.

So the two errors point in opposite directions: **too bold at the start, too cautious afterwards**. The overall slope of 1.17 without
meetings looks nearly right only because they cancel out.

### 3. Does simple calibration help?

It improved the log loss by 0.0094, in all three seasons and five of six competitions, but that is **not proven**. The fitted slopes were
1.62, 1.63 and 1.77. One correction for all matches cannot repair both errors: the start of a season gets worse (1.1364 to 1.3541), and
the rest stays too cautious (slope 1.47). In the Champions League it was worse (-0.0229, 437 matches, not proven).

### 4. Home advantage when teams are evenly matched

Evenly matched means: without meetings, the factors add up to little more or less than home advantage alone (within 0.05 of an edge that
goes from -1 to 1), and both teams have at least five results.

| 1,236 matches | Home | Draw | Away | Goals |
| --- | --- | --- | --- | --- |
| Original, with meetings | 41.0% | 25.3% | 33.6% | - |
| Original, without meetings | 41.5% | 25.3% | 33.1% | 1.50 : 1.31 |
| Happened | 45.0% | 25.9% | 29.1% | 1.54 : 1.19 |

Here the home advantage is too **small**, by about 4 percentage points. In these matches the engine is no better than plain
frequencies (+0.0023, -0.0050 to +0.0096).

### 5. Draws

The engine named a draw in 2 of 5,765 matches, and 1,422 ended level. **That does not make its probabilities for draws wrong.** A draw is
hardly ever the single most likely outcome, for any reasonable model: recent form and the frequencies never name one either.

On average its probability of a draw is right: 24.8% against 24.7%. The probabilities say little about *which* matches end level: in ten
groups from low to high, they go from 20% to 29%, and the frequency from 21% to 26-29%. By competition it is too high in the Champions
League (23.1%, happened 18.1%) and too low in the Bundesliga (22.7%, happened 25.4%) and Serie A (26.1%, happened 28.1%).

### 6. Head-to-head

Better by 0.0142, in every season and competition, but **not proven**. And about 70% of that comes from the 195 matches without a result
this season, where the meetings replace part of the excessive home advantage. For all other matches the gain is 0.0045. So it
mostly hides the first error. The meetings here go back only to 2020-21.

### 7. Promoted and new teams

| | Matches | Home wins | With meetings | Calibrated |
| --- | --- | --- | --- | --- |
| Promoted team at home | 683 | 27.7% | 37.1% | 36.3% |
| Promoted team away | 682 | 60.4% | 46.4% | 51.2% |

It clearly **overrates promoted teams**: it knows only results of this season and starts every team as an average one. It still beats
the frequencies there (+0.0622 and +0.0435), which know nothing about teams at all. In matches with a team that is new to the data
(856) nothing stands out.

### 8. Competitions

| | Matches | Frequencies | Recent form | Original, with meetings | Original, calibrated |
| --- | --- | --- | --- | --- | --- |
| Premier League | 1,140 | 1.0635 | 1.0231 | 1.0212 | 1.0067 |
| Bundesliga | 917 | 1.0750 | 1.0501 | 1.0348 | 1.0260 |
| La Liga | 1,140 | 1.0680 | 1.0347 | 1.0407 | 1.0301 |
| Serie A | 1,140 | 1.0868 | 1.0526 | 1.0428 | 1.0267 |
| Ligue 1 | 991 | 1.0720 | 1.0511 | 1.0333 | 1.0242 |
| Champions League | 437 | 1.0380 | 0.9892 | 1.0093 | 1.0322 |

The algorithm was made for the Premier League. With meetings it is ahead of the frequencies everywhere, by 0.027 to 0.044 in the leagues
and 0.029 in the Champions League; the differences between competitions are not proven. In the Champions League recent form scores
better: it also uses league matches, while the engine sees only the few matches of the competition itself. That is one competition
with 437 matches, so it is a hint, not a finding.

### 9. Does it reliably beat frequencies?

**With meetings: yes**, by 0.0377 (0.0148 to 0.0607), though its probabilities are not good enough to be accepted. **Without meetings: not
proven.** Against recent form, which knows only the last five matches of each team, even the calibrated version is not proven better.

## The older figure of 63 out of 140

The README of the university project says the algorithm was right in 63 of 140 matches (45%). That is a **historical figure that cannot be
reproduced**: the forecasts and the state of the data were not kept, and with 140 matches the 95% interval goes from 37% to 53%. It was
one league and part of one season, without head-to-head.

The accuracy here (53.7% in the Premier League with meetings, 52.9% without) comes from other matches, other data and other rules. It is
**not an improvement** of the application: the algorithm is the same.

The Premier League figure was checked for leakage because it looked high (55.4% in the first two folds). An independent calculation with
only results known before each kick-off gives the same forecasts. With 760 matches, chance alone moves such a figure by about 1.8
points. Always naming the home team is right in 45.1% there.

## The reference for the next milestone

**Recent form**, by the rule set beforehand. The calibrated original has the lowest log loss of the two accepted models, but its lead
(+0.0145) is not proven, so the simpler one is the reference.

That is a low bar in one respect: a model can beat recent form and still not be better than the algorithm in use. So an Elo model should
announce two more comparisons before its first run: with **the original with meetings**, which is what the application aims to do, and with
**the original, calibrated**, the best score so far (1.0233).

What the errors above suggest for it: carry strength over from the season before (1, 7), let the data decide how much differences between
teams count (2), and use all competitions together (8). [Elo ratings](elo-evaluation.md) do that.

## Limits

- **Reconstructed**, as said at the top. No price of a bookmaker or other forecast from that time was available for comparison.
- **The season 2024-25 is no longer unseen.** It counts as confirmation for these seven models. Every later model is chosen by people who
  have read this page. The ledger counts how often it was looked at; only 2025-26 is untouched.
- Three seasons are few. The intervals assume that the seasons are typical, and they are only approximately right
  ([how far](prediction-evaluation.md)).
- Meetings before 2020-21 are missing, so head-to-head could be worth a little more in the application.
- The adapter uses scores after 90 minutes and leaves out disputed matches. The live application does not always.
- Two parts of the analysis were added **after** the first look at the results: the start of a season by season, and the slope for each
  number of known results. No model and no comparison was changed after it.

## Repeating it

```bash
cd backend
uv sync --locked --group research
uv run --locked --group research python -m research.run baselines --check --confirm      # the same forecasts again?
uv run --locked --group research python -m research.report baselines --confirm           # tables and charts
```

Each command needs the complete historical data in the development database. The seven models take 1.6 to 21.7 seconds. All forecasts were
calculated again after the last change to the report and were identical. The runs, the comparisons and the hashes of all forecasts are in
[`research/ledger.jsonl`](../backend/research/ledger.jsonl), the settings in
[`research/experiments/baselines.toml`](../backend/research/experiments/baselines.toml). All tables by season, competition and other parts
are written to `research/output/baselines/`, which is not in Git.
