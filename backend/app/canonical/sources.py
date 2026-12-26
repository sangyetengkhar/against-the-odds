"""What each data source allows. Five operations are decided separately, and anything that is
not explicitly allowed (denied, unknown or not recorded) is refused."""

from collections.abc import Iterable
from enum import StrEnum
from typing import Final

from sqlalchemy import Connection, text


class Operation(StrEnum):
    COLLECT = "collect"  # download or request it
    STORE = "store"  # keep it in the database
    DISPLAY = "display"  # show it publicly
    DERIVE = "derive"  # compute public forecasts from it
    TRAIN = "train"  # train a machine learning model on it


class Decision(StrEnum):
    ALLOWED = "allowed"
    DENIED = "denied"
    UNKNOWN = "unknown"


class SourcePermissionError(RuntimeError):
    """An operation on a source's data is not known to be allowed."""


_DECISION: Final = text("""
    SELECT p.decision FROM data_sources s
    LEFT JOIN source_permissions p ON p.source_id = s.id AND p.operation = :operation
    WHERE s.key = :key
""")


def is_allowed(connection: Connection, operation: Operation, source_key: str) -> bool:
    try:
        require_permission(connection, operation, [source_key])
    except SourcePermissionError:
        return False
    return True


def require_permission(connection: Connection, operation: Operation, source_keys: Iterable[str]) -> None:
    """Raises SourcePermissionError unless every source allows the operation.

    A value combined from several sources needs all of them, so callers pass every source that
    contributed. No source at all is refused: data must always have a known origin.
    """
    keys = sorted(set(source_keys))
    if not keys:
        raise SourcePermissionError(f"Refused to {operation} data without a source")
    refused = []
    for key in keys:
        row = connection.execute(_DECISION, {"key": key, "operation": operation}).one_or_none()
        decision = "source not registered" if row is None else row.decision or "not recorded"
        if decision != Decision.ALLOWED:
            refused.append(f"{key} ({decision})")
    if refused:
        raise SourcePermissionError(f"Not allowed to {operation} data from: {', '.join(refused)}")
