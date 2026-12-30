"""The rules that every experiment follows, fixed before the first one.

Seasons, the locked test season and the conditions for accepting a model. docs/prediction-evaluation.md explains
them. A change gives another fingerprint, which every experiment records, so results under different rules cannot
be mixed up unnoticed.
"""

import json
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

# 2: matches of the same league and season are related, weeks up to 16 apart instead of 12, and what a model for
# production must fulfil. Decided from simulations with invented differences, before any result under version 2.
# 3: weeks up to 24 apart, and comparisons in announced chains instead of a stricter level for each of them. Decided
# from simulations of the whole decision with invented forecasts, before any rating model was run.
PROTOCOL_VERSION: Final = 3

# Seasons by their first year. The first one only builds up what models know about teams: most of its matches were
# played without spectators, so nothing lasting is fitted on it and it is never scored.
WARM_UP: Final = 2020
FINAL_TEST: Final = 2025


@dataclass(frozen=True)
class Fold:
    name: str
    fit: tuple[int, ...]  # parameters may be fitted on the outcomes of these seasons
    score: int


FOLDS: Final = (
    Fold("2022-23", (2021,), 2022),
    Fold("2023-24", (2021, 2022), 2023),
    Fold("2024-25", (2021, 2022, 2023), 2024),
)
# Looked at only when a milestone is about to decide, and every look is in the ledger.
CONFIRMING_FOLD: Final = FOLDS[-1]


@dataclass(frozen=True)
class Acceptance:
    """What a candidate must show against its reference before it may replace it. Differences are in log loss per
    match; positive is better. All of it on the three folds together unless it says otherwise."""

    minimum_improvement: float = 0.001
    significance: float = 0.05  # for the whole family: divided by the number of its chains
    folds_improved: int = 2
    confirming_fold_tolerance: float = 0.002  # 2024-25 may not be worse by more
    outcome_gap: float = 0.02  # |mean forecast - frequency| of each outcome
    slope: tuple[float, float] = (0.85, 1.15)  # 1: neither too bold nor too cautious
    premier_league_tolerance: float = 0.002  # the difference itself may not be worse by more
    premier_league_margin: float = 0.01  # nor the end of its 90% interval


# Published forecasts of football rarely name the outcome more often than this. Being better is no proof of a mistake,
# but a reason to check for leakage again before believing it.
UNUSUAL_ACCURACY: Final = 0.55

# Matches are related if they share a team, belong to the same season of a competition, or are played less than this
# many weeks apart (in any competitions). docs/prediction-evaluation.md says how this was chosen.
RELATED_WEEKS: Final = 24

ACCEPTANCE: Final = Acceptance()


@dataclass(frozen=True)
class CalibrationStandard:
    """How far the probabilities may be off, whatever the reference does."""

    outcome_gap: float  # |mean forecast - frequency| of each outcome
    slope: tuple[float, float]  # 1: neither too bold nor too cautious
    outcome_gap_interval: float | None = None  # nor may the 90% interval of a gap reach further than this
    slope_interval: tuple[float, float] | None = None
    group_gap: float | None = None  # mean gap of ten equal groups from low to high forecasts, for each outcome


# Acceptance above allows a candidate that is no worse calibrated than its reference: enough to go on with research.
# A model for production must also fulfil all of these, however good its log loss is. The limits widen with fewer
# matches, so that a well calibrated model rarely fails by chance (research/simulate.py shows how rarely).
CALIBRATION_WEEKS: Final = 16  # part of these standards, so version 3 of the comparisons did not change it
PRODUCTION_CALIBRATION: Final[Mapping[str, CalibrationStandard]] = {
    "three folds": CalibrationStandard(
        outcome_gap=0.02, slope=(0.9, 1.1), outcome_gap_interval=0.04, slope_interval=(0.8, 1.2), group_gap=0.03
    ),
    "Premier League, three folds": CalibrationStandard(outcome_gap=0.04, slope=(0.75, 1.25)),
    "final test": CalibrationStandard(outcome_gap=0.035, slope=(0.8, 1.2), group_gap=0.045),
}


def protocol_document() -> dict[str, Any]:
    return {
        "version": PROTOCOL_VERSION,
        "warmUp": WARM_UP,
        "folds": [asdict(fold) for fold in FOLDS],
        "finalTest": FINAL_TEST,
        "primaryMetric": "mean multiclass log loss after 90 minutes, natural logarithm",
        "acceptance": asdict(ACCEPTANCE),
        "related": {"teams": True, "competitionSeasons": True, "weeks": RELATED_WEEKS},
        "severalComparisons": "chains: in each, a comparison counts only if all before it were accepted",
        "calibrationWeeks": CALIBRATION_WEEKS,
        "productionCalibration": {name: asdict(standard) for name, standard in PRODUCTION_CALIBRATION.items()},
    }


def protocol_fingerprint() -> str:
    return sha256(json.dumps(protocol_document(), sort_keys=True).encode()).hexdigest()


# ---- the locked season ----

# SHA-256 of a freeze file -> the day the owner approved exactly this file for the final test. Empty until
# milestone 2.7. Adding a line needs a reviewed pull request, so a freeze file alone opens nothing.
APPROVED_FREEZES: Final[Mapping[str, str]] = {}
_REPOSITORY: Final = Path(__file__).parents[2]


class LockedSeasonError(RuntimeError):
    """The final test season was asked for without a committed and approved freeze file."""


def require_readable(years: Iterable[int], freeze: Path | None = None) -> None:
    """Refuses the final test season, and any later one, unless `freeze` is a committed file that was approved.

    Every way to results goes through this check: reading the data, reading outcomes, scoring forecasts and
    writing the ledger. It prevents mistakes. It cannot stop somebody who changes the code on purpose, which a
    review of the change would show.
    """
    locked = sorted(year for year in set(years) if year >= FINAL_TEST)
    if not locked:
        return
    if freeze is None:
        raise LockedSeasonError(f"The outcomes of {locked} are locked: they are read once, for the final test")
    content = freeze.read_bytes()
    if sha256(content).hexdigest() not in APPROVED_FREEZES:
        raise LockedSeasonError("This freeze file has not been approved")
    if _committed(freeze) != content:
        raise LockedSeasonError("The freeze file is not committed as it is")
    if locked != [FINAL_TEST]:
        raise LockedSeasonError(f"Only {FINAL_TEST} can be opened")


def _committed(path: Path) -> bytes | None:
    try:
        name = path.resolve().relative_to(_REPOSITORY).as_posix()
    except ValueError:
        return None
    found = subprocess.run(  # noqa: S603 - fixed program, no shell
        ["git", "show", f"HEAD:{name}"],  # noqa: S607
        cwd=_REPOSITORY, capture_output=True, check=False,
    )  # fmt: skip
    return found.stdout if found.returncode == 0 else None
