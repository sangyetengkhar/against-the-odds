"""An experiment: a question, the variants announced for it, and what one run of a variant gives.

experiments/<family>.toml is written before anything runs. It names every variant that will be tried for one
question, because the more are tried, the more likely one looks better by chance (compare.py corrects for the number).
"""

import json
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

import numpy as np

from app.canonical.ties import Outcome
from research.compare import Scored
from research.dataset import Dataset
from research.metrics import summary
from research.models import OUTCOMES, Forecast, Model, Training, create_model
from research.protocol import CONFIRMING_FOLD, FOLDS, Fold, require_readable
from research.replay import Timing, replay

EXPERIMENTS: Final = Path(__file__).parent / "experiments"


@dataclass(frozen=True)
class Variant:
    model: str
    settings: Mapping[str, Any]

    def create(self) -> Model:
        return create_model(self.model, self.settings)

    @property
    def fingerprint(self) -> str:
        return digest({"model": self.model, "settings": dict(self.settings)})


@dataclass(frozen=True)
class Family:
    name: str
    question: str
    reference: str  # what the other variants are compared with
    variants: Mapping[str, Variant]

    def __post_init__(self) -> None:
        if self.reference not in self.variants:
            raise ValueError(f"{self.name}: the reference {self.reference!r} is not one of the variants")
        for variant in self.variants.values():
            variant.create()  # a wrong setting is found before anything runs


def read_family(name: str, folder: Path = EXPERIMENTS) -> Family:
    if not name.replace("-", "").isalnum():
        raise ValueError(f"Not a name of an experiment: {name!r}")
    with (folder / f"{name}.toml").open("rb") as file:
        document = tomllib.load(file)
    if set(document) != {"question", "reference", "variants"}:
        raise ValueError(f"{name}.toml needs question, reference and variants, and nothing else")
    variants = {}
    for key, value in document["variants"].items():
        if set(value) - {"model", "settings"}:
            raise ValueError(f"{name}.toml: {key} has more than a model and its settings")
        variants[key] = Variant(value["model"], value.get("settings", {}))
    return Family(name, document["question"], document["reference"], variants)


def folds(*, confirm: bool) -> tuple[Fold, ...]:
    return tuple(fold for fold in FOLDS if confirm or fold is not CONFIRMING_FOLD)


# ---- one run ----


@dataclass(frozen=True)
class Forecasted:
    """A forecast before anybody looked at the outcome."""

    ref: str
    fixture_id: int
    competition: str
    start_year: int
    cutoff: datetime
    teams: tuple[str, str]
    forecast: Forecast


def forecast_fold(
    dataset: Dataset, model: Model, fold: Fold, fit_outcomes: Mapping[int, Outcome], timing: Timing
) -> list[Forecasted]:
    """Fits on the earlier seasons, then goes through all seasons in order and forecasts those of the fold."""
    require_readable((*fold.fit, fold.score))
    if max(fold.fit) >= fold.score:
        raise ValueError(f"{fold.name} would be fitted on the season it is scored on, or a later one")
    known = dataset.through(fold.score)
    _require_the_past(known, fold, timing)
    forecaster = model.fit(Training(known, fold.fit, fit_outcomes, timing))
    found = []
    for moment in replay(known, timing):
        for season in moment.seasons:
            forecaster.start_season(season)
        for result in moment.results:
            forecaster.learn(result)
        for match in moment.matches:
            if match.start_year == fold.score:
                teams = (dataset.team_refs[match.home_team_id], dataset.team_refs[match.away_team_id])
                found.append(
                    Forecasted(
                        match.ref, match.fixture_id, match.competition, match.start_year, moment.cutoff, teams,
                        forecaster.forecast(match),
                    )
                )  # fmt: skip
    return found


def _require_the_past(dataset: Dataset, fold: Fold, timing: Timing) -> None:
    """Everything fitted on must have been known before the first forecast of the scored season."""
    first = min(moment for f in dataset.fixtures if f.start_year == fold.score and (moment := timing.cutoff(f)))
    late = [
        fixture.ref
        for fixture in dataset.fixtures
        if fixture.start_year in fold.fit
        for row in fixture.results
        if row["available_at"] is not None and row["available_at"] + timing.longest_delay >= first
    ]
    if late:
        raise ValueError(f"{fold.name}: results of the fitted seasons were not known in time: {late[:3]}")


def score(forecasts: Iterable[Forecasted], outcomes: Mapping[int, Outcome]) -> list[Scored]:
    """Joins forecasts with outcomes. Every match that may be scored must have been forecast, so that no model
    can leave out what it finds difficult."""
    forecasts = list(forecasts)
    require_readable(one.start_year for one in forecasts)
    if missing := set(outcomes) - {one.fixture_id for one in forecasts}:
        raise ValueError(f"{len(missing)} matches have an outcome but no forecast")
    found = []
    for one in sorted(forecasts, key=lambda one: one.ref):
        if one.fixture_id in outcomes:
            probabilities = (one.forecast.home, one.forecast.draw, one.forecast.away)
            outcome = OUTCOMES.index(outcomes[one.fixture_id])
            found.append(
                Scored(one.ref, one.competition, one.start_year, one.cutoff, one.teams, probabilities, outcome)
            )
    return found


def metrics(scored: Sequence[Scored]) -> dict[str, Any]:
    """All of it, by season and by competition."""

    def of(chosen: Sequence[Scored]) -> dict[str, Any]:
        return summary(np.array([one.probabilities for one in chosen]), np.array([one.outcome for one in chosen]))

    years = sorted({one.start_year for one in scored})
    competitions = sorted({one.competition for one in scored})
    return {
        "all": of(scored),
        "seasons": {str(year): of([one for one in scored if one.start_year == year]) for year in years},
        "competitions": {name: of([one for one in scored if one.competition == name]) for name in competitions},
    }


# ---- files and fingerprints ----


def forecasts_document(forecasts: Iterable[Forecasted]) -> str:
    """One line per match, without outcomes or generated ids, so equal forecasts give the same file everywhere."""
    lines = [
        json.dumps([one.ref, one.cutoff.isoformat(), *one.forecast], ensure_ascii=False)
        for one in sorted(forecasts, key=lambda one: one.ref)
    ]
    return "\n".join(lines) + "\n"


def digest(value: Any) -> str:
    content = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
    return sha256(content.encode()).hexdigest()
