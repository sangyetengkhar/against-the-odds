# Circumstances of a match: form, the Champions League, managers, relegation

Does it help to know that a team has recently done better than its rating says, or that it played in the Champions League three days ago? Under the [rules for every experiment](prediction-evaluation.md) (version 3).
2025-26 stays locked.

> Every number here is **reconstructed**: when something became known is partly an assumption. It is not proven free of leakage.
> All findings are about what goes together, not about causes. Nothing here changes the live application.

## What was decided beforehand

This section, the code and the two experiment files were committed before the model was scored on any real match.

### The question

One small model corrects the strongest forecast so far, the [average of Elo and goals](goal-model-evaluation.md), by two circumstances. `elo` stays the primary reference and `elo-seasons` the secondary one; `average` is the
strongest model observed so far, and the one that is corrected.

Everything else on this page is **exploratory**: looked at in 2022-23 and 2023-24 only, and never part of the model, whatever it shows.

| Circumstance | A team has it if | Role |
| --- | --- | --- |
| **Form beyond Elo** (`form`) | A number: the points it won in its last six matches minus what Elo expected before each, on average | In the model |
| **Champions League before** (`cup-before`) | It played there 1 to 4 days before this league match | In the model |
| Champions League after (`assumed-cup-after`) | It plays there 1 to 4 days after this league match | Sensitivity, on an assumption |
| New manager (`new-manager`) | Its manager has been in charge for at most 45 days | Exploratory |
| Relegation within reach (`relegation`) | At most eight matches left, and it can still go down, still escape, and is at most one win above the last safe place | Exploratory |
| `cup-week-earlier`, `cup-season`, `manager-unknown` | It played in the Champions League 8 to 11 days before; takes part in it this season; the source does not say who is in charge | Controls |

The six matches, 120 days, 4 days, 45 days, eight matches and three points were fixed once and are not searched.

### Exact definitions

**Form.** For each match, the share of the points (1, 0.5, 0) minus the expectation of the core `elo` with its own fitted settings and home advantage, taken *before* the rating learns the result. The sum over a team's last six known
results in the 120 days before the match day, in any competition, divided by six. A missing result therefore counts as one that went as expected. That is a guess, so forecasts with fewer than six results for a team are marked and
reported. Form 0 means "as expected", for strong and weak teams alike.

**Champions League before.** From the date alone. 0 means "no Champions League match is recorded in those days". It does **not** mean that the team rested: domestic cups, the other European cups, internationals and friendlies are not in the
data. No number of days of rest is computed anywhere. A match that should have been played but has no result makes the answer "not known"; a cancelled one was not played.

**New manager.** By the day the source states, known from the end of that day. Not known if the source does not say who is in charge, names several people, or gives only a month or a year and that leaves the 45 days open.
[Statements whose only origin is Wikipedia](historical-data-access.md) feed no model, so they are gaps as well.

**Relegation within reach.** From the table of that moment: results known at the cutoff, points decisions already made, and the number of matches and places of that season. Places that lead to a play-off count as going down. "Can still" is arithmetic on points: goal difference
and matches between rivals are left out, so nothing is called decided too early. If a result that was due is missing, the whole table is "not known". The final table and later points decisions are never used. This describes the table. It does not say
that anybody is motivated.

**In a Champions League match** the questions about the Champions League and relegation do not arise. That is recorded as "not asked", apart from "no" and from "not known".

### The model

With the probabilities *p* of the average, and for each circumstance the home team's value minus the away team's:

- *s* = weight(form) x difference in form + weight(cup) x difference in cup
- home = *p*(home) x exp(*s*/2) / *n*, draw = *p*(draw) / *n*, away = *p*(away) x exp(-*s*/2) / *n*, where *n* makes them add up to 1

So *s* moves the odds of a home win against an away win. There are **two fitted numbers**, the weights. There is no constant and no weight on the average itself: the model cannot repair general mistakes of the average and then call them
circumstances. Without a difference between the teams, the forecast is the average's to the last digit. A shift of 0.1 moves the home win of an ordinary match by 1.9 percentage points.

- **Fitting.** For each scored season, on the outcomes of the seasons before it (one season for 2022-23, two for 2023-24), going through them in the order of time with the forecasts and circumstances of each moment. The weights then stay for the whole scored season.
- **Holding back** (ridge). The most likely weights, with a quadratic penalty: each weight times the ordinary size of its circumstance is assumed to come from a normal distribution around 0 with a spread of **0.1**. No weight is set by hand.
- **Where the 0.1 comes from.** From invented data only (`python -m research.simulate penalty`, a few seconds): two circumstances of these shapes, truly worth between nothing and 0.004 together, fitted on one to three seasons. Of 0.025, 0.05, 0.1, 0.2 and no
  penalty, 0.1 loses least in its worst case (0.0003 against the best choice for that case; the others lose 0.0005 to 0.0024).
- **Not known.** A circumstance that is not known for one of the teams does not move the forecast, does not count when its weight is fitted, and is noted in the forecast. That treats the match as one about which nothing is
  said. It does not claim that the team is unaffected, and how often it happens is reported.
- **A known weakness.** The average was fitted on the same seasons as the weights, so its forecasts there are slightly too good.

### Scores

The average has no scores of its own. The scores of its goal model are rescaled so that they agree with the corrected outcome: within home wins, draws and away wins every score keeps its share, and each group gets the
probability of the model. So relations inside a group are those of the goal model, nothing becomes negative, and everything adds up to 1.

- Shares come from the complete distribution, not from a table that ends somewhere. What a table of scores leaves out stays visible as missing probability and is not spread over the rest.
- An outcome with a tiny probability gives tiny but valid scores. A probability of exactly 0 is refused.
- Whether the rescaled scores are **better** is a separate question. They are compared with the goal model's own scores: exact score, number of goals, difference, and frequent scores.

### The gate, the runs and the one chain

1. **First 2022-23 and 2023-24**, where errors can be found.
2. **The gate.** The mean log loss of `context` over all 3,828 matches of both seasons together, in the standard timing, must be lower than that of `average` by at least **0.001**. Otherwise nothing of this page looks at 2024-25, and the answer is "not supported". The program refuses it.
3. **If it passes, one batch** with 2024-25: `context`, `average`, `elo-seasons` and `elo` with all three assumptions about time (12 runs), three comparisons, one report. No second model afterwards.
4. **One chain:** `context` against `average`, then `elo-seasons`, then `elo`, with all rules of version 3. The first refusal ends it. The first step says whether the circumstances add anything; the others whether the whole beats the references.

**What this can show.** In invented seasons, a true gain of 0.002 from something that varies in every match is found in 61% of cases, and one from the Champions League alone in 40%. A true 0.001 is found in 13% to 24%. An effect that only acts at the end of
a season cannot pass at all, because its matches lie in the same few weeks. So "not supported" will often mean "too small to see". The rules stay as they are.

### Is it the circumstance?

A team that plays in the Champions League is strong, plays on other days and at other times of the season. So each effect is measured again:

- **beside other explanations:** strength (the forecast itself), a home advantage of its own for every competition and season, one for every month, and taking part in the Champions League at all;
- **a week later** (`cup-week-earlier`): the same teams in similar weeks. A model with this control instead should gain less;
- **shuffled within a team:** 999 times, the values of a team are exchanged between its own matches of the same season, half of the season and, for the Champions League, at home or away. An effect that belongs to the team survives this, one of the moment does not. This tests lasting differences between teams, nothing else. It is no proof that no other
  explanation is left;
- **home and away team separately**, and **by season**. A weight that changes its sign is a sign of uncertainty about that circumstance. It does not by itself invalidate the rest;
- **form on other models:** the same correction of `elo` and of the goal model alone. If form helps them but not the average, the average knew it already.

These are measured on the scored seasons, without the penalty, with ordinary 95% intervals. Nothing is decided with them.

### The Champions League match to come

It is kept out of the model, because the data does **not** show that it was known. Only the final date of a match is stored, and a date counts as known from the match day on.

`assumed-cup-after` therefore **assumes** that everybody knew four days ahead that a team would play. It uses yes or no: never the opponent, the hour or a result. It says "not known" unless all matches of the earlier rounds had been played by the cutoff. If a
match was moved, the data has only the new date, which this cannot see. It is run on the first two seasons and cannot be promoted by any result.

To use it one day, the data would need, for each Champions League match, **when its date was published and every later change**, each with the time at which it was seen: for past seasons a dated source whose terms allow
storing it, for coming seasons our own regular copies of the schedule. The database can already store such versions.

### What follows

- *Accepted in the whole chain:* `context` becomes the candidate to beat in the next milestone. `elo` stays the primary reference until the final decision.
- *Refused, or the gate is not passed:* the model is not used. The average stays the strongest model observed, without having been proven better than `elo-seasons`.
- For each circumstance the words are *supported*, *not proven* or *contradicted* (the interval lies on the other side of 0 from what was expected: good form helps, a recent match hurts). Exploratory findings are never "supported".
- No variant is added and no number changed after the first results. An error in the code would be corrected, reported here, and everything run again.
