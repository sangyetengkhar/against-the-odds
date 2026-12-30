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

## Results

**The gate is not passed.** The corrected model is slightly *worse* than the average it corrects: by 0.0005, where an improvement of 0.001 was needed. So nothing on this page has looked at 2024-25, there was no confirmation batch, and the
model is not used. In the words fixed beforehand:

| Circumstance | Verdict |
| --- | --- |
| Form beyond Elo | **Not proven.** Its weight changes direction between the seasons |
| Champions League 1 to 4 days before | **Not proven.** Close to nothing, but measured too roughly to exclude an effect |
| Champions League 1 to 4 days after | Exploratory and on an assumption. No improvement |
| New manager, relegation within reach | Exploratory. No improvement that could be told from chance |

"Not proven" is not "has no effect". It means that these data do not show one that helps a forecast.

3,828 matches of 2022-23 and 2023-24, standard timing. Lower is better:

| Model | Log loss | 2022-23 | 2023-24 | Brier | RPS | Accuracy |
| --- | --- | --- | --- | --- | --- | --- |
| Elo, core (primary reference) | 0.9836 | 0.9904 | 0.9765 | 0.5863 | 0.1998 | 52.8% |
| Elo with seasons (secondary) | 0.9802 | 0.9875 | 0.9725 | 0.5837 | 0.1986 | 53.2% |
| Average of Elo and goals | 0.9784 | 0.9851 | 0.9714 | 0.5825 | 0.1981 | 53.4% |
| **Average, corrected** (`context`) | 0.9789 | 0.9858 | 0.9716 | 0.5828 | 0.1983 | 53.3% |

| `context` against | Better by | 95% | 2022-23 | 2023-24 |
| --- | --- | --- | --- | --- |
| average | -0.0005 | -0.0022 to +0.0012 | -0.0007 | -0.0003 |
| Elo with seasons | +0.0013 | -0.0066 to +0.0092 | +0.0017 | +0.0009 |
| Elo, core | +0.0047 | -0.0009 to +0.0104 | +0.0046 | +0.0048 |

The correction moves a probability by 0.6 percentage points on average and by 3.3 at most. In 687 matches it moves one by more than a point.

The two earlier milestones compared against `elo` and `elo-seasons`; the differences to them here come from the average, not from the circumstances.
As the chain was never opened, **no formal comparison was made**: everything in this section except the gate is exploratory.

### Under other assumptions about time

| Assumption about time | Average | Corrected | Better by | Weights of form | of the Champions League |
| --- | --- | --- | --- | --- | --- |
| Standard | 0.97838 | 0.97887 | -0.00049 | -0.240, -0.118 | -0.070, -0.007 |
| Known only the next day (start-of-day) | 0.97833 | 0.97882 | -0.00049 | -0.240, -0.119 | -0.070, -0.008 |
| Results a day later | 0.97839 | 0.97888 | -0.00049 | -0.239, -0.118 | -0.071, -0.007 |

The result does not depend on them. That says nothing about assumptions that all three share.

## What the model learned

Weights with the penalty, plus or minus one standard error as if matches were independent:

| Circumstance | Fitted on 2021-22 | Fitted on 2021-22 and 2022-23 | Matches where it differs |
| --- | --- | --- | --- |
| Form, in the model | -0.240 ± 0.220 | -0.118 ± 0.164 | 1,947 / 3,896 |
| Champions League before, in the model | -0.070 ± 0.224 | -0.007 ± 0.170 | 104 / 209 |
| Form alone | -0.242 ± 0.220 | -0.118 ± 0.164 | 1,947 / 3,896 |
| Champions League before, alone | -0.080 ± 0.224 | -0.009 ± 0.170 | 104 / 209 |
| Control: 8 to 11 days before | -0.073 ± 0.239 | +0.100 ± 0.177 | 89 / 190 |
| Control: in this season's Champions League | +0.063 ± 0.104 | +0.067 ± 0.081 | 527 / 1,028 |
| Champions League after (assumed) | +0.068 ± 0.196 | +0.071 ± 0.152 | 136 / 269 |
| New manager | -0.079 ± 0.166 | +0.048 ± 0.110 | 176 / 452 |
| Control: manager not known | -0.086 ± 0.117 | -0.016 ± 0.095 | 350 / 604 |
| Relegation within reach | +0.127 ± 0.184 | +0.109 ± 0.139 | 143 / 287 |

- **No weight is two standard errors away from 0**, in the model or outside it.
- **Form points in the wrong direction where it was fitted.** Without the penalty its weight is -0.32 on 2021-22 alone. In the two scored seasons it would have been +0.24 and +0.23. So the model learned that good form is a slight disadvantage, and applied that to seasons in
  which it was a slight advantage. This is why it lost. It is a sign of how uncertain the number is, not of a law that turned around.
- The weight for the Champions League shrinks from -0.07 to -0.01 with a second season. The most it moves a home win is 1.3 points.
- The new manager and the control "8 to 11 days before" change their sign as well. Weights for form and for the Champions League hardly depend on what else is in the model.

## What each part adds

Exploratory. Above 0: better. Every interval includes 0:

| Added | Better by | 95% | 2022-23 | 2023-24 |
| --- | --- | --- | --- | --- |
| Form | -0.0005 | -0.0023 to +0.0013 | -0.0008 | -0.0003 |
| Champions League before | 0.0000 | -0.0004 to +0.0005 | 0.0000 | 0.0000 |
| Form, on top of the Champions League | -0.0005 | -0.0023 to +0.0013 | -0.0007 | -0.0003 |
| Champions League, on top of form | 0.0000 | -0.0004 to +0.0004 | +0.0001 | 0.0000 |
| Control instead: 8 to 11 days before, on top of form | -0.0002 | -0.0007 to +0.0004 | -0.0001 | -0.0003 |
| Control added: in this season's Champions League | -0.0002 | -0.0012 to +0.0009 | -0.0004 | +0.0001 |
| Both, correcting Elo instead | -0.0002 | -0.0015 to +0.0011 | -0.0003 | -0.0001 |
| Both, correcting the goal model instead | -0.0009 | -0.0031 to +0.0013 | -0.0013 | -0.0005 |
| Champions League after (assumed) | -0.0002 | -0.0007 to +0.0003 | -0.0001 | -0.0003 |
| New manager | -0.0001 | -0.0009 to +0.0006 | -0.0003 | 0.0000 |
| Control: manager not known | -0.0002 | -0.0011 to +0.0007 | -0.0004 | 0.0000 |
| Relegation within reach | +0.0002 | -0.0007 to +0.0011 | +0.0001 | +0.0002 |

![What each circumstance adds to a forecast](charts/context-gains.svg)

- **The loss comes from form.** The Champions League alone changes nothing.
- **Form does not help Elo or the goal model either.** So it is not that the average knew it already: in these seasons, the last six surprises say hardly anything that any of the three models could use.
- Relegation is the only addition with a gain above 0.0001. It is a sixth of the gate, and well within chance.

## How large are the effects?

Measured on the scored seasons themselves, without a penalty, beside form. A weight of 0.1 is about 1.9 percentage points for a home win in an ordinary match. "Points" is that for the weight in the table:

| Circumstance | Matches | Weight | 95% | Points | 2022-23 / 2023-24 | Home / away team |
| --- | --- | --- | --- | --- | --- | --- |
| Form beyond Elo (a difference of 1) | 3,822 | +0.24 | -0.70 to +1.17 | +4.5 | +0.24 / +0.23 | +0.25 / +0.22 |
| Champions League 1 to 4 days before | 213 | +0.03 | -0.81 to +0.86 | +0.5 | -0.11 / +0.15 | +0.31 / -0.21 |
| Control: 8 to 11 days before | 190 | -0.07 | -1.15 to +1.01 | -1.3 | +0.13 / -0.28 | +0.23 / -0.24 |
| Control: in this season's Champions League | 1,012 | -0.03 | -0.46 to +0.41 | -0.5 | -0.15 / +0.08 | +0.03 / -0.08 |
| Champions League 1 to 4 days after (assumed) | 267 | -0.21 | -0.88 to +0.46 | -3.9 | -0.13 / -0.28 | -0.14 / -0.27 |
| New manager | 494 | +0.12 | -0.45 to +0.69 | +2.4 | +0.12 / +0.05 | +0.19 / -0.01 |
| Control: manager not known | 432 | +0.08 | -0.40 to +0.56 | +1.6 | +0.15 / -0.02 | +0.17 / -0.01 |
| Relegation within reach | 295 | +0.18 | -0.44 to +0.81 | +3.5 | +0.16 / +0.19 | +0.26 / +0.08 |

![Size of each effect with its interval](charts/context-effects.svg)

**The intervals are wide on purpose.** They allow for matches of the same team, the same league and up to 24 neighbouring weeks being related, with only two seasons. As if matches were independent, the standard error of the Champions League's weight is 0.17,
which alone is about 3 points. An effect of a few points in either direction can therefore not be excluded.

### Other explanations

Weights again, with another explanation beside the circumstance:

| Circumstance | Alone | Beside strength | Beside home advantage by competition | by month | Beside taking part in the Champions League |
| --- | --- | --- | --- | --- | --- |
| Form beyond Elo | +0.24 | +0.18 | +0.26 | +0.27 | +0.23 |
| Champions League 1 to 4 days before | +0.02 | -0.08 | +0.04 | +0.04 | +0.06 |
| Champions League 1 to 4 days after (assumed) | -0.21 | -0.34 | -0.20 | -0.18 | -0.23 |
| New manager | +0.09 | +0.15 | +0.12 | +0.13 | +0.12 |
| Relegation within reach | +0.18 | +0.27 | +0.18 | +0.17 | +0.18 |

- **Strength** is the explanation that matters most. Beside it, the Champions League goes from about 0 to -0.08, and the new manager and relegation become somewhat larger. None becomes distinguishable from 0.
- **Home and away team.** A recent Champions League match goes with better results for home teams (+0.31) and worse ones for away teams (-0.21). A tired team should do worse in both places. The control a week earlier shows the same pattern (+0.23 and -0.24), and in 183 of its 214 cases there was no such match in the last four days as well. So this pattern, if it is one, is
  probably not about those days.
- **The control a week earlier** has an effect as large as the circumstance itself.
- **Shuffled within the teams** 999 times: the real weight of the Champions League (+0.03) lies in the middle of the shuffled ones (+0.04, spread 0.15); 93% are at least as far from it.

**The shuffling of form, managers and relegation is worthless, and that was a mistake in the plan.** The numbers looked spectacular: only 1 or 2 in 1,000 shuffled values lay as far away as the real one. But these circumstances *follow from results*. Exchanging them gives a match a value that its own result has helped to make:
a team's good form in April includes its win in March. A check made afterwards shows it. In 40 invented worlds, where results were drawn from the forecasts and form is worth nothing at all:

| | Real weight | Shuffled weights, on average | "Found" an effect |
| --- | --- | --- | --- |
| Form, invented worlds without an effect | -0.02 | +1.03 | in 40 of 40 |
| Form, real data | +0.24 | +1.02 | yes |

So the test finds an effect where there is none. The calendar of the Champions League is made before the results, so for it the test means something. In the same invented worlds the *real* weight of form varies by 0.16 from world to world. The +0.24 of the real data is 1.5 times that, which is not unusual.

### Two things that no check here can separate

- Clubs in the Champions League have larger squads and change more players between matches. Without lineups, that cannot be told from "a match three days ago does not matter".
- A club is in the data for its league and the Champions League only. A team that "has no recent match" may have played in a cup two days before.

## How often each circumstance occurs

Of 3,828 matches. In the 250 matches of the Champions League itself, the questions about it and about relegation are not asked. Who takes part in the Champions League is not known before its first match, which is 473 matches of the leagues.

| Circumstance | Asked about | Not known | One team has it | Both have it | Teams | Weeks |
| --- | --- | --- | --- | --- | --- | --- |
| Champions League 1 to 4 days before | 3,578 | 0 | 213 | 12 | 26 | 28 |
| Control: 8 to 11 days before | 3,578 | 0 | 190 | 12 | 26 | 23 |
| Control: in this season's Champions League | 3,578 | 473 | 1,012 | 103 | 26 | 64 |
| Champions League 1 to 4 days after (assumed) | 3,578 | 0 | 267 | 21 | 26 | 28 |
| New manager | 3,828 | 450 | 494 | 23 | 71 | 71 |
| Control: manager not known | 3,828 | 0 | 432 | 18 | 22 | 73 |
| Relegation within reach | 3,578 | 0 | 295 | 60 | 59 | 18 |

## The Champions League match to come: result

On the **assumption** that the schedule was known four days ahead. The data does not show it.

- 267 matches in which exactly one team would play in the Champions League 1 to 4 days later. Added to the model, the forecast becomes 0.0002 *worse*.
- In the scored seasons such teams won 0.670 points per match (of 1), where 0.701 were expected. The weight is -0.21 (-0.88 to +0.46), the same direction in both seasons and for home and away teams, but in the season before it was +0.07 without any sign of it.
- It is the most plausible of the observed effects and still not distinguishable from chance. As announced, it is not promoted. [What data would be needed](#the-champions-league-match-to-come) is described above.

## New managers

- **Coverage.** 494 matches in which exactly one team has a manager for at most 45 days, 71 teams. In 450 matches (12%) the answer is not known. These gaps are uneven: 161 of 612 matches in the Bundesliga and 177 of 760 in the Premier League, but 1 of 686 in Ligue 1.
- **How it is known.** From the day the source states, at the end of that day. The source is Wikidata as it stood in December 2026, so *when* somebody wrote it down is reconstructed. Why a manager left, and the later end of a spell, are never used.
- **Observed.** The weight is +0.12 (-0.45 to +0.69), about 2 points. In the model: 0.0001 worse. In the season before the weight was negative.
- **What goes along with it.** These teams come from a bad run (form -0.10) and are weaker than average. The rating has just gone down. If it went down too far, they do better than expected with *any* manager. That is regression to the mean, and it would look exactly like this.
- **Missing is not random.** "Manager not known" has a weight of +0.08 by itself, almost as large. An effect that is no larger than that of a gap in the data is no finding.
- An interim manager and one who starts in summer count the same.

## Relegation within reach

- **Coverage.** 295 matches in which it applies to exactly one team and 60 in which it applies to both, 59 teams. All of them lie in 18 weeks of two seasons. No table was unclear.
- **How it is known.** Only from the table of that moment: matches left, and what is still possible in points. No final table and no later decision. "Still possible" is arithmetic. **It is not motivation**: a team above the line, a settled opponent and a rival are not told apart.
- **Observed.** The weight is +0.18 (-0.44 to +0.81), about 3 points, positive in both seasons. In the model: 0.0002 better (-0.0007 to +0.0011).
- **What goes along with it.** Weak teams at the end of the season. What was at stake for their opponents was not measured. They won 0.371 points per match where 0.344 were expected. If the model is a little too hard on weak teams in general, that alone could look like this.
- **What cannot be shown.** Under the rules used here such an effect could not be accepted even if it were real, because all its matches lie in the same few weeks. The rules were not changed for it. More seasons would help, not another method.

### What goes along with each circumstance

Points won per match (1, 0.5, 0) by the team that has it, when the other has not:

| The team with it | Matches | At home | Points expected | Points won | Its form |
| --- | --- | --- | --- | --- | --- |
| Champions League 1 to 4 days before | 213 | 53% | 0.708 | 0.711 | +0.004 |
| Champions League 1 to 4 days after (assumed) | 267 | 47% | 0.701 | 0.670 | +0.007 |
| New manager | 494 | 51% | 0.442 | 0.456 | -0.104 |
| Control: manager not known | 432 | 50% | 0.491 | 0.503 | +0.009 |
| Relegation within reach | 295 | 50% | 0.344 | 0.371 | -0.031 |

## Calibration and scores

| Model | Home | Draw | Away | Slope | Gap of groups | Within the standards |
| --- | --- | --- | --- | --- | --- | --- |
| Elo, core | -0.007 | -0.006 | +0.013 | 0.98 (0.82 to 1.15) | 0.023 | yes |
| Average | -0.006 | -0.007 | +0.013 | 1.09 (0.89 to 1.30) | 0.026 | no |
| Corrected average | -0.006 | -0.006 | +0.012 | 1.10 (0.90 to 1.31) | 0.027 | no |
| Goal model | -0.005 | -0.008 | +0.013 | 1.10 (0.85 to 1.34) | 0.032 | no |

Mean forecast minus frequency, the calibration slope with its 90% interval, and the mean gap of ten groups for the worst outcome. The standards for production are meant for three seasons, so with two this is only an impression: the slopes of the average and of the
corrected average may be as high as 1.30, and the limit is 1.2. In [three seasons](goal-model-evaluation.md#calibration) the average fulfilled them. The correction does not improve calibration.

![Forecast against frequency](charts/context-calibration.svg)

**Scores**, judged by themselves. Lower is better in the first three columns:

| Scores | Score log loss | Total goals | Goal difference | More than two goals: forecast / happened | Most likely score: forecast / right |
| --- | --- | --- | --- | --- | --- |
| Frequencies of earlier seasons | 3.0759 | 0.9361 | 1.0032 | 52.6% / 53.5% | 12.3% / 12.1% |
| Goal model, its own scores | 2.9242 | 0.9129 | 0.8948 | 53.0% / 53.5% | 12.1% / 13.4% |
| Rescaled to the average | 2.9225 | 0.9128 | 0.8930 | 52.9% / 53.5% | 12.4% / 13.0% |
| Rescaled to the corrected average | 2.9230 | 0.9128 | 0.8934 | 52.9% / 53.5% | 12.3% / 13.0% |
| Rescaled to the corrected goal model | 2.9250 | 0.9129 | 0.8955 | 53.0% / 53.5% | 12.1% / 13.6% |

- Rescaling the scores to the **average** makes the exact score 0.0017 better (-0.0037 to +0.0071) and to the **corrected** average 0.0012 (-0.0042 to +0.0067). Neither can be told from chance, and the correction makes it worse, not better.
- **The number of goals does not change** (0.9128 against 0.9129). It cannot, much: rescaling moves probability between home wins, draws and away wins, and says nothing about whether a win is 1-0 or 4-3.
- A better forecast of the outcome is therefore **not** a better forecast of the score.

| Score | Goal model | Rescaled to the average | Rescaled to the corrected average | Happened |
| --- | --- | --- | --- | --- |
| 0-0 | 6.9% | 6.9% | 6.9% | 6.1% |
| 1-0 | 8.8% | 8.8% | 8.8% | 9.4% |
| 0-1 | 7.2% | 7.3% | 7.3% | 6.7% |
| 1-1 | 11.4% | 11.5% | 11.5% | 12.1% |
| 2-1 | 8.2% | 8.2% | 8.2% | 8.7% |
| 2-2 | 4.9% | 4.9% | 4.9% | 5.6% |

As in the goal model, 1-1 and 2-1 happen a little more often than forecast, 0-0 less often. Rescaling neither repairs nor damages that. For outcomes with a probability down to 0.000001, and for all 3,828 matches, the scores are not negative, keep their shares within each outcome, and add up to the three
probabilities within 0.00000001. The largest part that a table up to 20 goals leaves out is 0.000000004.

## Is it right?

- **Calculated again without this package**, with plain SQL and Python: the ratings, form, the Champions League before a match with its two controls, new managers and relegation. They agree in all 3,828 matches. The corrected probabilities agree within 0.0000000000000003, the two weights to six decimals with another
  optimiser, and the gate gives the same -0.000489.
- **That check found one mistake**, in a control. See [below](#mistakes).
- **Changing the future.** On the real data, from 9 March 2024 on: every result became 0-9, 490 later statements about managers were removed, two points decisions disappeared, and five invented ones took 60 points away. All 1,352 forecasts before that day stayed identical to the last digit, with every circumstance, and so did the weights. Of the 525 later ones, 506 changed. The same holds if results are known a day later.
- **Tables** calculated in memory equal those of the application's own code in 1,690 cases, points decisions included.
- **Tests** cover the edges of every circumstance: 4 and 5 days, 45 and 46 days, matches at the same time, unknown managers, missing results, new seasons, points decisions, what is already decided in the table, and the rescaled scores.
- **Repeating** a run gives the same file. All official runs come from one version of the code, and the ledger keeps their settings, weights and checksums.

### What it was run on

- The dataset `d515a4ef` (43,796 rows, unchanged since the [baselines](baseline-evaluation.md)), rules version 3, code of commit `2365460`. The specification is commit `3f128e3`. Runs: entries 345 to 401 of the ledger; 288 to 344 are the first round, before the correction.
- **Settled first**, from the milestone before: the page on goal models says [when they fit more than once a day](goal-model-evaluation.md#when-the-model-fits-more-than-once-a-day), and its report on ablations was drawn again from the stored forecasts. The
  [four matches that Elo starts differently](elo-evaluation.md#four-matches-that-do-not-follow-the-specification) keep their official results; a corrected version with a name of its own is evaluated before the final test.

## Time and memory

| | |
| --- | --- |
| One evaluation of the corrected model, two seasons, base models included | 48 seconds, on several cores |
| The average alone, for comparison | 41 seconds |
| Memory of a run | 209 MB per process |
| Report with 999 shuffles for each of five tests | 36 seconds |
| Numbers to store beside the average | 2, and six recent surprises per team |

No dependency was added. The code is in `research/`, which the application never imports.

## Limits

- **Reconstructed**, in every part. For managers more than for results.
- **Two scored seasons, and one or two for fitting.** The simulation announced beforehand that a true gain of 0.002 from the Champions League alone would be found in 40% of cases.
- **Only what is recorded:** league and Champions League. No domestic cups, no other European competitions, no internationals, no lineups, injuries or travel. This page measures how near a recorded match is, never how tired a team was.
- **Nothing here is a cause.**
- Several circumstances were looked at. Among eight, one with an interval that excludes 0 would have been no surprise. There is none.
- The exploratory numbers describe seasons that later decisions will use again.

### Mistakes

- **"Not in the Champions League" where it was not known yet.** The control `cup-season` said "no" in August, before the first match of that Champions League season, when the data cannot tell who takes part (182 times in two seasons). It should have said "not known". The independent calculation found it. As announced it was corrected, and
  **all runs were made again**. The forecasts of the model, the gate and everything else stayed identical; only this control's record changed, and not even its log loss.
- **The shuffling of three circumstances**, as described above. It decided nothing, and it stays in the report, with its explanation.
- **The first report stopped** at June, which has a single match. Corrected; no forecast was affected.
- The tests did not find the first one because their invented calendar announced all teams on 1 August.

## What follows

By what was written down first:

- **The corrected model is not used**, and there is no second one. `average` stays the strongest model observed, without having been proven better than `elo-seasons`. `elo` stays the primary and `elo-seasons` the secondary reference.
- 2024-25 has still been used 99 times, and 2025-26 never.

Recommended, but not decided:

- **Do not collect more** about managers or grounds for the forecast. Nothing here suggests that it would pay off.
- **Form and circumstances can still be shown to a reader** as facts beside a forecast, as long as the page does not claim that they changed it.
- **Machine learning, if at all, small first.** There is no sign yet of combinations that a more flexible method could use, and the best models lie close together. A logistic regression that learns how to combine the existing forecasts needs only the libraries that are there. Methods like boosted trees would need a new library and
  should only follow if that passes the same gate. Ending without machine learning would be a valid result.
- **Later, with data that does not exist here yet:** lineups and minutes, injuries, transfers, tactics, travel, all competitions, and the first leg of a tie. They stay on the [roadmap](roadmap.md#future-prediction-factors).

## Repeating it

```bash
cd backend
uv sync --locked --group research
uv run --locked --group research python -m research.run context --check             # the same forecasts again? (2022-23 and 2023-24)
uv run --locked --group research python -m research.run context --gate              # the gate
uv run --locked --group research python -m research.run context-factors             # the exploratory variants
uv run --locked --group research python -m research.report context-factors          # tables and charts
uv run --locked --group research python -m research.simulate penalty                # where the 0.1 comes from
```

The settings are in [`context.toml`](../backend/research/experiments/context.toml) and [`context-factors.toml`](../backend/research/experiments/context-factors.toml), the runs in [`research/ledger.jsonl`](../backend/research/ledger.jsonl).
