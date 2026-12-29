"""What each kind of data may be used for.

A match is not simply good or bad: one with a disputed score still says when a team played. So each match
gets its conditions, and POLICY says for every use which conditions rule it out. Nothing is filled in for
what is left out: a missing value is never zero, false or unchanged.

Conditions describe our data as it is today (a dispute found later also marks the match in an earlier
answer). They can only take a value away, never add one that was not known.

Managers and grounds have three more questions, each with its own answer: does the source's licence allow the
use (sources.py), is there reason to doubt the statement, and does the source itself date it?
- Wikipedia is used to check what Wikidata says. Being confirmed by it neither qualifies nor disqualifies a
  statement.
- A check can confirm that a team played at a ground in a season. It cannot supply the date that Wikidata does
  not have: that date would be Wikipedia's. So an undated link stays out, confirmed or not.
- Wikidata's CC0 covers what its editors may give away. If the only origin a statement names is Wikipedia, that
  is not settled, so it stays out too. With no origin named, only the check speaks for a statement.

Raise POLICY_VERSION with every change here: experiments record it (see dataset.py).
"""

from collections.abc import Mapping
from enum import StrEnum
from hashlib import sha256
from json import dumps
from typing import Any, Final

from app.canonical.fixtures import RESULT_KNOWN_AFTER, ResultBasis
from app.canonical.managers import InCharge
from app.canonical.venues import VenueAnswer, VenueBasis

POLICY_VERSION: Final = 2


class Condition(StrEnum):
    """What is unusual about a match. Without any, it was played and its one score is undisputed."""

    NOT_YET = "not_yet"  # no result known, and none was due
    NO_RESULT = "no_result"  # a result was due but is not in the data
    AWAITING_RULING = "awaiting_ruling"  # abandoned, and no decision was known
    RULING = "ruling"  # awarded, or abandoned and its score confirmed
    CANCELLED = "cancelled"
    DISPUTED = "disputed"  # sources contradict each other and nobody has decided
    NO_DATE = "no_date"  # includes a match whose new date was not known
    NO_CLOCK = "no_clock"  # only the day is known
    CARRIED_CLOCK = "carried_clock"  # the source gives the time once for several matches in a row


class Use(StrEnum):
    TRAINING_LABEL = "training_label"  # what a model learns to predict: the outcome after 90 minutes
    PAST_PERFORMANCE = "past_performance"  # goals and outcomes as evidence of how a team plays
    TABLE = "table"  # points in a league table; rulings count there
    PLAYED = "played"  # that a team was on the pitch: rest and match load
    MATCH_DAY = "match_day"
    KICKOFF_TIME = "kickoff_time"  # to the hour


_WITHOUT_SCORE: Final = {Condition.NOT_YET, Condition.NO_RESULT, Condition.AWAITING_RULING, Condition.CANCELLED}
_NOT_BY_PLAY: Final = _WITHOUT_SCORE | {Condition.RULING, Condition.DISPUTED}

# Use -> the conditions that rule a match out.
POLICY: Final[Mapping[Use, frozenset[Condition]]] = {
    Use.TRAINING_LABEL: frozenset(_NOT_BY_PLAY),
    Use.PAST_PERFORMANCE: frozenset(_NOT_BY_PLAY),
    Use.TABLE: frozenset(_WITHOUT_SCORE),
    Use.PLAYED: frozenset({Condition.NOT_YET, Condition.NO_RESULT, Condition.CANCELLED, Condition.NO_DATE}),
    Use.MATCH_DAY: frozenset({Condition.NO_DATE}),
    Use.KICKOFF_TIME: frozenset({Condition.NO_DATE, Condition.NO_CLOCK, Condition.CARRIED_CLOCK}),
}
# Only an answer without doubt names a manager or a ground.
USABLE_MANAGER: Final = frozenset({InCharge.ONE})
USABLE_GROUND: Final = frozenset({VenueBasis.MATCH, VenueBasis.DATED, VenueBasis.SEASON_CHECK})


# Where Wikidata may say that a statement comes from. None: not looked up, which is not the same as "none".
USABLE_EVIDENCE: Final = frozenset({"referenced", "none"})


class GroundDoubt(StrEnum):
    """Why a known ground is not used. The first that applies is the one to report."""

    UNDATED = "undated"  # Wikidata does not say since when; only the check places the team there
    ORIGIN = "origin"  # the only origin named is Wikipedia, or it was not looked up


def ground_doubts(answer: VenueAnswer) -> tuple[GroundDoubt, ...]:
    if answer.dated:
        return () if usable_evidence(answer.evidence) else (GroundDoubt.ORIGIN,)
    if answer.evidence is None or usable_evidence(answer.evidence):
        return (GroundDoubt.UNDATED,)
    return (GroundDoubt.UNDATED, GroundDoubt.ORIGIN)


def usable_evidence(evidence: str | None) -> bool:
    return evidence in USABLE_EVIDENCE


def conditions(fixture: Mapping[str, Any]) -> frozenset[Condition]:
    """The conditions of a match as fixtures.py returns it, for the moment it was asked about."""
    found = set()
    if fixture["result_basis"] is ResultBasis.AWAITING_RULING:
        found.add(Condition.AWAITING_RULING)
    elif fixture["result_basis"] is ResultBasis.RULING or fixture["outcome"] == "awarded":
        found.add(Condition.RULING)
    elif fixture["outcome"] == "cancelled":
        found.add(Condition.CANCELLED)
    elif fixture["full_time_home"] is None:
        found.add(Condition.NO_RESULT if fixture["result_due"] else Condition.NOT_YET)
    if fixture["disputed"]:
        found.add(Condition.DISPUTED)
    if fixture["kickoff_date"] is None:
        found.add(Condition.NO_DATE)
    elif fixture["kickoff_at"] is None:
        found.add(Condition.NO_CLOCK)
    elif fixture["kickoff_precision"] == "time_carried":
        found.add(Condition.CARRIED_CLOCK)
    return frozenset(found)


def policy_document() -> dict[str, Any]:
    """The whole policy as plain values, for the record of an experiment."""
    return {
        "version": POLICY_VERSION,
        "excluded": {use.value: sorted(excluded) for use, excluded in POLICY.items()},
        "managers": sorted(USABLE_MANAGER),
        "grounds": sorted(USABLE_GROUND),
        "groundsLeftOut": sorted(GroundDoubt),
        "evidence": sorted(USABLE_EVIDENCE),
        "result_known_after_hours": RESULT_KNOWN_AFTER.total_seconds() / 3600,
        "cutoff": "a fact counts if it was available before the cutoff, not at it",
    }


def policy_fingerprint() -> str:
    return sha256(dumps(policy_document(), sort_keys=True).encode()).hexdigest()
