# Goal models: Poisson and Dixon-Coles

Do models of the goals, alone or averaged with Elo, forecast better than [Elo](elo-evaluation.md)? And what are their forecasts of scores worth? Under the
[rules for every experiment](prediction-evaluation.md) (version 3), on the same 5,765 matches. 2025-26 stays locked.

> Every number here is **reconstructed**: when a result became known is partly an assumption. It is not proven free of leakage.
> Nothing here changes the live application.

**Expected goals** on this page are what a model forecasts from earlier *scores*. They are not xG, which is measured from shots. This project has no data on shots.

## What was decided beforehand

This section and the code were committed before any goal model was scored on a real match.

### The model

Each team's goals follow a Poisson distribution whose mean is made of a few numbers. With *x* = 1, or 0 on neutral ground:

- middle = average + rate of the competition + (openness of the home team + openness of the away team) / 2
- apart = home advantage x *x* + strength of the home team - strength of the away team
- expected goals of the home team = exp(middle + apart / 2), of the away team = exp(middle - apart / 2)

**Attack** is (strength + openness) / 2 and **defence** is (strength - openness) / 2. So the model with one strength per team is the same model with openness 0, and "are attack and defence worth
separating?" becomes "is openness worth having?".

| Variant | Adds | Why | Values tried |
| --- | --- | --- | --- |
| `goals-rates` | Goals of each competition, home advantage. All teams are the same | The simplest | - |
| `goals-strength` | One strength per team | Opponents matter | How far teams differ: 0.2, 0.3, 0.4, 0.5, 0.6, 0.8 |
| `goals-decay` | A match counts half as much after every half-life | Teams change | 180, 270, 365, 540, 730, 1,095 days. Dixon and Coles (1997) found about a year for English leagues |
| `goals-seasons` | A lower middle value for teams that have just joined their league, and for teams of other leagues in the Champions League | Elo's core overrated promoted teams | Promoted 0, 0.15, 0.3, 0.45, 0.6 lower. Other leagues 0, 0.2, 0.4, 0.6 |
| `goals-attack` | Openness: attack and defence | Some teams see many goals at both ends | How far teams differ: 0, 0.1, 0.2, 0.3, 0.4 |
| `goals-dixon-coles` | The correction of low scores. **The complete goal model** | Independent goals give too few draws | *rho* from -0.2 to 0.2, fitted |
| `average` | The mean of the probabilities of the core `elo` and the complete goal model, half each | Different mistakes may cancel | No weight is fitted |

A strength of 0.4 means about 1.5 times the goal ratio of an average team.

- **Shared by all leagues.** There is one scale of strengths. Only the Champions League links the leagues, 109 to 162 matches a season. No ranking from outside is used. Each competition has its own number of goals,
  assumed to differ by about 10%. Home advantage is one number, because Elo gained nothing from one for each competition.
- **2020-21** was mostly played without spectators, so its home advantage is a number of its own that no forecast uses.
- **Neutral ground:** the finals of the Champions League only, as for Elo. Other matches may have been moved. The data does not say so, and nothing is assumed.
- **Which results count** is decided by the [data policy](historical-data-access.md#what-a-match-may-be-used-for): goals after 90 minutes, without extra time and penalties, and no awarded, disputed or missing results.

### Teams that are new, return or are unknown

- Every strength is pulled towards a middle value: 0 for a team that was in its league last season, lower for one that has just joined, and lower for teams from other leagues. With few results a team stays near it. When its
  results are old, it returns there. So nothing special happens between two seasons, and a team that returns keeps what is still worth something.
- How much lower is learned from teams that joined in *earlier* seasons. What a team did later is never used for its start.
- A team without any result has exactly the middle value. This holds from the first match on, also when a match is forecast before the list of teams of its season counts as known. (Four Elo forecasts got that wrong, see
  [there](elo-evaluation.md#four-matches-that-do-not-follow-the-specification).)

### The correction of Dixon and Coles

With means *h* and *a*, the probabilities of four scores are multiplied: 0-0 by 1 - *h a rho*, 0-1 by 1 + *h rho*, 1-0 by 1 + *a rho*, 1-1 by 1 - *rho*. What two of them lose the other two win, so nothing has to be normalised and
the expected goals stay. With *rho* = 0 nothing changes. If a value would make a probability negative, the nearest allowed one is used for that match.

Home, draw and away are sums over the complete distribution, not over a table that ends at some score. The means are limited to 0.02 to 10 goals, far outside anything expected; a match where that happens is marked.

### Fitting

- **When.** Before the first forecast of each day (UTC), to every result known by then. Again on the same day only if the level assumed for a team without a history has changed ([exactly](#when-the-model-fits-more-than-once-a-day)). This was fixed here and is the same in the scored season: it is taking note of results, not choosing anything.
- **What.** The largest value of the weighted Poisson likelihood minus the squared distance of each number from its middle value, divided by twice its assumed variance. Such a function has exactly one maximum. Without the second part it
  would have none: adding the same to all strengths changes no forecast.
- **How.** Newton's method with exact derivatives, from the solution of the day before. A step that does not help is halved. It ends when no number moves by more than 0.000001, or after 50 steps.
- **If it fails,** the numbers of the last successful fit are used, the forecast is marked `fit-failed`, and the match is scored like any other.
- **Settings** are chosen for each fold on the seasons before it, one after the other until none changes, by the log loss of the *outcomes* that the model would have forecast in the order of time. Openness and *rho* come after that, by the
  log loss of the *scores*, because they are about how many goals fall. Switching on a part costs 1 in the summed log loss, as for Elo.

### Comparisons

Three chains share the 5%, so each interval is at 98.33%. In a chain a comparison counts only if all before it were accepted.

1. **The complete goal model** against `elo` (the primary reference), `elo-seasons`, the calibrated original algorithm, and the original with meetings.
2. **The average** against the same four, then against the complete goal model.
3. **Each part** against the model before it, from `goals-strength` to the complete model.

**What follows is decided now:**

- The *average* is recommended if it is accepted against both Elo models and both originals, and, should the goal model have passed its own chain as well, also against the goal model. Otherwise the simpler one wins.
- The *complete goal model* is recommended if its whole chain is accepted and the average is not recommended.
- Otherwise **`elo` stays the primary reference** and `elo-seasons` the secondary one. Beating only the original algorithm is not enough for anything.
- The third chain does not decide which model forecasts outcomes. It says which parts are proven. For *showing scores* beside Elo, its last accepted model is the one to look at first.
- No variant is added and no list of values is changed after the first results. An error in the code would be corrected, reported here, and everything run again.

So every model that can be recommended has announced comparisons with all four references. One gap cannot be closed any more: the core `elo` was only compared with the original algorithm in an exploratory way. Announcing it now, with the result
known, would prove nothing. Only the final test can.

**What this can show.** In invented seasons with three chains, families without any real improvement were accepted in 0% to 3.4% of cases, depending on how errors are related. The intended rate is 2.5%, and it is
[not guaranteed](prediction-evaluation.md#how-often-is-the-whole-procedure-wrong). A true improvement of 0.02 is found in 10% to 77% of cases, one of 0.01 in at most 4%, and one of 0.004 by a single part in 6% to 36%. So "not
established" will often mean "too small to see here", not "worthless".

**Fewer looks at 2024-25.** Everything is first run on 2022-23 and 2023-24, where errors can be found. Then comes one batch with 2024-25. A chain ends at its first refusal, because nothing after it can count. The other assumptions about time are run on
2024-25 only for a comparison that has passed every other rule; for all variants they are run on the first two seasons.

**Exploratory:** everything else. Parts of the matches, calibration by group, all measures of scores, how different the models are, and three ablations on the first two seasons only (no home advantage, no rates of competitions, no Champions League results to
link the leagues).

## Results

5,765 matches: 44.1% home wins, 24.7% draws, 31.2% away wins. Lower is better for the three scores; a slope of 1 is right, above 1 is too cautious. Each line that starts with + adds one part to the line before.

| Model | Log loss | Brier | RPS | Accuracy | Slope | Seconds |
| --- | --- | --- | --- | --- | --- | --- |
| Elo | 0.9833 | 0.5862 | 0.2006 | 53.0% | 0.96 | 4 |
| Elo + seasons | 0.9795 | 0.5833 | 0.1993 | 53.5% | 0.95 | 5 |
| Original, with meetings | 1.0326 | 0.6189 | 0.2167 | 51.5% | 1.85 | 9 |
| Original, calibrated | 1.0233 | 0.6099 | 0.2119 | 51.6% | 1.09 | 23 |
| Goals, without teams | 1.0699 | 0.6473 | 0.2307 | 44.1% | 0.39 | 6 |
| + strength | 0.9858 | 0.5873 | 0.2014 | 52.7% | 1.06 | 31 |
| + time | 0.9804 | 0.5836 | 0.1996 | 53.2% | 1.12 | 46 |
| + seasons | 0.9795 | 0.5830 | 0.1992 | 53.4% | 1.11 | 64 |
| + attack and defence | 0.9790 | 0.5827 | 0.1993 | 53.4% | 1.11 | 76 |
| + Dixon-Coles (complete) | 0.9782 | 0.5824 | 0.1992 | 53.4% | 1.10 | 75 |
| Average of Elo and goals | 0.9773 | 0.5819 | 0.1988 | 53.5% | 1.08 | 76 |

**In short:**

- **Elo stays the reference.** Neither the goal model nor the average passed all the comparisons that were set beforehand.
- The average has the lowest log loss, and it is **proven better than the core `elo`**. It is not proven better than `elo-seasons`. ("Proven" means: accepted by our rules, on reconstructed data.)
- The complete goal model forecasts outcomes about as well as Elo. It is not proven better than either version.
- Of its parts, only the strength of the teams is proven.
- What goal models add is a forecast of the *score*. There they are clearly better than the original algorithm (exploratory).

### The comparisons

Fourteen were announced. Each chain ends at its first refusal, so only five were made. The improvement is in log loss per match.

| Chain | Model | Against | Improvement | Interval (98.33%) | Better in | Decision |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Goals, complete | Elo | +0.0050 | -0.0040 to +0.0141 | 3 of 3 | not accepted: interval above zero, Premier League not worse |
| 2 | Average of Elo and goals | Elo | +0.0060 | +0.0014 to +0.0106 | 3 of 3 | **accepted** |
| 2 | Average of Elo and goals | Elo + seasons | +0.0022 | -0.0041 to +0.0086 | 3 of 3 | not accepted: interval above zero |
| 3 | Goals: strength | Goals, without teams | +0.0841 | +0.0363 to +0.1319 | 3 of 3 | **accepted** |
| 3 | Goals: time | Goals: strength | +0.0054 | -0.0069 to +0.0177 | 3 of 3 | not accepted: interval above zero, Premier League not worse |

![The five comparisons with their intervals](charts/goals-comparisons.svg)

- **"Premier League not worse"** failed although the complete goal model is 0.0021 better than Elo there: the interval still allows it to be more than 0.01 worse.
- **Average against `elo-seasons`:** every other rule is passed, only the interval reaches below zero. If the advantage of 0.0022 is real, showing it needs about eight times as many matches.
- With the other assumptions about when results were known, both accepted improvements move by at most 0.0001.
- All the other differences are exploratory. They cannot support a decision, including the clear ones against the original algorithm:

| Model | Against | Improvement | 95% (exploratory) |
| --- | --- | --- | --- |
| Goals, complete | Elo + seasons | +0.0013 | -0.0041 to +0.0067 |
| Goals, complete | Original, with meetings | +0.0544 | +0.0311 to +0.0777 |
| Goals, complete | Original, calibrated | +0.0450 | +0.0169 to +0.0732 |
| Average of Elo and goals | Original, with meetings | +0.0553 | +0.0322 to +0.0784 |
| Average of Elo and goals | Original, calibrated | +0.0460 | +0.0180 to +0.0739 |
| Average of Elo and goals | Goals, complete | +0.0009 | -0.0022 to +0.0040 |
| Goals: seasons | Goals: time | +0.0009 | -0.0009 to +0.0027 |
| Goals: attack and defence | Goals: seasons | +0.0005 | -0.0006 to +0.0017 |
| Goals, complete | Goals: attack and defence | +0.0007 | -0.0005 to +0.0019 |

### By competition and season

Log loss. Exploratory: single competitions and seasons are small.

|  | Matches | Original, calibrated | Elo | Elo + seasons | Goals: strength | Goals, complete | Average of Elo and goals |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Bundesliga | 917 | 1.0260 | 1.0048 | 0.9941 | 1.0034 | 0.9945 | 0.9961 |
| Champions League | 437 | 1.0322 | 0.9180 | 0.9170 | 0.9082 | 0.9108 | 0.9110 |
| La Liga | 1,140 | 1.0301 | 0.9786 | 0.9790 | 0.9792 | 0.9773 | 0.9752 |
| Ligue 1 | 991 | 1.0242 | 1.0009 | 0.9970 | 1.0005 | 0.9969 | 0.9958 |
| Premier League | 1,140 | 1.0067 | 0.9714 | 0.9689 | 0.9837 | 0.9693 | 0.9658 |
| Serie A | 1,140 | 1.0267 | 0.9923 | 0.9879 | 0.9971 | 0.9847 | 0.9851 |
| 2022-23 | 1,951 | 1.0244 | 0.9904 | 0.9875 | 0.9943 | 0.9887 | 0.9851 |
| 2023-24 | 1,877 | 1.0203 | 0.9765 | 0.9725 | 0.9763 | 0.9712 | 0.9714 |
| 2024-25 | 1,937 | 1.0251 | 0.9827 | 0.9783 | 0.9864 | 0.9746 | 0.9752 |

The average is better than the core `elo` in every line. Against `elo-seasons` it is better in all but the Bundesliga.

### Calibration

The [standards for production](prediction-evaluation.md#what-a-model-for-production-must-fulfil), on the three folds and in the Premier League:

- **Average: fulfilled.** Slope 1.08 (0.96 to 1.19) and 1.00 in the Premier League; mean gap of ten groups at most 0.024.
- **Complete goal model: not fulfilled.** Its slope of 1.10 may be up to 1.24, and the limit is 1.2. Its forecasts are a little too cautious. All other standards are met.
- The third column, the final test, has not been touched.

| Model |  | Mean forecast | Frequency | Mean gap of ten groups | Named | Right when named |
| --- | --- | --- | --- | --- | --- | --- |
| Elo | home | 43.9% | 44.1% | 1.8% | 3,675 | 54.7% |
| Elo | draw | 24.5% | 24.7% | 2.0% | 0 | - |
| Elo | away | 31.6% | 31.2% | 2.0% | 2,090 | 50.0% |
| Goals: attack and defence | home | 44.5% | 44.1% | 2.2% | 3,711 | 54.8% |
| Goals: attack and defence | draw | 23.1% | 24.7% | 1.9% | 0 | - |
| Goals: attack and defence | away | 32.4% | 31.2% | 2.5% | 2,054 | 50.8% |
| Goals, complete | home | 44.0% | 44.1% | 2.0% | 3,711 | 54.8% |
| Goals, complete | draw | 24.2% | 24.7% | 1.5% | 0 | - |
| Goals, complete | away | 31.8% | 31.2% | 2.3% | 2,054 | 50.8% |
| Average of Elo and goals | home | 44.0% | 44.1% | 1.5% | 3,755 | 54.6% |
| Average of Elo and goals | draw | 24.3% | 24.7% | 1.6% | 0 | - |
| Average of Elo and goals | away | 31.7% | 31.2% | 2.4% | 2,010 | 51.4% |

![Forecast against frequency, for Elo and the complete goal model](charts/goals-calibration.svg)

No model ever calls a draw the likeliest outcome.

## What each part adds

### Team strength

Proven, and by far the largest step (+0.0841). With one strength per team the model is close to the core of Elo (0.9858 and 0.9833), although one sees only goals and the other only wins, draws and losses.

### Attack and defence

- **For the outcome: nothing shown** (+0.0005, exploratory). Who wins depends on the difference between the teams, and one number per team is enough for that.
- **For the score: probably useful.** Score log loss +0.0070 (+0.0003 to +0.0138), and the forecast of the *number* of goals improves about as much as through team strengths (0.9187 to 0.9115 in the table below).
- Openness was switched on in all three folds, each time with the same value.

| Team | Strength | Attack | Defence |
| --- | --- | --- | --- |
| Arsenal FC | +0.92 | +0.41 | +0.51 |
| Paris Saint-Germain FC | +0.91 | +0.52 | +0.39 |
| FC Bayern München | +0.89 | +0.53 | +0.36 |
| FC Barcelona | +0.87 | +0.59 | +0.28 |
| FC Internazionale Milano | +0.86 | +0.41 | +0.45 |
| Liverpool FC | +0.81 | +0.44 | +0.37 |
| Real Madrid CF | +0.80 | +0.47 | +0.33 |
| Manchester City FC | +0.76 | +0.43 | +0.33 |
| Ipswich Town FC | -0.64 | -0.32 | -0.32 |
| Southampton FC | -0.78 | -0.44 | -0.34 |
| Real Valladolid CF | -0.99 | -0.48 | -0.51 |

The state after the last match of 2024-25. Attack and defence go together: good teams are good at both. Clubs of different leagues can be compared only roughly, and this says nothing about today.

### Time

![Log loss for each half-life, by the seasons fitted on](charts/goals-half-life.svg)

- Counting old matches less helped in all three seasons, but it is **not proven** (+0.0054, -0.0069 to +0.0177).
- The best half-life was 365, 180 and 270 days. Everything between half a year and a year is nearly the same: it differs by less than 0.001 in the seasons fitted on. So the data says "months, not years", and no more than that.
- With three years, or with no forgetting at all, the model gets worse.

### New seasons and promoted teams

Points per match (a draw counts a half) more or less than expected. Below zero: overrated.

| Results known of the promoted team | Matches | Elo | Elo + seasons | Goals: strength | Goals: time | Goals, complete | Average |
| --- | --- | --- | --- | --- | --- | --- | --- |
| all | 1,365 | -0.044 | +0.003 | -0.026 | -0.033 | -0.001 | -0.022 |
| first match | 39 | -0.198 | -0.115 | -0.190 | -0.203 | -0.112 | -0.155 |
| after 1 to 4 | 156 | -0.081 | -0.011 | -0.050 | -0.061 | -0.001 | -0.041 |
| after 5 to 9 | 175 | -0.071 | -0.012 | -0.039 | -0.043 | -0.003 | -0.037 |
| after 10 to 19 | 367 | -0.023 | +0.026 | +0.002 | -0.006 | +0.023 | -0.000 |
| after 20 or more | 628 | -0.029 | +0.005 | -0.023 | -0.027 | -0.007 | -0.018 |

- Teams that have just joined are assumed to be 0.45 to 0.6 weaker. That rates them right on average, as `elo-seasons` does. In the whole it is +0.0009, which shows nothing.
- Like Elo, the model overrates them in their very first match (39 matches).
- The lower level for teams of other leagues was never chosen.

### Home advantage, competitions, the Champions League

Three ablations of the complete goal model, on the first two seasons only. Exploratory.

| Without | Log loss | Worse by | 95% |
| --- | --- | --- | --- |
| nothing (complete) | 0.9801 | | |
| home advantage | 0.9960 | +0.0160 | +0.0034 to +0.0285 |
| the rates of the competitions | 0.9798 | -0.0003 | -0.0015 to +0.0010 |
| Champions League results | 0.9803 | +0.0003 | -0.0054 to +0.0060 |

- **Home advantage** is needed. It multiplies the ratio of the goals by about 1.2.
- **Rates of competitions** do nothing for the outcome. They help the forecast of scores by 0.0005, which is nothing either.
- **Champions League results** are the only link between the leagues. Without them the Champions League itself is forecast worse (0.9236 instead of 0.9058, 250 matches), the leagues are not.

### Dixon-Coles

| Score | Independent goals | With Dixon-Coles | Happened |
| --- | --- | --- | --- |
| 0-0 | 6.2% | 6.8% | 6.0% |
| 1-0 | 9.2% | 8.7% | 9.4% |
| 0-1 | 7.7% | 7.2% | 6.9% |
| 1-1 | 10.8% | 11.4% | 11.9% |
| 2-0 | 7.4% | 7.4% | 6.7% |
| 0-2 | 5.2% | 5.2% | 5.3% |
| 2-1 | 8.2% | 8.2% | 8.6% |
| 1-2 | 6.9% | 6.9% | 6.9% |
| 2-2 | 4.9% | 4.9% | 5.6% |

![How often common scores were forecast and happened](charts/goals-scores.svg)

- **Not established.** Outcomes +0.0007 (-0.0005 to +0.0019), scores +0.0002 (-0.0019 to +0.0023).
- *rho* is small: -0.059, -0.039 and -0.049. It never came near a bound.
- **It repairs the number of draws, but not for the right reason.** Independent goals give 23.1% draws, the correction 24.2%, and 24.7% happened. It moves 1-1 and 0-1 closer to what happened, but 0-0 and 1-0 further away. What is
  missing are more goals in draws: 1-1 and 2-2, not 0-0.
- The correction works as published: only these four scores change, and the expected goals stay.

## Forecasts of scores

**Exploratory.** Whole distributions are judged. *Score log loss* is the log loss of the exact score. *Total goals* and *goal difference* are ranked probability scores, which forgive being close. Lower is better.

| Model | Score log loss | Total goals | Goal difference | Most likely score: forecast | right |
| --- | --- | --- | --- | --- | --- |
| Frequencies of earlier seasons | 3.0753 | 0.9358 | 1.0116 | 12.3% | 11.9% |
| Original, with meetings | 3.0166 | 0.9299 | 0.9657 | 11.6% | 12.2% |
| Goals, without teams | 3.0621 | 0.9287 | 1.0116 | 11.7% | 11.9% |
| Goals: strength | 2.9453 | 0.9204 | 0.9076 | 11.8% | 12.5% |
| Goals: time | 2.9363 | 0.9186 | 0.9018 | 11.8% | 12.6% |
| Goals: seasons | 2.9362 | 0.9187 | 0.9018 | 11.7% | 12.7% |
| Goals: attack and defence | 2.9291 | 0.9115 | 0.9013 | 11.8% | 12.8% |
| Goals, complete | 2.9289 | 0.9115 | 0.9012 | 12.1% | 13.1% |

- **A likely score is still unlikely.** The most likely score of the complete goal model has a probability of 12.1% on average, and it was right in 13.1% of matches. Always giving the most frequent score is right in 11.9%. If the
  application shows a score, it should show such a probability with it.
- **The number of goals is hard to forecast.** More than two goals: 53.4% forecast, 53.9% happened. From the lowest tenth (41% forecast, 39% happened) to the highest (68% and 69%) that is well calibrated, but most matches are in between.
- **Low scores** (0-0, 1-0, 0-1, 1-1 together): 34.0% forecast on average, 34.2% happened.
- **Goals vary as a Poisson distribution says**, slightly less (0.96 and 0.97, where 1 is right). There is no sign that a distribution with more variation is needed.
- The distributions are complete. A table up to 20 goals per team leaves out at most 0.000000004.

Expected and scored goals of the complete model:

|  | Matches | Home: expected | scored | Away: expected | scored |
| --- | --- | --- | --- | --- | --- |
| Bundesliga | 917 | 1.74 | 1.77 | 1.41 | 1.41 |
| Champions League | 437 | 1.66 | 1.75 | 1.35 | 1.35 |
| La Liga | 1,140 | 1.42 | 1.46 | 1.15 | 1.13 |
| Ligue 1 | 991 | 1.54 | 1.51 | 1.24 | 1.31 |
| Premier League | 1,140 | 1.64 | 1.65 | 1.32 | 1.37 |
| Serie A | 1,140 | 1.49 | 1.40 | 1.20 | 1.18 |
| 2022-23 | 1,951 | 1.55 | 1.56 | 1.26 | 1.22 |
| 2023-24 | 1,877 | 1.58 | 1.60 | 1.24 | 1.29 |
| 2024-25 | 1,937 | 1.57 | 1.53 | 1.29 | 1.33 |

Serie A had fewer goals than expected, the Champions League more. Away goals grew from season to season, and the model follows late.

## Are the average's two halves different?

| Elo and the complete goal model | |
| --- | --- |
| Mean difference of a probability | 4.0 percentage points |
| Same likeliest outcome | 90.1% of matches |
| Correlation of their losses | 0.94 |

- They are similar, not the same. The mean of their two log losses is 0.9808, the log loss of their mean 0.9773. So their mistakes partly cancel.
- Part of the advantage over the core `elo` is something that `elo-seasons` has as well: a better start for new teams (0.9824 to 0.9572 there). In league matches without a promoted team the average is ahead of both versions by about the same (0.9947,
  0.9972 and 0.9974). That was looked at afterwards.
- The half was not chosen by trying. No other weight was tried, nor an average with `elo-seasons`.

|  | Matches | Original, calibrated | Elo | Elo + seasons | Goals: strength | Goals, complete | Average of Elo and goals |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Leagues, matchdays 1 to 5 | 728 | 1.0915 | 0.9865 | 0.9660 | 0.9813 | 0.9727 | 0.9747 |
| Leagues, matchdays 6 to 19 | 2,037 | 1.0121 | 0.9825 | 0.9820 | 0.9894 | 0.9836 | 0.9793 |
| Leagues, matchday 20 and later | 2,563 | 1.0113 | 0.9941 | 0.9921 | 0.9975 | 0.9871 | 0.9877 |
| A team without a result this season | 195 | 1.3541 | 0.9345 | 0.9050 | 0.9206 | 0.9084 | 0.9173 |
| A team new to the data | 856 | 1.0129 | 0.9824 | 0.9544 | 0.9603 | 0.9523 | 0.9572 |
| League match without a promoted team | 3,889 | 1.0291 | 0.9972 | 0.9974 | 1.0033 | 0.9965 | 0.9947 |
| Champions League, groups and league phase | 336 | 1.0293 | 0.9025 | 0.9013 | 0.8872 | 0.8902 | 0.8926 |
| Champions League, knockout rounds | 101 | 1.0417 | 0.9697 | 0.9692 | 0.9783 | 0.9794 | 0.9724 |

**The average has no scores of its own.** Its probabilities of home, draw and away are not those of the goal model's table of scores, so showing both side by side would contradict itself. If it were ever used, the table could be adjusted: every score that is a home win
is multiplied by (home probability of the average / that of the goal model), and the same for draws and away wins. Then both agree. The expected goals must then be computed from the adjusted table. That is a suggestion. It has not been built or evaluated here.

## What was fitted

| Model | Scored | Teams differ | Half-life (days) | Promoted lower | Other leagues lower | Openness | rho |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Goals: strength | 2022-23 | 0.6 | - | 0 | 0 | 0 | - |
| Goals: strength | 2023-24 | 0.5 | - | 0 | 0 | 0 | - |
| Goals: strength | 2024-25 | 0.5 | - | 0 | 0 | 0 | - |
| Goals: time | 2022-23 | 0.6 | 365 | 0 | 0 | 0 | - |
| Goals: time | 2023-24 | 0.6 | 180 | 0 | 0 | 0 | - |
| Goals: time | 2024-25 | 0.6 | 270 | 0 | 0 | 0 | - |
| Goals: seasons | 2022-23 | 0.5 | 365 | 0.6 | 0 | 0 | - |
| Goals: seasons | 2023-24 | 0.5 | 180 | 0.45 | 0 | 0 | - |
| Goals: seasons | 2024-25 | 0.6 | 270 | 0.45 | 0 | 0 | - |
| Goals, complete | 2022-23 | 0.5 | 365 | 0.6 | 0 | 0.2 | -0.059 |
| Goals, complete | 2023-24 | 0.5 | 180 | 0.45 | 0 | 0.2 | -0.039 |
| Goals, complete | 2024-25 | 0.6 | 270 | 0.45 | 0 | 0.2 | -0.049 |

- *Teams differ*: the assumed standard deviation of strengths. "Without teams" has no setting.
- **Every fit converged**: 632 for the last season's settings alone, none failed, with at most 5 steps. No forecast needed the fallback, and no expected goals came near a limit (0.51 to 4.15).
- 36 matches had a team without any earlier result. They have forecasts like all others and are scored.

## Is it right?

- **Calculated again without this package**, with plain SQL, separate attack and defence numbers and another optimiser, for 2022-23 and 2023-24 (`goals-strength`, `goals-attack`, `goals-dixon-coles`): the same log loss to six decimals, and *rho* -0.05937 instead of
  -0.059368. All probabilities agree within 0.0000007, except for one match, which is explained below.
- **Changing the future:** on the real data everything from the middle of 2023-24 on was changed, results and labels. All 940 to 942 earlier forecasts and the fitted numbers stayed identical, and nearly all later forecasts changed. Checked for the complete goal
  model and the average, under all three assumptions about time.
- **Invented leagues** with known numbers: strengths, openness, home advantage and *rho* are found again. Derivatives agree with numerical ones.
- **The average** is exactly the mean of the two stored forecasts, in all matches.
- **Tests** also cover matches at the same time, unknown teams, neutral ground, missing and disputed results, a fit that fails, extreme expected goals, and that the order of the results does not matter.
- **Repeating** a run gives the same file.
- The references are the same as in the [Elo evaluation](elo-evaluation.md), to the last digit.

## Time and memory

| | |
| --- | --- |
| Complete evaluation of the complete goal model, three seasons, settings included | 75 seconds, on several cores |
| Memory of a run | 233 MB per process, 410 MB for the report |
| One fit to 7,700 results and 200 teams, starting from the day before | 6 ms (from nothing: 22 ms) |
| One forecast, once fitted | 0.03 ms |
| Numbers to store for a fitted model | about 5 KB |
| Elo, for comparison | 4 seconds, no libraries for a forecast |

Fitting needs NumPy and SciPy, which the application does not have (93 MB installed). A *forecast* needs only the few stored numbers and Python's own `math`. So a daily fit outside the application would be enough. Nothing about that is decided, and nothing was
added to the dependencies.

## Limits and mistakes

- **Reconstructed**, and no price of a bookmaker or other forecast of that time was available for comparison.
- **2024-25 is not unseen.** The models were chosen by someone who knew the Elo results for it. The ledger now counts 99 uses: 25 decisions, 23 exploratory, 30 sensitivity runs and 21 identical repeats. This milestone added 27 of them: 7, 8, 6 and 6.
- **Fitting is not strictly once a day,** which this page first said. [What happens](#when-the-model-fits-more-than-once-a-day) uses nothing from the future, and the official results stay.
- **The report on the ablations stopped before its charts.** Two charts expected models that are not in that family. Its numbers were complete. Corrected on 30 December 2026: the report was made again from the stored forecasts,
  without fitting anything, and its numbers have the same checksum as before.
- Elo was compared with the original algorithm in an exploratory way only. That gap stays.
- Neutral grounds other than finals are not known. Neither are missing players, managers, rest or transfers.
- "Not established" often means "too small to see here". The simulations said so beforehand.

## What follows

By the rule that was written down first:

- **`elo` stays the primary reference and `elo-seasons` the secondary one.** Neither is chosen for the application.
- **For showing scores**, the third chain points to `goals-strength`, its last proven model. The exploratory numbers favour the model with attack and defence for that purpose.

Not part of the rule, but worth deciding before the next models:

- The average is the only model that was proven better than the primary reference. It would be sensible to announce it as one more reference next time, so that a new model has to beat the best that is known and not only the simplest.
- Contextual information and machine learning remain to be examined. The four best models see only earlier results and end within 0.006 of each other, so more of the same is unlikely to bring much.

## Repeating it

```bash
cd backend
uv sync --locked --group research
uv run --locked --group research python -m research.run goals --check                   # the same forecasts again? (first two seasons)
uv run --locked --group research python -m research.run goals-without                   # the ablations
uv run --locked --group research python -m research.run elo-entry                       # the four matches of Elo
uv run --locked --group research python -m research.report goals --confirm              # tables and charts; counts as a look at 2024-25
uv run --locked --group research python -m research.simulate acceptance                 # how often the rules are wrong
```

The runs, the fitted numbers, the comparisons and the hashes of all forecasts are in [`research/ledger.jsonl`](../backend/research/ledger.jsonl), the settings in
[`research/experiments/goals.toml`](../backend/research/experiments/goals.toml).

## When the model fits more than once a day

The rule that the code follows, and that belongs to every official result above:

1. Before a match is forecast, its two teams get their assumed level if the list of teams of that season is not known yet.
2. If that changes the level of one of them, or if the day (UTC) is another one than at the last fit, the model fits to all results known at that cutoff.

The first condition is only met on the first evening of a Champions League season, whose matches are forecast up to two hours before the list of teams counts as known. Checked for the forecasts of 2022-23 and 2023-24, with the
seasons before them:

| Evening | Fits | Cutoffs (UTC) |
| --- | --- | --- |
| 19 October 2020 | 2 | 16:30, 22:00 |
| 13 September 2021 | 3 | 18:00, 22:00 twice |
| 5 September 2022 | 2 | 16:30, 22:00 |
| 18 September 2023 | 4 | 16:30, 22:00 three times |

- On all other of the 626 and 834 days there was exactly one fit. **None of the results used was known only at or after its cutoff.**
- Fits at the same cutoff use the same results. They differ in the assumed level of a newcomer that has just been met, so the matches of that evening get slightly different strengths, in the fixed order of their names.
- Whether a model for the application should place all teams of an evening first and then fit once is decided before the final test. It would be another model with its own name, never a silent change of this one.
