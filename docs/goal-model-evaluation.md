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

- **When.** Before the first forecast of each day (UTC), to every result known by then. This was fixed here and is the same in the scored season: it is taking note of results, not choosing anything.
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

