"""When a fact became available, and which facts a question about the past may use.

A forecast for a past match must not see anything published later. Every fact a forecast could
use therefore records a status, a time and the basis for that time:

- verified: there is evidence that the fact was public by `available_at` (we observed it then, or
  the source's own timestamp says so).
- reconstructed: `available_at` follows from a stated assumption, for example that a season's
  format was known on its first day. It is not evidence of publication.
- unknown: no usable time. Such a fact is never returned for a past date, in either mode.

Strict mode uses verified facts only; reconstructed mode also accepts reconstructed ones. History
imported in bulk was first observed at the import, so strict mode finds almost nothing in it:
results based on reconstructed mode must say so.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any, Final, LiteralString


class Availability(StrEnum):
    VERIFIED = "verified"
    RECONSTRUCTED = "reconstructed"
    UNKNOWN = "unknown"


class QueryMode(StrEnum):
    STRICT = "strict"
    RECONSTRUCTED = "reconstructed"


ACCEPTED: Final[dict[QueryMode, tuple[Availability, ...]]] = {
    QueryMode.STRICT: (Availability.VERIFIED,),
    QueryMode.RECONSTRUCTED: (Availability.VERIFIED, Availability.RECONSTRUCTED),
}

# The condition every point-in-time query uses, on a table (or alias) named `fact`. A missing
# available_at (status unknown) makes the comparison null, so the row is left out.
AVAILABLE_FACT: Final[LiteralString] = "fact.availability = ANY(:accepted) AND fact.available_at <= :as_of"


def as_of_parameters(as_of: datetime, mode: QueryMode) -> dict[str, Any]:
    """The parameters of AVAILABLE_FACT."""
    if as_of.tzinfo is None:
        raise ValueError("as_of needs a time zone: a naive time could shift facts across a kick-off")
    return {"as_of": as_of, "accepted": [status.value for status in ACCEPTED[mode]]}
