# Elo ratings

Do ratings of the teams forecast better than recent form and the application's original algorithm? Five variants of Elo under the
[rules for every experiment](prediction-evaluation.md) (version 3), on the same 5,765 matches as the
[baselines](baseline-evaluation.md). 2025-26 stays locked.

> Every number here is **reconstructed**: when a result became known is partly an assumption. It is not proven free of leakage.
> Nothing here changes the live application.

## What was decided beforehand

This section and the code were committed before any rating model saw a real match.

### The core

Every team has a number. Before a match, the difference between the two, plus a home advantage, gives an **expected score** for the home team:
1 / (1 + 10^(-difference / 400)). A win counts 1, a draw a half. Afterwards the home team gains *speed x (score - expected score)* points and the
other team loses as many. All start at 1500 in 2020-21.

**An expected score is not the probability of a win.** 0.6 can mean 60% wins and no draws, or 45% wins and 30% draws. So a second step turns the
difference into three probabilities, an ordered logistic model: P(home win) = L(s x difference/400 - t), P(away win) = L(-s x difference/400 - t),
the rest is the draw, with L the logistic function. Draws are likeliest between equal teams and always possible. *s* and *t* are fitted.

### The extensions

Each variant contains all parts of the one before it.

| Variant | Adds | Why | Values tried |
| --- | --- | --- | --- |
| `elo` | - | The simplest | Speed 10, 15, 20, 25, 30, 40, 50. Home advantage 20 to 110 in tens |
| `elo-seasons` | Between two seasons a team loses part of its distance to the mean of its league. A team that joins a league starts below those that stayed; a team that returns keeps part of what was known. Teams of other leagues in the Champions League start below those of the five. New teams may move faster in their first 10 matches | The original algorithm was worst at the start of seasons and with promoted teams | Loss 0 to 0.5 in tenths. Promoted 0 to 200 below, in steps of 40. Other leagues 0 to 200, in steps of 50. Speed of new teams x1, 1.5, 2 |
| `elo-margin` | A clear win counts more: x (1 + m ln(goals)), no more than for 5 goals | Goals say more than the outcome alone, but 7-0 is not seven times 1-0 | m 0, 0.5, 1, 1.5 |
| `elo-home` | Home advantage of each competition | It may differ | -40 to +40 in tens, pulled towards 0 |
| `elo-leagues` | Part of a surprise between two leagues also moves the whole league | Leagues are only linked through the Champions League | 0, 0.05, 0.1, 0.2, 0.4 |

- **Promoted teams** get the same start in every league, learned from promoted teams of *earlier* seasons. Nothing about their later matches is used. Who joined is
  known when the season starts; whether they were champions of the second division is not in the data.
- **Neutral ground:** only the finals of the Champions League, because its rules, published before each season, say so. They have no home advantage. Other
  matches may have been moved, in 2020-21 for example. The data does not say so, so they count as normal and are not marked.
- **Which results count** is decided by the [data policy](historical-data-access.md#what-a-match-may-be-used-for): 90 minutes, no awarded, disputed or missing ones.
- **Leagues:** no ranking of leagues from outside is used. In a season only 109 to 162 matches link teams of different leagues, 47 to 69 of them two of the five leagues, so their levels are uncertain.

### Fitting

- Settings and *s*, *t* are fitted for each fold on the seasons before it, as the rules say. 2020-21 only builds up ratings. The scored season is
  never used to choose anything.
- The objective is the log loss of the forecasts for those seasons, made in the order of time: each rating contains only what was known before the match.
  Moving a rating after a match, also in the scored season, is no fitting.
- One setting after the other takes its best value until none changes. All values are the ones in the table; there was no search around the best one.
- **An extension has to earn its place.** Switching one on costs 1 in the summed log loss (Akaike's criterion), and an offset of home advantage costs (points/30)^2/2. So
  a variant may decide to leave a part switched off.

### Comparisons

Two chains share the 5%, so each interval is at 97.5%. In a chain a comparison counts only if all before it were accepted.

1. **Is Elo better than what exists?** `elo-seasons` against recent form (the formal reference), then the original algorithm with meetings, then the calibrated one. This variant, because it
   addresses the known weaknesses, and only this one: choosing the best of five afterwards would flatter it. Beating form alone says nothing about the original algorithm.
2. **Is each part worth having?** `elo` against recent form, then each variant against the one before it.

**The recommended configuration is the last accepted step of the second chain.** If a part fails, it is left out, and so is everything after it, even with a lower
log loss. No variant is added if these fail. All other comparisons and everything about parts of the matches are exploratory: start of a season, promoted and new teams,
equal teams, draws, leagues, the Champions League, calibration by competition.

Expected from the simulations of the rules: an improvement of 0.02 is accepted in 14% to 84% of the cases, one of 0.004 by a single part in 8% to 56%.

## Results

5,765 matches: 44.1% home wins, 24.7% draws, 31.2% away wins. Lower is better for the three scores; a slope of 1 is right, below 1 is too bold.

| Model | Log loss | Brier | RPS | Accuracy | Slope |
| --- | --- | --- | --- | --- | --- |
| Recent form | 1.0377 | 0.6236 | 0.2188 | 48.3% | 1.08 |
| Original, with meetings | 1.0326 | 0.6189 | 0.2167 | 51.5% | 1.85 |
| Original, calibrated | 1.0233 | 0.6099 | 0.2119 | 51.6% | 1.09 |
| Elo | 0.9833 | 0.5862 | 0.2006 | 53.0% | 0.96 |
| Elo + seasons | 0.9795 | 0.5833 | 0.1993 | 53.5% | 0.95 |
| Elo + seasons, margin | 0.9790 | 0.5830 | 0.1991 | 53.4% | 0.94 |
| Elo + seasons, margin, home | 0.9797 | 0.5834 | 0.1993 | 53.5% | 0.93 |
| Elo + all extensions | 0.9795 | 0.5833 | 0.1993 | 53.6% | 0.93 |

**In short:**

- Ratings forecast clearly better than recent form and than the original algorithm, also after its calibration.
- No extension is proven to add anything to the simplest version. **So the recommended configuration is the core, `elo`.**
- The adjustment for promoted teams is the one extension that probably helps. It is not proven.

### The eight comparisons

Announced beforehand, and only these. The improvement is in log loss per match. A refused model is listed with every rule
that it failed.

| Model | Against | Improvement | Interval (97.5%) | Better in | Decision |
| --- | --- | --- | --- | --- | --- |
| Elo + seasons | Recent form | +0.0582 | +0.0352 to +0.0812 | 3 of 3 | **accepted** |
| Elo + seasons | Original, with meetings | +0.0531 | +0.0220 to +0.0842 | 3 of 3 | **accepted** |
| Elo + seasons | Original, calibrated | +0.0437 | +0.0053 to +0.0822 | 3 of 3 | **accepted** |
| Elo | Recent form | +0.0545 | +0.0304 to +0.0786 | 3 of 3 | **accepted** |
| Elo + seasons | Elo | +0.0037 | -0.0030 to +0.0104 | 3 of 3 | not accepted: interval above zero |
| Elo + seasons, margin | Elo + seasons | +0.0005 | -0.0036 to +0.0047 | 2 of 3 | not accepted: minimum improvement, interval above zero, comparisons before it in its chain |
| Elo + seasons, margin, home | Elo + seasons, margin | -0.0007 | -0.0028 to +0.0014 | 1 of 3 | not accepted: minimum improvement, interval above zero, most folds improve, Premier League not worse, same under other assumptions about time, comparisons before it in its chain |
| Elo + all extensions | Elo + seasons, margin, home | +0.0002 | -0.0004 to +0.0008 | 1 of 3 | not accepted: minimum improvement, interval above zero, most folds improve, comparisons before it in its chain |

![The eight comparisons with their intervals](charts/elo-comparisons.svg)

- "Not proven" does not mean "no difference". The simulations said beforehand that an improvement of 0.004 by one part is found in 8% to 56% of the cases.
- **Only `elo-seasons` was formally compared with the original algorithm.** For the recommended core the same comparison is exploratory, because it was not
  announced. It points the same way:

| Model | Against | Improvement | 95% (exploratory) |
| --- | --- | --- | --- |
| Elo | Original, with meetings | +0.0494 | +0.0263 to +0.0724 |
| Elo | Original, calibrated | +0.0400 | +0.0126 to +0.0674 |

- With the other assumptions about when results were known (from the start of the day, or a day later) no improvement moves by more than 0.0007, and none changes sign.
- By the strictest estimate the errors of the Elo forecasts, compared with recent form, are 1.5 times those of independent matches (teams), and 0.8 to 1.0 times through weeks. The
  bad cases of the [simulations](prediction-evaluation.md#how-often-is-the-whole-procedure-wrong) had 3.0 and 4.3 there.
- An improvement of 0.04 to 0.06 is large against anything the rules get wrong by chance. How far it would hold for other seasons is a different question, which only the final test answers.

### By competition and season

Log loss. Exploratory: single competitions and seasons are small.

|  | Matches | Recent form | Original, with meetings | Original, calibrated | Elo | Elo + seasons | Elo + all extensions |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Bundesliga | 917 | 1.0501 | 1.0348 | 1.0260 | 1.0048 | 0.9941 | 0.9973 |
| Champions League | 437 | 0.9892 | 1.0093 | 1.0322 | 0.9180 | 0.9170 | 0.9159 |
| La Liga | 1,140 | 1.0347 | 1.0407 | 1.0301 | 0.9786 | 0.9790 | 0.9785 |
| Ligue 1 | 991 | 1.0511 | 1.0333 | 1.0242 | 1.0009 | 0.9970 | 0.9956 |
| Premier League | 1,140 | 1.0231 | 1.0212 | 1.0067 | 0.9714 | 0.9689 | 0.9714 |
| Serie A | 1,140 | 1.0526 | 1.0428 | 1.0267 | 0.9923 | 0.9879 | 0.9849 |
| 2022-23 | 1,951 | 1.0405 | 1.0317 | 1.0244 | 0.9904 | 0.9875 | 0.9887 |
| 2023-24 | 1,877 | 1.0346 | 1.0334 | 1.0203 | 0.9765 | 0.9725 | 0.9694 |
| 2024-25 | 1,937 | 1.0380 | 1.0328 | 1.0251 | 0.9827 | 0.9783 | 0.9802 |

Elo is ahead of all three references in every competition and season. Whether it is really better in each of them cannot be said: the intervals of single seasons and of the Champions League are wide.

### Calibration

**All five variants fulfil the [standards for production](prediction-evaluation.md#what-a-model-for-production-must-fulfil)** on the three folds and in the Premier
League. No reference model does both. The third column, the final test, has not been touched. For the core:

| | Three folds | Limit | Premier League | Limit |
| --- | --- | --- | --- | --- |
| Home, draw, away: mean forecast minus frequency | -0.001, -0.002, +0.003 | 0.02 | -0.010, +0.010, +0.000 | 0.04 |
| Slope (90% interval) | 0.96 (0.86 to 1.05) | 0.9 to 1.1, interval 0.8 to 1.2 | 0.91 (0.72 to 1.09) | 0.75 to 1.25 |
| Mean gap of ten groups, worst outcome | 0.020 | 0.03 | - | - |

![Forecast against frequency, for the calibrated original algorithm and Elo](charts/elo-calibration.svg)

The forecasts are slightly too bold at the ends: of the tenth with the highest forecasts for an away win (65%), 59% came true.

| Model |  | Mean forecast | Frequency | Named | Right when named | Found |
| --- | --- | --- | --- | --- | --- | --- |
| Original, calibrated | home | 44.0% | 44.1% | 4,052 | 52.1% | 83.0% |
| Original, calibrated | draw | 25.0% | 24.7% | 48 | 22.9% | 0.8% |
| Original, calibrated | away | 31.0% | 31.2% | 1,665 | 51.1% | 47.3% |
| Elo | home | 43.9% | 44.1% | 3,675 | 54.7% | 79.1% |
| Elo | draw | 24.5% | 24.7% | 0 | - | 0.0% |
| Elo | away | 31.6% | 31.2% | 2,090 | 50.0% | 58.0% |
| Elo + seasons | home | 44.0% | 44.1% | 3,644 | 55.3% | 79.2% |
| Elo + seasons | draw | 24.5% | 24.7% | 0 | - | 0.0% |
| Elo + seasons | away | 31.5% | 31.2% | 2,121 | 50.5% | 59.5% |

## Does it repair the original algorithm?

**Exploratory from here on.** These parts were chosen beforehand, because the original algorithm was wrong there, but they are descriptions, not decisions.

| Home wins | Matches | Happened | Original, with meetings | Original, calibrated | Elo | Elo + seasons |
| --- | --- | --- | --- | --- | --- | --- |
| First match of a season | 195 | 42.1% | 62.1% | 71.4% | 41.3% | 41.9% |
| Later matches | 5,570 | 44.2% | 41.1% | 43.0% | 44.0% | 44.0% |
| Promoted team at home | 683 | 27.7% | 37.1% | 36.3% | 30.9% | 26.1% |
| Promoted team away | 682 | 60.4% | 46.4% | 51.2% | 57.3% | 62.5% |
| Equal teams, 5 results or more | 1,078 | 44.4% | 40.8% | 42.5% | 42.9% | 42.8% |

![Home wins forecast and happened, in five parts of the matches](charts/elo-parts.svg)

Equal teams: at most 40 points between them in the core's ratings. Log loss at other moments:

|  | Matches | Recent form | Original, with meetings | Original, calibrated | Elo | Elo + seasons | Elo + all extensions |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Leagues, matchdays 1 to 5 | 728 | 1.0566 | 1.0674 | 1.0915 | 0.9865 | 0.9660 | 0.9696 |
| Leagues, matchdays 6 to 19 | 2,037 | 1.0333 | 1.0305 | 1.0121 | 0.9825 | 0.9820 | 0.9804 |
| Leagues, matchday 20 and later | 2,563 | 1.0442 | 1.0285 | 1.0113 | 0.9941 | 0.9921 | 0.9925 |
| A team without a result this season | 195 | 1.0369 | 1.1364 | 1.3541 | 0.9345 | 0.9050 | 0.9054 |
| A team new to the data | 856 | 1.0348 | 1.0213 | 1.0129 | 0.9824 | 0.9544 | 0.9533 |
| League match without a promoted team | 3,889 | 1.0468 | 1.0400 | 1.0291 | 0.9972 | 0.9974 | 0.9978 |
| Champions League, groups and league phase | 336 | 0.9756 | 0.9991 | 1.0293 | 0.9025 | 0.9013 | 0.9005 |
| Champions League, knockout rounds | 101 | 1.0345 | 1.0432 | 1.0417 | 0.9697 | 0.9692 | 0.9673 |

1. **Start of a season: repaired.** Ratings survive the summer, so nothing has to be made up. Its first matches are forecast as well as others.
2. **Strong and weak teams: repaired.** The slope after the first match was 2.5, now it is 0.95. The most confident tenth of the core's forecasts says 79%, and 76% came true; the
   original with meetings said 58%, and 67% came true.
3. **Equal teams: mostly.** 42.9% home wins forecast, 44.4% happened, 40.8% in the original. Home advantage is still a little small, within chance.
4. **Draws: right on average, hardly better one by one.** The core gives 3% to 29%, and draws are indeed rarer when one team is much stronger (14% forecast, 17% happened in the lowest
   tenth). Between about 24% and 29% the forecasts do not separate anything. No model here ever calls a draw the likeliest outcome, and that is right: it never is. In the Champions League
   draws are overestimated by all models (24.7% against 18.1%, 437 matches).

### Promoted teams

Points per match (a draw counts a half) more or less than expected. Below zero: overrated.

| Results known of the promoted team | Matches | Original, calibrated | Elo | Elo + seasons |
| --- | --- | --- | --- | --- |
| all | 1,365 | -0.097 | -0.044 | +0.003 |
| first match | 39 | -0.249 | -0.198 | -0.115 |
| after 1 to 4 | 156 | -0.122 | -0.081 | -0.011 |
| after 5 to 9 | 175 | -0.107 | -0.071 | -0.012 |
| after 10 to 19 | 367 | -0.082 | -0.023 | +0.026 |
| after 20 or more | 628 | -0.087 | -0.029 | +0.005 |

- The core lets a new team start at the mean of its league, which is too high. It corrects that through results, but slowly: over a season, promoted teams get 0.04 per match less than
  expected (95% interval -0.09 to 0.00).
- `elo-seasons` starts them 120 to 160 points lower, learned from earlier seasons only. On average they are then rated right (+0.003). **All of its advantage comes from there**: in league matches
  without a promoted team both variants are equal (0.9972 and 0.9974); in matches with a team that is new to the data it is 0.9544 against 0.9824. That was looked at afterwards.
- Even so they do worse than expected in the very first match, but that is 39 matches.
- Three teams a year in five leagues are few, so the fitted number jumps between 120 and 160.

### Changes between seasons

- **No pull towards the mean.** In all folds the fitted loss of distance between seasons is 0. Last season's rating is worth as much in August as in May. Elo ratings elsewhere
  often pull teams back part of the way; these seasons do not support it.
- New teams do not need to move faster either (factor 1 in all folds), nor do teams of other leagues need a lower start in the Champions League.
- With no pull back, a team that returns starts with the rating it left with, however long ago.

### Goals, home advantage, leagues

- **Clear wins:** the fit wants them to count more (m 1 to 1.5), and it helped in the first two seasons, but not in 2024-25. +0.0005: nothing shown.
- **Home advantage by competition:** slightly worse (-0.0007). The offsets describe the past seasons (Bundesliga and La Liga +20 to +30) but do not carry over.
- **Leagues:** the setting stayed off in the first two folds, so the forecasts are identical there, and was 0.1 in the third. +0.0002: nothing shown.

### Between leagues

Champions League matches between teams of different leagues: points per match more or less than expected.

| Teams from | Matches | Original, calibrated | Elo | Elo + all extensions |
| --- | --- | --- | --- | --- |
| Bundesliga | 129 | +0.049 | +0.031 | +0.010 |
| La Liga | 118 | +0.051 | +0.007 | +0.019 |
| Ligue 1 | 75 | +0.025 | -0.011 | -0.014 |
| Other leagues | 211 | -0.148 | -0.031 | -0.019 |
| Premier League | 117 | +0.098 | +0.026 | +0.014 |
| Serie A | 114 | +0.049 | -0.006 | +0.000 |

The original algorithm, which sees every season of a competition by itself, underrated the five leagues and overrated the others. In one shared set of ratings most of that is gone, although nothing says how
strong a league is: the results of the matches between them are enough for that. What is left cannot be told from chance. With the league setting, the Premier League ends 41 points above and the
other leagues together 38 below the start, and the rest stays within 7. **Do not read this as a ranking of leagues**: it rests on about 110 to 160 matches a season, many of them with the same few teams.

## Ratings

The core with the settings of the last fold (speed 25, home 50), run through all five seasons up to the end of 2024-25. An illustration: the forecasts above used the settings of their own fold.

| Best | Rating | Weakest | Rating |
| --- | --- | --- | --- |
| Paris Saint-Germain FC | 1805 | Real Valladolid CF | 1301 |
| FC Internazionale Milano | 1795 | Southampton FC | 1309 |
| FC Barcelona | 1791 | AC Monza | 1354 |
| FC Bayern München | 1779 | Montpellier HSC | 1376 |
| Liverpool FC | 1775 | Leicester City FC | 1402 |
| Real Madrid CF | 1774 |  |  |
| Arsenal FC | 1758 |  |  |
| Manchester City FC | 1730 |  |  |
| Bayer 04 Leverkusen | 1721 |  |  |
| Club Atlético de Madrid | 1709 |  |  |

![Ratings of four teams from 2020 to 2025](charts/elo-history.svg)

Teams of the five leagues in 2024-25. Clubs of different leagues can be compared only roughly. The ratings say nothing about today.

## What was fitted

| Model | Scored | Speed | Home | Promoted below | Margin m | Leagues | s | t |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Elo | 2022-23 | 20 | 40 | 0 | 0 | 0 | 2.74 | 0.59 |
| Elo | 2023-24 | 25 | 60 | 0 | 0 | 0 | 2.30 | 0.58 |
| Elo | 2024-25 | 25 | 50 | 0 | 0 | 0 | 2.43 | 0.60 |
| Elo + seasons | 2022-23 | 15 | 40 | 120 | 0 | 0 | 2.93 | 0.60 |
| Elo + seasons | 2023-24 | 25 | 60 | 160 | 0 | 0 | 2.19 | 0.59 |
| Elo + seasons | 2024-25 | 20 | 50 | 120 | 0 | 0 | 2.52 | 0.61 |
| Elo + seasons, margin | 2022-23 | 15 | 60 | 160 | 1.5 | 0 | 2.01 | 0.61 |
| Elo + seasons, margin | 2023-24 | 20 | 70 | 160 | 1 | 0 | 1.85 | 0.59 |
| Elo + seasons, margin | 2024-25 | 15 | 60 | 120 | 1 | 0 | 2.14 | 0.61 |
| Elo + seasons, margin, home | 2022-23 | 15 | 40 | 160 | 1.5 | 0 | 2.05 | 0.61 |
| Elo + seasons, margin, home | 2023-24 | 20 | 60 | 160 | 1 | 0 | 1.87 | 0.59 |
| Elo + seasons, margin, home | 2024-25 | 15 | 50 | 160 | 1.5 | 0 | 1.92 | 0.61 |
| Elo + all extensions | 2022-23 | 15 | 40 | 160 | 1.5 | 0 | 2.05 | 0.61 |
| Elo + all extensions | 2023-24 | 20 | 60 | 160 | 1 | 0 | 1.87 | 0.59 |
| Elo + all extensions | 2024-25 | 15 | 50 | 160 | 1.5 | 0.1 | 1.92 | 0.61 |

Home advantage by competition is left out here; it is in the ledger. With 1,950, 3,901 and 5,778 matches to learn from, speed 20 to 25 and 40 to 60 points for home are hardly distinguishable: in the
first fold the three best of all 70 combinations differ by 0.0001. *s* balances speed, so these numbers mean something only together.

## Is it right?

- **Unusually accurate, by our own rule** (above 55% in the Premier League and the Champions League), so the checks were repeated before 2024-25 was looked at.
- **Calculated again without this package**, from plain SQL and plain Python: all probabilities of the four different variants for 3,828 matches (2022-23 and 2023-24) are identical, and so is the log loss.
  Trying all 70 combinations with another optimiser gives the same settings for the first fold.
- **Changing the future:** on the real data everything from the middle of 2023-24 on was changed to 0-9, results and labels. All 942 earlier forecasts stayed identical, and nearly all later ones
  changed. The same with both other assumptions about time, and as a test on small data for every variant.
- **The references are those of the [baselines](baseline-evaluation.md):** the same forecasts to the last digit, under all three assumptions.
- **Invented leagues** with known strengths: the fitted model finds them again (correlation 0.92 to 0.98), and the extensions stay off when there is nothing to find.
- **Repeating** all runs of the first two seasons gives the same files.

A complete run of the core takes 3 seconds, of the largest variant 11, with at most 236 MB of memory. Nothing was added to the dependencies.

## Limits and mistakes

- **Reconstructed**, and no price of a bookmaker or other forecast of that time was available for comparison.
- **2024-25 is not unseen.** Whoever chose these variants had read the results of the baselines for it. The ledger now counts 72 uses: 18 decisions, 15 exploratory, 24 sensitivity runs and
  15 identical repeats. Elo added 33 of them: 8, 6, 10 and 9.
- The second chain leaves only the simplest variant, and only the second-simplest was formally compared with the original algorithm. Both chains should have ended in the same model.
  The rule stays, because it was written down first.
- **Four of the 5,765 matches do not follow the specification.** On the first evening of a Champions League season some matches are forecast from local midnight, two hours before the list of teams counts as known (midnight
  UTC). Teams never seen before then have 1500 points instead of the usual level. It uses less than was known, not more. Found by the second calculation after the first two seasons had been
  seen, so the model was left as it is.
- The last result before a summer, the Champions League final, is learned after the first league of the new season has started. It can move the level at which new teams start in that league by a point or so.
- Neutral grounds other than finals are not known, nor is who was missing, how a team is managed or how tired it is. Rest, managers and squads are not in this model.
- Teams outside the five leagues are only seen in the Champions League, a few matches a year.
- The ratings are of the club, not of the squad. A summer of transfers changes nothing until results do.

## Four matches that do not follow the specification

How the deviation listed above is measured (written down before looking): the family `elo-entry` repeats `elo` and `elo-seasons` beside the same variants with `on_time`, where a team enters at the intended level before its first
match, also when the list of teams is not known yet. All four matches are in 2022-23 and 2023-24, so 2024-25 is not scored for it. The official forecasts, results and decisions above stay as they are, whatever comes out.

**Result: it does not matter for any conclusion.**

| Log loss, 2022-23 and 2023-24 (3,828 matches) | Official | As specified | Difference |
| --- | --- | --- | --- |
| Elo | 0.98359 | 0.98362 | 0.00003 worse |
| Elo + seasons | 0.98017 | 0.98017 | 0.0000002 worse |

| Match | Elo, home win: official | As specified |
| --- | --- | --- |
| Feyenoord - Celtic (2023-24) | 43.9% | 50.7% |
| Barcelona - Antwerp (2023-24) | 72.5% | 66.7% |
| Benfica - Maccabi Haifa (2022-23) | 48.9% | 43.7% |
| Manchester City - Crvena Zvezda (2023-24) | 84.9% | 81.1% |

- All four were home wins. For `elo-seasons` no probability of these matches moves by more than 0.7 percentage points. The fitted settings stay the same in both seasons.
- **For 2024-25** the corrected forecasts were compared with the official ones, without looking at any result. The core changes by at most 0.001 percentage points. For `elo-seasons` the fit would choose another setting (teams of other leagues 50 points lower instead of 0): 103 of 1,941
  forecasts would move by more than one percentage point, at most 8. Whether that is better was not looked at.
- **Decided on 30 December 2026:** the model that is frozen for the final test places these teams as specified. The reason is the specification, not a result: the measured difference is nil. It gets its own name
  (`on_time = true`, recorded with every run), its settings are fitted by the same procedure and lists as before, and it is evaluated with everything else before the freeze. Until then `elo` and `elo-seasons` stay as they are, also as references.
- Nothing was replaced, and no setting was searched again. Models after this one place new teams correctly from the first match on, and a test checks it.

## What follows

- **For the next models:** `elo` is the reference. `elo-seasons` is worth carrying along, because promoted teams are a known weakness of the core and there is a reason for the difference.
- **For the application:** nothing yet. Using a model there needs the final test, the owner's approval and a decision about the data.

## Repeating it

```bash
cd backend
uv sync --locked --group research
uv run --locked --group research python -m research.run elo --check                   # the same forecasts again? (first two seasons)
uv run --locked --group research python -m research.report elo --confirm              # tables and charts; counts as a look at 2024-25
uv run --locked --group research python -m research.simulate acceptance               # how often the rules are wrong
```

The runs, the fitted numbers, the comparisons and the hashes of all forecasts are in [`research/ledger.jsonl`](../backend/research/ledger.jsonl), the settings in
[`research/experiments/elo.toml`](../backend/research/experiments/elo.toml). The fitted numbers in the ledger are enough to build the model again (`elo.from_document`). That is a record for research, not a
format for production.
