# Football data validation

What was checked in the six imported seasons of the six competitions, against what, and what is still
open. Checked on 26 and 27 December 2026. The data and its rules are described in
[football data foundation](football-data-foundation.md).

Two different questions:

- **Consistent**: do the files agree with themselves and with the rules? `python -m app.canonical.report`
  answers this at any time.
- **Accurate**: does someone else say the same? That was checked once, by hand and with throwaway scripts,
  against the sources below. No value in the canonical data comes from Wikipedia, OpenLigaDB or a match report;
  [what is kept of these checks](#what-is-kept-of-the-checks) is listed below.

This is not a complete independent verification: much of it compares openfootball with Wikipedia, which
may go back to the same published results, and some facts were not checked at all
([not verified](#not-verified)).

## Sources used for comparison

| Source | Compared | How independent |
| --- | --- | --- |
| Wikipedia season pages (CC BY-SA) | Final tables, result grids, Champions League matches with kick-off times | Written by other people, but both may go back to the same published results |
| Official regulations, rulings and draw pages (leagues, UEFA, FIGC, CONI, DFB) | Rules, points decisions, rulings, groups | Primary |
| UEFA match reports | Two results, now disputed. Linked, no scores kept | Primary |
| OpenLigaDB (ODbL, validation only) | Bundesliga in all six seasons; Champions League from 2023-24 | **Not independent** for the Bundesliga: openfootball also keeps files copied from it |

## What is kept of the checks

Wikipedia only confirms or contradicts (decision of 28 December 2026: source `wikipedia`, no storing of values, no
display, no forecasts, no training). The database keeps:

- the address and revision of each season's page (`stages.reference_url`, 62 stages);
- whether each club's article confirms our ground (`home_ground_checks`, 782 outcomes), and 12 single matches it
  places elsewhere, as open issues. The note names the other ground; no ground record comes from it;
- the open issue that Spezia v Verona is missing: a sentence with the clubs and the day, no fixture and no score.

Until that date the database also held values from Wikipedia, which are now removed or have another basis:
eight times in `fixture_events` for two matches, and 49 stage rules (Serie A's format, points and relegation
places among them), whose values were right but had not been read elsewhere. The comparisons of tables, managers,
positions and capacities were throwaway scripts; nothing of them was stored but the counts in this document.

Wikidata itself took 70 of the appointment statements and 227 of the ground statements here from a Wikipedia edition,
by its own reference; 41 and 76 of them are the accepted ones. So are the positions of 112 of the 182 grounds
and 114 of the 211 capacities. All are marked `wikipedia` in `evidence` and kept, but no model may use
them ([usable managers and grounds](#usable-managers-and-grounds)).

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

### Usable results: 11,605 of 11,612

| Matches | Status today | Training on the 90-minute result |
| ---: | --- | --- |
| 11,605 | Played, one undisputed score (10 of them from openfootball's second file, where the first has none) | usable |
| 3 | Awarded: Verona-Roma 2020-21, Bochum-Mönchengladbach 2021-22, Union Berlin-Bochum 2024-25 | no: decided by a ruling |
| 2 | Abandoned, the score at that point confirmed: Montpellier-Saint-Étienne 2024-25, Nantes-Toulouse 2025-26 (the file calls the second one cancelled) | no: not played to the end |
| 2 | Disputed: PSV-Juventus and Inter-Barcelona 2024-25 | no: the 90-minute score is in doubt |

No match lacks a result. Juventus-Napoli 2020-21 was awarded, but the award was annulled and the match played, so
it counts. The seven left out are still usable as schedule information.

## Managers and grounds

Checked on 27 December 2026 against the English Wikipedia: the 30 league and 6 Champions League season
articles, and 24 coaches' articles. Wikidata and Wikipedia are not fully independent, because each copies from
the other.

### Coverage

One answer per team and match for managers, one per match for grounds, both as known at kick-off.

| Competition | Exactly one manager | No manager | Ground known | Ground open |
| --- | ---: | ---: | ---: | ---: |
| Premier League | 4,527 (99.3 %) | 33 | 2,280 (100 %) | 0 |
| La Liga | 4,349 (95.4 %) | 210, and 1 overlap | 2,239 (98.2 %) | 41 |
| Bundesliga | 3,418 (93.1 %) | 254 | 1,819 (99.1 %) | 17 |
| Serie A | 4,471 (98.0 %) | 89 | 2,261 (99.2 %) | 19 |
| Ligue 1 | 4,012 (97.5 %) | 104 | 2,041 (99.2 %) | 17 |
| Champions League | 1,741 (99.1 %) | 15 | 820 (93.4 %) | 58 |
| **Total** | **22,518 (97.0 %)** | **705** | **11,460 (98.7 %)** | **152** |

Covered does not mean correct; that is the next section. The largest gaps: Augsburg (all 204 league matches: its
item names no coach), Cádiz (91), Angers (57), Getafe (38), Greuther Fürth (34) and Granada (27). Most of
the short ones are caretakers of a few matches. `python -m app.canonical.coverage` lists every gap by club and
season.

### Managers

- **Match by match**, for the five leagues: in 20,133 answers the season article also gives a person, and
  20,010 (99.4 %) agree. 35 differ within two days of a change. Of the other 88, 72 are explained by the
  article (it links another Dean Smith at Aston Villa, and names Brest's coach of the following season). 10 are Lyon's
  matches in 2025 during Paulo Fonseca's touchline ban, when the article names his deputy. 6 are short
  handovers at Marseille and Strasbourg. For 645 more matches the articles give nobody to compare with.
- **Change by change**: 447 appointments in the articles. 297 have the same day on the club's page, 52 are
  within a week, 44 within a month, 17 further apart, and 37 are missing. The large
  differences are mostly the end of a contract against the day of the announcement.
- **Outside the five leagues**: 24 of the 75 spells of the 40 clubs that appear only in the Champions League, chosen
  at random. 23 agree with the years in the coach's own article; one article could not be read.
- **Errors found in Wikidata** and left out: Nantes 2025-26 names an older coach called Luís Castro, and Diego
  Simeone's page ends his time at Atlético in January 2024.

### Grounds

- 763 of the 782 team-seasons are confirmed, 4 partly, 15 contradicted. Contradicted ones include Real Madrid
  in 2020-21 (Alfredo Di Stéfano), Betis and Paris FC in 2025-26 and Shakhtar Donetsk in every season.
- Partly: the team moved during the season, or a match was played elsewhere. Barcelona's moves in 2025-26 are dated
  in Wikidata; those of Freiburg (2021-22) and Spezia (2020-21) are not, so their grounds stay open for the
  season.
- 13 single matches are recorded as `venue_unknown`: moved matches, most because of travel rules in early
  2021, and the final of 2021, whose item names only the city.
- **Positions**: 164 of 178 home grounds could be compared with Wikipedia. All are within 500 metres.
- **Capacities are not reliable enough to use.** 174 of 211 have no date. 137 grounds could be compared with the
  season articles: 87 within 2 %, 29 more within 10 %, 21 further apart. Camp Nou had 105,000 from 2010, the size
  planned for its rebuilding; that statement is left out.

### Usable managers and grounds

Known is not the same as usable by a model. The [rules](football-data-foundation.md#managers-and-grounds) were revised
on 28 December 2026: a check against Wikipedia no longer rules a ground out, and an origin in Wikipedia now does.

| Grounds | Matches |
| --- | ---: |
| Known | 11,460 |
| Left out: Wikidata gives no date, so only Wikipedia places the club there that season | 5,579 |
| Left out: no date, and the only origin named is Wikipedia | 2,504 |
| Left out: dated, but the only origin named is Wikipedia | 561 |
| **Usable** | **2,816** |

Before, 2,141 were usable. 1,040 were added: Wikidata has a start and no end, and the check confirms the season. 365 were
taken away because of their origin. The 152 matches without a known ground (moved, contradicted or
in doubt) are not in the table.

The usable grounds cover 33 clubs, mostly large ones. For 1,190 of the 2,816 matches the position is usable too.

Of the 22,518 answers with exactly one manager, 21,478 are usable. The other 1,040 (17 clubs, Arsenal and
Fulham most) rest on appointments whose only origin is Wikipedia.

The undated links could gain a date from Wikidata itself. Its page history shows what an item said on the first day of
each season, and when that was published. A trial with one club worked, but nothing was imported from it.

### Gaps looked into again

A second, limited search on 28 December 2026 in openfootball and Wikidata (both CC0) found nothing usable:

- **Augsburg's coaches:** the club's item names none, no season item has one, and openfootball has no
  coaches. One coach's own page gives a start (March 2020) without an end; it would name him for years after he left.
- **Real Madrid's home matches in 2020-21:** the item has one ground without dates. Of the season items only
  2009-10 names a ground.
- **Shakhtar Donetsk's grounds since 2014:** one ground without dates, and no season item with a ground.

These stay open.

## Open discrepancies

| Matter | State |
| --- | --- |
| PSV v Juventus (19 February 2025) and Inter v Barcelona (6 May 2025) | openfootball gives 3-1 and 4-3 as scores after 90 minutes. UEFA's match reports ([first](https://www.uefa.com/uefachampionsleague/match/2044483--psv-vs-juventus/), [second](https://www.uefa.com/uefachampionsleague/match/2044859--inter-vs-barcelona/)) give other scores after 90 minutes. They are the better evidence, but [UEFA's terms](https://www.uefa.com/termsconditions/) (18 March 2025) allow private viewing only and forbid building a database or a model from its content. So nothing is corrected, and since 29 December 2026 UEFA's scores are not kept either: only the links and the fact that they differ. openfootball's version stays as it is, both conflicts stay open, and the outcome after 90 minutes of these matches is not given and not used for training. Who went through is not affected |
| Serie A 2022-23, places 17 and 18 | Spezia and Verona finished level and played a deciding match, which the data does not contain. They share a place here. Neither openfootball nor Wikidata has the match; Wikipedia has it, but only checks other sources. Recorded as `missing_match`, not as a fixture |
| Paris Saint-Germain v Istanbul Basaksehir, December 2020 | Started on 8 December, abandoned and completed the next day. The source has only the second evening, as if the match began then. The exact times are not stored: no source used here states them |
| Marseille v Sporting, 4 October 2022 | The source has the planned kick-off, 18:45. The match started late; reports differ on the minute, so none is stored |

## Not verified

- 36 of the 308 stage rules are not read in an official text
  ([which ones](football-data-foundation.md#how-reliable-the-rules-are)).
- The list of rulings: no source lists them all. A match awarded without the source marking it, and whose
  score did not change, would go unnoticed.
- League kick-off times and half-time scores, apart from the Bundesliga's in the seasons above.
- When each result was really published. Every such time is reconstructed.
- When a manager was announced: no source used here says it. Roles too: only 39 of the 979 appointments are marked
  as caretaker or interim, which is certainly too few. Appointment dates may be the announcement, the first
  day of the contract or the first match; the source does not say which.
- Capacities: 174 of 211 have no date, so they count as unknown at every moment.
- The history of the grounds' names: most names in Wikidata have no dates.
