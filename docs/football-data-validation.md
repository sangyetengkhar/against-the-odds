# Football data validation

What was checked in the six imported seasons of the six competitions, against what, and what is still
open. Checked on 26 and 27 December 2026. The data and its rules are described in
[football data foundation](football-data-foundation.md).

Two different questions:

- **Consistent**: do the files agree with themselves and with the rules? `python -m app.canonical.report`
  answers this at any time.
- **Accurate**: does someone else say the same? That was checked once, by hand and with throwaway scripts,
  against the sources below. Nothing was copied from them into the matches the application would use.

This is not a complete independent verification: much of it compares openfootball with Wikipedia, which
may go back to the same published results, and some facts were not checked at all
([not verified](#not-verified)).

## Sources used for comparison

| Source | Compared | How independent |
| --- | --- | --- |
| Wikipedia season pages (CC BY-SA) | Final tables, result grids, Champions League matches with kick-off times | Written by other people, but both may go back to the same published results |
| Official regulations, rulings and draw pages (leagues, UEFA, FIGC, CONI, DFB) | Rules, points decisions, rulings, groups | Primary |
| UEFA match reports | Two disputed results | Primary |
| OpenLigaDB (ODbL, validation only) | Bundesliga in all six seasons; Champions League from 2023-24 | **Not independent** for the Bundesliga: openfootball also keeps files copied from it |

## Result by season

Matches: with a result / in the season. Every season passes the consistency check: full number of matches,
all results, tables that add up, and every qualified team in the next round.

| Competition | Season | Matches | By ruling | Half-time stated + derived | Winner | Table and results against Wikipedia |
| --- | --- | ---: | ---: | ---: | --- | --- |
| Premier League | 2020-21 | 380 / 380 | 0 | 350 + 30 | Manchester City FC | equal |
| Premier League | 2021-22 | 380 / 380 | 0 | 358 + 22 | Manchester City FC | equal |
| Premier League | 2022-23 | 380 / 380 | 0 | 357 + 23 | Manchester City FC | equal |
| Premier League | 2023-24 | 380 / 380 | 0 | 369 + 11 | Manchester City FC | equal |
| Premier League | 2024-25 | 380 / 380 | 0 | 364 + 16 | Liverpool FC | equal |
| Premier League | 2025-26 | 380 / 380 | 0 | 353 + 27 | Arsenal FC | equal |
| La Liga | 2020-21 | 380 / 380 | 0 | 350 + 30 | Club Atlético de Madrid | equal |
| La Liga | 2021-22 | 380 / 380 | 0 | 337 + 43 | Real Madrid CF | equal |
| La Liga | 2022-23 | 380 / 380 | 0 | 354 + 26 | FC Barcelona | equal |
| La Liga | 2023-24 | 380 / 380 | 0 | 349 + 31 | Real Madrid CF | equal |
| La Liga | 2024-25 | 380 / 380 | 0 | 359 + 21 | FC Barcelona | equal |
| La Liga | 2025-26 | 380 / 380 | 0 | 365 + 15 | FC Barcelona | equal |
| Bundesliga | 2020-21 | 306 / 306 | 0 | 288 + 18 | FC Bayern München | equal |
| Bundesliga | 2021-22 | 306 / 306 | 1 | 289 + 16 | FC Bayern München | equal |
| Bundesliga | 2022-23 | 306 / 306 | 0 | 291 + 15 | FC Bayern München | equal |
| Bundesliga | 2023-24 | 306 / 306 | 0 | 293 + 13 | Bayer 04 Leverkusen | equal |
| Bundesliga | 2024-25 | 306 / 306 | 1 | 283 + 22 | FC Bayern München | equal |
| Bundesliga | 2025-26 | 306 / 306 | 0 | 294 + 12 | FC Bayern München | equal |
| Serie A | 2020-21 | 380 / 380 | 1 | 360 + 19 | FC Internazionale Milano | equal |
| Serie A | 2021-22 | 380 / 380 | 0 | 358 + 22 | AC Milan | equal |
| Serie A | 2022-23 | 380 / 380 | 0 | 360 + 20 | SSC Napoli | equal; places 17 and 18 undecided here |
| Serie A | 2023-24 | 380 / 380 | 0 | 350 + 30 | FC Internazionale Milano | equal |
| Serie A | 2024-25 | 380 / 380 | 0 | 352 + 28 | SSC Napoli | equal |
| Serie A | 2025-26 | 380 / 380 | 0 | 344 + 36 | FC Internazionale Milano | equal |
| Ligue 1 | 2020-21 | 380 / 380 | 0 | 354 + 26 | Lille OSC | equal |
| Ligue 1 | 2021-22 | 380 / 380 | 0 | 356 + 24 | Paris Saint-Germain FC | equal |
| Ligue 1 | 2022-23 | 380 / 380 | 0 | 354 + 26 | Paris Saint-Germain FC | equal |
| Ligue 1 | 2023-24 | 306 / 306 | 0 | 279 + 27 | Paris Saint-Germain FC | equal |
| Ligue 1 | 2024-25 | 306 / 306 | 1 | 291 + 14 | Paris Saint-Germain FC | equal |
| Ligue 1 | 2025-26 | 306 / 306 | 1 | 282 + 23 | Paris Saint-Germain FC | equal |
| Champions League | 2020-21 | 125 / 125 | 0 | 119 + 6 | Chelsea FC | equal; one match date (below) |
| Champions League | 2021-22 | 125 / 125 | 0 | 117 + 8 | Real Madrid CF | equal |
| Champions League | 2022-23 | 125 / 125 | 0 | 117 + 8 | Manchester City FC | equal; one kick-off time (below) |
| Champions League | 2023-24 | 125 / 125 | 0 | 120 + 5 | Real Madrid CF | equal |
| Champions League | 2024-25 | 189 / 189 | 0 | 180 + 9 | Paris Saint-Germain FC | equal; two results after 90 minutes disputed |
| Champions League | 2025-26 | 189 / 189 | 0 | 179 + 10 | Paris Saint-Germain FC | equal |

In total 11,612 matches: 11,607 with a result from openfootball, 5 decided by a ruling. 10,875 half-time
scores are stated and 732 derived from goalless matches; the 5 matches decided by a ruling have none.

## What agreed

- All 30 final league tables: every row with its wins, draws, losses, goals, points and deductions.
  All 32 Champions League groups and both league phases as well.
- 11,118 of 11,118 results of the leagues, the groups and the league phases.
- All knockout matches with extra time, penalties, aggregate scores and the six finals, except those below.
- All 463 kick-off times that the source leaves out because they are the same as the match before.
- 1,836 of 1,836 Bundesliga results in OpenLigaDB. Its half-time scores differ in 14 of the 918 matches it
  has them for; in all 14 its own goal times contradict its half-time score.
- 494 of 503 Champions League results in OpenLigaDB. The nine others are its errors or a different use of
  the final score (extra time included).

## Open discrepancies

| Matter | State |
| --- | --- |
| PSV 3-1 Juventus (19 February 2025) and Inter 4-3 Barcelona (6 May 2025) | openfootball gives these as scores after 90 minutes. [UEFA](https://www.uefa.com/uefachampionsleague/match/2044483--psv-vs-juventus/) [reports](https://www.uefa.com/uefachampionsleague/match/2044859--inter-vs-barcelona/) extra time: 2-1 and 3-3 after 90 minutes. UEFA is the better evidence, but [its terms](https://www.uefa.com/termsconditions/) (18 March 2025) allow private viewing only and forbid building a database or a model from its content. So nothing is corrected: openfootball's version stays as it is, UEFA's two results are kept beside it as evidence under their own source (`uefa`, no forecasts, no training), both conflicts stay open, and the outcome after 90 minutes of these matches is not given and not used for training. Who went through is not affected |
| Serie A 2022-23, places 17 and 18 | Spezia and Verona finished level and played a deciding match, which the data does not contain. They share a place here. Neither openfootball nor Wikidata has the match; Wikipedia has it, under a share-alike licence that needs a decision first. Recorded as `missing_match`, not as a fixture |
| Paris Saint-Germain v Istanbul Basaksehir, December 2020 | Started on 8 December, abandoned and completed the next day. The source has only the second evening. `fixture_events` keeps the planned kick-off, the abandonment and the resumption |
| Marseille v Sporting, 4 October 2022 | The source has the planned kick-off, 18:45. The match started 20 minutes later. `fixture_events` keeps both times |

## Not verified

- 55 of the 308 stage rules do not come from the regulations of that season
  ([which ones](football-data-foundation.md#how-reliable-the-rules-are)).
- The list of rulings: no source lists them all. A match awarded without the source marking it, and whose
  score did not change, would go unnoticed.
- League kick-off times and half-time scores, apart from the Bundesliga's in the seasons above.
- When each result was really published. Every such time is reconstructed.
