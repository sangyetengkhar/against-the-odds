"""Facts entered by hand: decisions by leagues and sports courts, and official reports that contradict
our source.

Six kinds, each with the page it was checked against:

- POINTS: points taken from a team or given back.
- RULINGS: the result of a match was set, confirmed or annulled by a decision. The match data of
  our source shows only the final score, so without these a table of the weeks before the decision
  would already use it.
- GROUPS: the groups of a season whose source lists the matches without them.
- REPORTS: results on which the organiser contradicts our source. They are stored beside the
  source's version as an open conflict and mark the match as disputed; they replace nothing. They
  belong to the organiser (source "uefa"), whose terms allow neither forecasts nor training from them.
- EVENTS: planned kick-off, kick-off, abandonment, resumption and end, where the one time in our source
  hides a difference. Only what a page states is entered; a missing time stays missing.
- MISSING_MATCHES: matches no usable source has. Only the gap is recorded, not a result.

A decision counts from the end of the day it was published. app/canonical/load_decisions.py writes this to the database.

These are the decisions found for the imported seasons. The points were compared with the final
tables of all 30 league seasons; for rulings there is no complete list to compare with.
"""

from dataclasses import dataclass
from datetime import date, time
from typing import Final

Team = tuple[str, str]  # country code and name, as openfootball writes them


@dataclass(frozen=True)
class PointsDecision:
    competition: str
    start_year: int
    team: Team
    points: int
    decided_on: date
    announced_on: date
    decided_by: str
    reason: str
    reference_url: str
    status: str = "official"


@dataclass(frozen=True)
class Ruling:
    competition: str
    start_year: int
    home: Team
    away: Team
    decision: str  # awarded, confirmed or annulled
    score: tuple[int, int] | None
    before: tuple[int, int] | None  # the score that counted until then; None: no finished match
    decided_on: date
    announced_on: date
    decided_by: str
    reason: str
    reference_url: str
    status: str = "official"


@dataclass(frozen=True)
class Groups:
    competition: str
    start_year: int
    stage: str
    announced_on: date
    reference_url: str
    teams: dict[str, tuple[Team, ...]]


@dataclass(frozen=True)
class Report:
    competition: str
    start_year: int
    stage: str
    home: Team
    away: Team
    half_time: tuple[int, int]
    full_time: tuple[int, int]  # after 90 minutes
    extra_time: tuple[int, int]
    reference_url: str
    decision: str
    decided_on: date


@dataclass(frozen=True)
class MatchEvent:
    event: str
    day: date
    clock: time | None = None  # in the competition's time zone; None: only the day is stated
    note: str | None = None


@dataclass(frozen=True)
class MatchEvents:
    competition: str
    start_year: int
    stage: str
    home: Team
    away: Team
    reference_url: str
    events: tuple[MatchEvent, ...]
    status: str = "secondary"


@dataclass(frozen=True)
class MissingMatch:
    competition: str
    start_year: int
    detail: str
    reference_url: str
    decision: str
    decided_on: date


_EVERTON: Final = ("ENG", "Everton FC")
_JUVENTUS: Final = ("ITA", "Juventus FC")
_NAPOLI: Final = ("ITA", "SSC Napoli")
_COMMISSION: Final = "Independent Commission of the Premier League"
_LFP: Final = "LFP disciplinary commission"
_FEDERAL_APPEAL: Final = "FIGC Federal Court of Appeal"
_CONI: Final = "CONI Sports Guarantee Board"
_PSR: Final = "Breach of the profitability and sustainability rules"
_CAPITAL_GAINS: Final = "Capital gains case"
_NO_SHOW: Final = "Napoli did not travel to the match of 4 October 2020"
_CONI_DOCUMENTS: Final = "https://rivistadirittosportivo.coni.it/images/1-Primo-Piano-"
_NAPOLI_DECISION: Final = _CONI_DOCUMENTS + "2021/Decisione_n._1-2021_-_Ric._111-2020_-_Napoli-FIGC_e_altri.pdf"
_FIGC_NEWS: Final = "https://www.figc.it/it/federazione/news/"

POINTS: Final = (
    PointsDecision("premier-league", 2023, _EVERTON, -10, date(2023, 11, 17), date(2023, 11, 17), _COMMISSION, _PSR,
                   "https://www.premierleague.com/en/news/3788486"),
    PointsDecision("premier-league", 2023, _EVERTON, 4, date(2024, 2, 26), date(2024, 2, 26),
                   "Appeal Board of the Premier League", "Ten points reduced to six on appeal",
                   "https://www.premierleague.com/en/news/3912574"),
    PointsDecision("premier-league", 2023, ("ENG", "Nottingham Forest FC"), -4, date(2024, 3, 18), date(2024, 3, 18),
                   _COMMISSION, _PSR, "https://www.premierleague.com/news/3936397"),
    PointsDecision("premier-league", 2023, _EVERTON, -2, date(2024, 4, 8), date(2024, 4, 8), _COMMISSION,
                   _PSR + " in the following period", "https://www.premierleague.com/en/news/3960088"),
    PointsDecision("serie-a", 2020, _NAPOLI, -1, date(2020, 10, 14), date(2020, 10, 14),
                   "Serie A disciplinary judge", _NO_SHOW, _NAPOLI_DECISION),
    PointsDecision("serie-a", 2020, _NAPOLI, 1, date(2020, 12, 22), date(2020, 12, 22), _CONI,
                   "The deduction of 14 October 2020 was annulled", _NAPOLI_DECISION),
    PointsDecision("serie-a", 2022, _JUVENTUS, -15, date(2023, 1, 20), date(2023, 1, 20), _FEDERAL_APPEAL,
                   _CAPITAL_GAINS, _FIGC_NEWS + "inchiesta-plusvalenze-accolto-il-ricorso-della-procura-"
                   "15-punti-di-penalizzazione-alla-juventus/"),
    PointsDecision("serie-a", 2022, _JUVENTUS, 15, date(2023, 4, 19), date(2023, 4, 20), _CONI,
                   "The deduction was sent back to the Federal Court of Appeal", _CONI_DOCUMENTS
                   + "2022/Dispositivo_decisione_-_Ricc._13_14_15_16_17_18_19-2023.pdf"),
    PointsDecision("serie-a", 2022, _JUVENTUS, -10, date(2023, 5, 22), date(2023, 5, 22), _FEDERAL_APPEAL,
                   _CAPITAL_GAINS + ", decided again", _FIGC_NEWS + "caso-plusvalenze-dieci-punti-di-penalizzazione-"
                   "per-la-juventus-da-scontare-nella-corrente-stagione-sportiva/"),
    PointsDecision("ligue-1", 2021, ("FRA", "OGC Nice"), -1, date(2021, 9, 8), date(2021, 9, 8), _LFP,
                   "Crowd trouble at Nice v Marseille, 22 August 2021 (two points, one of them suspended)",
                   "https://www.lfp.fr/article/commission-de-discipline-les-decisions-du-8-septembre"),
    PointsDecision("ligue-1", 2021, ("FRA", "Olympique Lyonnais"), -1, date(2021, 12, 8), date(2021, 12, 8), _LFP,
                   "Crowd trouble at Lyon v Marseille, 21 November 2021",
                   "https://www.lfp.fr/article/commission-de-discipline-les-decisions-du-8-decembre-2021"),
    PointsDecision("ligue-1", 2023, ("FRA", "Montpellier HSC"), -1, date(2023, 10, 25), date(2023, 10, 25), _LFP,
                   "Crowd trouble at Montpellier v Clermont, 8 October 2023 (two points, one of them suspended)",
                   "https://www.lfp.fr/article/commission-de-discipline-les-decisions-du-25-octobre-2023"),
)  # fmt: skip

RULINGS: Final = (
    Ruling("serie-a", 2020, ("ITA", "Hellas Verona FC"), ("ITA", "AS Roma"), "awarded", (3, 0), (0, 0),
           date(2020, 9, 22), date(2020, 9, 22), "Serie A disciplinary judge", "Roma fielded an unregistered player",
           "https://figc.it/media/127765/sez-i-decisione-n-013-csa-del-10-novembre-2020.pdf"),
    # The match was played in April 2021. Until the annulment the table counted 3-0.
    Ruling("serie-a", 2020, _JUVENTUS, _NAPOLI, "awarded", (3, 0), None, date(2020, 10, 14), date(2020, 10, 14),
           "Serie A disciplinary judge", _NO_SHOW, _NAPOLI_DECISION),
    Ruling("serie-a", 2020, _JUVENTUS, _NAPOLI, "annulled", None, None, date(2020, 12, 22), date(2020, 12, 22),
           _CONI, "The match had to be played", _NAPOLI_DECISION),
    Ruling("bundesliga", 2021, ("GER", "VfL Bochum 1848"), ("GER", "Borussia M\u00f6nchengladbach"), "awarded",
           (0, 2), None, date(2022, 3, 24), date(2022, 3, 24), "DFB sports court",
           "Abandoned on 18 March 2022 after an assistant referee was hit by a cup",
           "https://www.dfb.de/news/detail/sportgericht-wertet-abgebrochenes-spiel-mit-20-fuer-moenchengladbach-238202/"),
    Ruling("bundesliga", 2024, ("GER", "1. FC Union Berlin"), ("GER", "VfL Bochum 1848"), "awarded", (0, 2), (1, 1),
           date(2025, 1, 9), date(2025, 1, 9), "DFB sports court", "Bochum's goalkeeper was hit by a lighter",
           "https://www.dfb.de/news/dfb-sportgericht-wertet-bundesligaspiel-in-berlin-fuer-bochum"),
    Ruling("ligue-1", 2024, ("FRA", "Montpellier HSC"), ("FRA", "AS Saint-\u00c9tienne"), "confirmed", (0, 2), None,
           date(2025, 4, 2), date(2025, 4, 2), _LFP, "Abandoned on 16 March 2025 after crowd trouble",
           "https://ligue1.com/fr/articles/l1_article_2277-discipline-toutes-les-decisions-du-2-avril-l1-2425"),
    Ruling("ligue-1", 2025, ("FRA", "FC Nantes"), ("FRA", "Toulouse FC"), "confirmed", (0, 0), None,
           date(2026, 5, 27), date(2026, 5, 28), _LFP, "Abandoned on 17 May 2026 after a pitch invasion",
           "https://ligue1.com/fr/articles/l1_article_5189-"),
)  # fmt: skip

GROUPS: Final = (
    Groups(
        "champions-league",
        2023,
        "group-stage",
        date(2023, 8, 31),
        "https://www.uefa.com/uefachampionsleague/news/"
        "0284-18de4e22476b-4b75a3318d8f-1000--champions-league-group-stage-draw-bayern-vs-man-united-n/",
        {
            "A": (("GER", "FC Bayern M\u00fcnchen"), ("ENG", "Manchester United FC"), ("DEN", "FC K\u00f8benhavn"),
                  ("TUR", "Galatasaray SK")),
            "B": (("ESP", "Sevilla FC"), ("ENG", "Arsenal FC"), ("NED", "PSV"), ("FRA", "Racing Club de Lens")),
            "C": (("ITA", "SSC Napoli"), ("ESP", "Real Madrid CF"), ("POR", "Sporting Clube de Braga"),
                  ("GER", "1. FC Union Berlin")),
            "D": (("POR", "Sport Lisboa e Benfica"), ("ITA", "FC Internazionale Milano"),
                  ("AUT", "FC Red Bull Salzburg"), ("ESP", "Real Sociedad de F\u00fatbol")),
            "E": (("NED", "Feyenoord Rotterdam"), ("ESP", "Club Atl\u00e9tico de Madrid"), ("ITA", "SS Lazio"),
                  ("SCO", "Celtic FC")),
            "F": (("FRA", "Paris Saint-Germain FC"), ("GER", "Borussia Dortmund"), ("ITA", "AC Milan"),
                  ("ENG", "Newcastle United FC")),
            "G": (("ENG", "Manchester City FC"), ("GER", "RB Leipzig"), ("SRB", "FK Crvena Zvezda"),
                  ("SUI", "BSC Young Boys")),
            "H": (("ESP", "FC Barcelona"), ("POR", "FC Porto"), ("UKR", "FK Shakhtar Donetsk"),
                  ("BEL", "Royal Antwerp FC")),
        },
    ),
)  # fmt: skip

# Our source gives the score at the end of extra time as the score after 90 minutes.
_UEFA_DECISION: Final = (
    "The organiser's report is the better evidence, but its terms do not allow using it. The conflict stays "
    "open and the match is left out of training data"
)
_REVIEWED: Final = date(2026, 12, 27)

REPORTS: Final = (
    Report("champions-league", 2024, "knockout-play-offs", ("NED", "PSV"), ("ITA", "Juventus FC"), (0, 0), (2, 1),
           (3, 1), "https://www.uefa.com/uefachampionsleague/match/2044483--psv-vs-juventus/", _UEFA_DECISION,
           _REVIEWED),
    Report("champions-league", 2024, "semi-finals", ("ITA", "FC Internazionale Milano"), ("ESP", "FC Barcelona"),
           (2, 0), (3, 3), (4, 3), "https://www.uefa.com/uefachampionsleague/match/2044859--inter-vs-barcelona/",
           _UEFA_DECISION, _REVIEWED),
)  # fmt: skip

_PAGE: Final = "https://en.wikipedia.org/w/index.php?oldid="

EVENTS: Final = (
    # The source has only the second evening, 9 December at 18:55.
    MatchEvents(
        "champions-league", 2020, "group-stage", ("FRA", "Paris Saint-Germain"),
        ("TUR", "\u0130stanbul Ba\u015fak\u015fehir"), _PAGE + "1371414121",
        (
            MatchEvent("planned_kickoff", date(2020, 12, 8), time(21, 0)),
            MatchEvent("kickoff", date(2020, 12, 8), None, "The page does not state the actual minute"),
            MatchEvent("abandoned", date(2020, 12, 8), None, "After 14 minutes, at 0-0"),
            MatchEvent("resumed", date(2020, 12, 9), time(18, 55)),
            MatchEvent("finished", date(2020, 12, 9)),
        ),
    ),
    # The source has the planned time.
    MatchEvents(
        "champions-league", 2022, "group-stage", ("FRA", "Olympique Marseille"), ("POR", "Sporting CP"),
        _PAGE + "1303952051",
        (
            MatchEvent("planned_kickoff", date(2022, 10, 4), time(18, 45)),
            MatchEvent("kickoff", date(2022, 10, 4), time(19, 5), "The visitors arrived late"),
            MatchEvent("finished", date(2022, 10, 4)),
        ),
    ),
)  # fmt: skip

MISSING_MATCHES: Final = (
    MissingMatch(
        "serie-a", 2022,
        "Spezia v Hellas Verona, 11 June 2023: a deciding match on neutral ground for places 17 and 18, after the "
        "league season and not part of its table",
        _PAGE + "1385085691",
        "Neither openfootball nor Wikidata has it. Not entered from a share-alike source without a licensing "
        "decision, so both places stay undecided",
        _REVIEWED,
    ),
)  # fmt: skip


@dataclass(frozen=True)
class Decisions:
    points: tuple[PointsDecision, ...] = ()
    rulings: tuple[Ruling, ...] = ()
    groups: tuple[Groups, ...] = ()
    reports: tuple[Report, ...] = ()
    events: tuple[MatchEvents, ...] = ()
    missing_matches: tuple[MissingMatch, ...] = ()


ALL_DECISIONS: Final = Decisions(POINTS, RULINGS, GROUPS, REPORTS, EVENTS, MISSING_MATCHES)
