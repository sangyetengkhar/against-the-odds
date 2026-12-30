"""One circumstance that uses more than the data can prove to have been known: a Champions League match to come.

The source has only the final date of a match, and dates count as known from the match day on. When the dates of a round
were published is not in the data. Here it is ASSUMED that everybody knew four days ahead that a team would play in the
Champions League. That is plausible, not verified, so nothing with it can be accepted: it exists for one sensitivity
experiment (docs/context-evaluation.md).

What is used is as little as possible: yes or no, never the opponent, the hour or anything about how the match ended.
It is "not known" unless every match of the rounds before had been played by the cutoff, because until then nobody
could know who takes part. If a match was moved later, the data shows its new date only, which this cannot see.
"""

from datetime import timedelta

from app.canonical.eligibility import Use
from research.circumstances import NEAR, Question
from research.elo import CUP
from research.models import Sides
from research.replay import Match


def cup_after(question: Question) -> Sides | None:
    """A Champions League match of the team 1 to 4 days after this league match, by the final calendar."""
    if not question.in_a_league:
        return None
    year = question.match.start_year
    calendar = [
        (one.fixed["stage"], one.schedules[-1]["kickoff_date"], one)
        for one in question.facts.with_hindsight().fixtures
        if one.start_year == year and one.fixed["competition"] == CUP and one.schedules
    ]
    first, last = (question.day + timedelta(days=number) for number in NEAR)
    starts = {stage: min(day for name, day, _ in calendar if name == stage and day) for stage, _, _ in calendar}

    def of(team: int) -> float | None:
        stages = {
            stage for stage, day, one in calendar
            if day and first <= day <= last and team in (one.fixed["home_team_id"], one.fixed["away_team_id"])
        }  # fmt: skip
        if not stages:
            return 0.0
        before = {one.id for stage, _, one in calendar if starts[stage] < min(starts[name] for name in stages)}
        return 1.0 if before <= _played(question.match, year) else None

    return question.each(of)


def _played(match: Match, year: int) -> set[int]:
    """The Champions League matches of this season that were known to have been played."""
    known = match.facts.season_matches(CUP, year).value or ()
    return {one.fixture_id for one in known if one.usable_for(Use.PLAYED)}
