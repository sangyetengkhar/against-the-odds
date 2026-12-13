"""The statistical prediction engine: a weighted model with Poisson goals (not machine learning).

Pure functions only: no FastAPI, database, network or application settings.
"""

from app.prediction.engine import (
    DISCLAIMER,
    MODEL_CONSTANTS,
    WEIGHTS,
    build_team_profile,
    is_finished,
    league_averages,
    poisson_probability,
    predict_match,
    relative_difference,
    scoreline_probabilities,
    summarise_head_to_head,
    to_whole_percentages,
)

__all__ = [
    "DISCLAIMER",
    "MODEL_CONSTANTS",
    "WEIGHTS",
    "build_team_profile",
    "is_finished",
    "league_averages",
    "poisson_probability",
    "predict_match",
    "relative_difference",
    "scoreline_probabilities",
    "summarise_head_to_head",
    "to_whole_percentages",
]
