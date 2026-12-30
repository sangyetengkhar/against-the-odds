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
