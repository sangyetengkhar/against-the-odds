"""The models that an experiment file may name, with their settings as keyword arguments."""

from collections.abc import Callable, Mapping
from typing import Any, Final

from research.elo import Elo
from research.form import RecentForm
from research.models import Model, OutcomeFrequencies, Uniform
from research.original import CalibratedEngine, OriginalEngine

MODELS: Final[Mapping[str, Callable[..., Model]]] = {
    "uniform": Uniform,
    "outcome-frequencies": OutcomeFrequencies,
    "recent-form": RecentForm,
    "original-engine": OriginalEngine,
    "calibrated-original-engine": CalibratedEngine,
    "elo": Elo,
}


def create_model(name: str, settings: Mapping[str, Any]) -> Model:
    if name not in MODELS:
        raise ValueError(f"There is no model {name!r}")
    return MODELS[name](**settings)
