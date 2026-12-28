"""Who was in charge of a team, as far as was known at a moment.

The answer keeps the doubt in the data: exactly one manager, several, only possible ones, or none.
It is never narrowed to one name by a guess. The start of a spell is the date the source states. That can be
the announcement, the start of the contract or the first working day (see spells and wikidata).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum

from sqlalchemy import Connection

from app.canonical.availability import QueryMode
from app.canonical.fixtures import current_season_fixtures
from app.canonical.spells import APPOINTMENTS, Spell, SpellHistory, read_history


class InCharge(StrEnum):
    ONE = "one"
    SEVERAL = "several"  # the source's dates overlap
    UNCERTAIN = "uncertain"  # only spells whose dates leave it open
    NONE = "none"  # a gap in the source


@dataclass(frozen=True)
class ManagerAnswer:
    status: InCharge
    spells: tuple[Spell, ...]  # the one, the several or the possible ones, oldest first

    @property
    def spell(self) -> Spell | None:
        """The manager's spell, only if there is no doubt."""
        return self.spells[0] if self.status is InCharge.ONE else None

    def tenure(self, day: date) -> int | None:
        """Days since the stated start, if the manager and the day of the start are known."""
        if self.spell is None or self.spell.start.earliest != self.spell.start.latest:
            return None
        return (day - self.spell.start.earliest).days


@dataclass(frozen=True)
class FixtureManagers:
    fixture_id: int
    home: ManagerAnswer
    away: ManagerAnswer


def managers_as_of(
    connection: Connection, team_id: int, moment: datetime, mode: QueryMode, *, known_at: datetime | None = None
) -> ManagerAnswer:
    """Who was in charge at the moment, from what was known then, or at another time with `known_at`."""
    history = read_history(connection, APPOINTMENTS, [team_id])
    return in_charge(history, team_id, moment, mode, known_at=known_at)


def in_charge(
    history: SpellHistory, team_id: int, moment: datetime, mode: QueryMode, *, known_at: datetime | None = None
) -> ManagerAnswer:
    day = moment.astimezone(UTC).date()
    possible = [s for s in history.as_of(team_id, known_at or moment, mode) if s.may_cover(day)]
    possible.sort(key=lambda s: (s.start.earliest, s.start.latest, s.id))
    certain = [spell for spell in possible if spell.covers(day) and not _superseded(spell, possible, day)]
    if len({spell.subject_id for spell in certain}) == 1:
        return ManagerAnswer(InCharge.ONE, (certain[-1],))
    if certain:
        return ManagerAnswer(InCharge.SEVERAL, tuple(certain))
    if possible:
        return ManagerAnswer(InCharge.UNCERTAIN, tuple(possible))
    return ManagerAnswer(InCharge.NONE, ())


def _superseded(spell: Spell, others: Sequence[Spell], day: date) -> bool:
    """A spell whose end is not stated, or was not known then, proves nothing once somebody else has started."""
    return spell.end is None and any(o.start.earliest > spell.start.latest and o.start.latest <= day for o in others)


def season_managers(
    connection: Connection, competition: str, start_year: int, mode: QueryMode
) -> list[FixtureManagers]:
    """Both managers of every match, as known at its kick-off (or the start of its day)."""
    fixtures = [f for f in current_season_fixtures(connection, competition, start_year) if f["kickoff_date"]]
    teams = sorted({f[side] for f in fixtures for side in ("home_team_id", "away_team_id")})
    history = read_history(connection, APPOINTMENTS, teams)
    return [
        FixtureManagers(
            fixture["fixture_id"],
            in_charge(history, fixture["home_team_id"], moment, mode),
            in_charge(history, fixture["away_team_id"], moment, mode),
        )
        for fixture in fixtures
        for moment in [kickoff_moment(fixture["kickoff_at"], fixture["kickoff_date"])]
    ]


def kickoff_moment(kickoff_at: datetime | None, kickoff_date: date) -> datetime:
    return kickoff_at or datetime(kickoff_date.year, kickoff_date.month, kickoff_date.day, tzinfo=UTC)
