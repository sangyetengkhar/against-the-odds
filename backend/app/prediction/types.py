"""Shapes of the prediction engine's inputs and outputs.

Keys are camelCase because these dictionaries are the API's JSON (the Express backend
returns the engine's output as it is).

Fields marked NotRequired are copied from the input matches: JavaScript leaves out a field
whose source value is undefined, so the port leaves it out when the input key is missing.
"""

from datetime import datetime
from typing import Literal, NotRequired, TypedDict

type TeamId = int | str
type Kickoff = str | datetime
type Goals = int | float
type Outcome = Literal["HOME", "DRAW", "AWAY"]
type FactorKey = Literal["form", "attack", "defence", "home", "h2h"]
type ConfidenceLevel = Literal["low", "medium", "high"]


# A fixture or result, as stored in the matches table (only the fields the engine reads).
class Match(TypedDict, total=False):
    id: int | str
    homeTeamId: TeamId
    awayTeamId: TeamId
    homeTeam: str
    awayTeam: str
    homeTeamLogo: str | None
    awayTeamLogo: str | None
    homeScore: Goals | None
    awayScore: Goals | None
    status: str
    kickoffAt: Kickoff | None
    competition: str | None


class LeagueAverages(TypedDict):
    goalsPerTeam: float
    pointsPerGame: float
    sampleSize: int


class RecentResult(TypedDict):
    matchId: NotRequired[int | str]
    opponent: NotRequired[str]
    opponentLogo: NotRequired[str | None]
    venue: Literal["H", "A"]
    scored: Goals
    conceded: Goals
    result: Literal["W", "D", "L"]
    kickoffAt: NotRequired[Kickoff | None]


class AdjustedRates(TypedDict):
    goalsForPerGame: float
    goalsAgainstPerGame: float
    recentPointsPerGame: float


class TeamProfile(TypedDict):
    teamId: TeamId
    matchesPlayed: int
    wins: int
    draws: int
    losses: int
    goalsFor: Goals
    goalsAgainst: Goals
    goalsForPerGame: float | None
    goalsAgainstPerGame: float | None
    recentPointsPerGame: float | None
    adjusted: AdjustedRates
    form: list[Literal["W", "D", "L"]]
    recentMatches: list[RecentResult]


class Meeting(TypedDict):
    kickoffAt: NotRequired[Kickoff | None]
    homeTeam: NotRequired[str]
    awayTeam: NotRequired[str]
    homeScore: NotRequired[Goals | None]
    awayScore: NotRequired[Goals | None]
    competition: NotRequired[str | None]


class HeadToHead(TypedDict):
    meetings: int
    homeWins: int
    awayWins: int
    draws: int
    recent: list[Meeting]


class Scoreline(TypedDict):
    home: int
    away: int
    probability: float


class BestScores(TypedDict):
    HOME: Scoreline | None
    DRAW: Scoreline | None
    AWAY: Scoreline | None


class ScorelineProbabilities(TypedDict):
    home: float
    draw: float
    away: float
    bestScoreByOutcome: BestScores
    gridTotal: float


class Factor(TypedDict):
    key: FactorKey
    label: str
    available: bool
    score: float
    homeValue: float | int | None
    awayValue: float | int | None
    unit: str
    baseWeight: float
    appliedWeight: float
    contribution: float
    explanation: str


class Confidence(TypedDict):
    level: ConfidenceLevel
    reason: str


class Probabilities(TypedDict):
    homeWin: int
    draw: int
    awayWin: int


class ExpectedGoals(TypedDict):
    home: float
    away: float


class PredictedScore(TypedDict):
    home: int
    away: int


class Teams(TypedDict):
    home: TeamProfile
    away: TeamProfile


class LeagueSummary(TypedDict):
    goalsPerTeam: float
    matchesSampled: int


class Prediction(TypedDict):
    probabilities: Probabilities
    expectedGoals: ExpectedGoals
    predictedScore: PredictedScore
    likelyOutcome: Outcome
    edge: float
    confidence: Confidence
    factors: list[Factor]
    summary: str
    teams: Teams
    headToHead: HeadToHead
    league: LeagueSummary
    disclaimer: str
