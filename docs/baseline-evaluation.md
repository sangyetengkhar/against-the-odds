# Baselines and the original algorithm

What does a new forecast model have to beat, and how good is the algorithm that the application uses today? Seven models under the
[rules for every experiment](prediction-evaluation.md): 5,765 matches of six competitions from 2022-23 to 2024-25, fitted only on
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
