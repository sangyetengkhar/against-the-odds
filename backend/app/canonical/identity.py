"""Which of our teams a source means.

Order: the source's own identifier, if it is already linked; otherwise the exact name in the
same country, as that source writes it. Anything else is left for a person to decide. Names are
never matched approximately: a wrong merge silently mixes two clubs' results, while an
unresolved name only stops an import.
"""

import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from sqlalchemy import Connection, text


class NameMethod(StrEnum):
    """How a spelling was tied to a team."""

    SOURCE_LIST = "source_list"  # the source's own club list gives it for that club
    REVIEWED = "reviewed"  # decided by a person


class LinkMethod(StrEnum):
    """How an identifier was tied to a team."""

    SOURCE_ID = "source_id"  # the source itself states the identity
    EXACT_NAME = "exact_name"
    REVIEWED = "reviewed"  # decided by a person


@dataclass(frozen=True)
class TeamReference:
    """A team as one source describes it."""

    source: str
    country_code: str
    name: str
    external_id: str | None = None


class IdentityConflictError(RuntimeError):
    """A source's name or identifier already belongs to another team."""


_BY_ID: Final = text("""
    SELECT x.team_id FROM team_external_ids x JOIN data_sources s ON s.id = x.source_id
    WHERE s.key = :source AND x.external_id = :external_id
""")
_BY_NAME: Final = text("""
    SELECT n.team_id FROM team_names n JOIN data_sources s ON s.id = n.source_id
    WHERE s.key = :source AND n.country_code = :country_code AND n.name = :name
""")
_ADD_NAME: Final = text("""
    INSERT INTO team_names (source_id, country_code, name, team_id, method, evidence)
    SELECT id, :country_code, :name, :team_id, :method, :evidence FROM data_sources WHERE key = :source
    ON CONFLICT (source_id, country_code, name) DO NOTHING
""")
_UPDATE_EVIDENCE: Final = text("""
    UPDATE team_names n SET evidence = :evidence FROM data_sources s
    WHERE s.id = n.source_id AND s.key = :source AND n.country_code = :country_code AND n.name = :name
      AND n.team_id = :team_id AND n.method = :method AND n.evidence <> :evidence
""")
_ADD_ID: Final = text("""
    INSERT INTO team_external_ids (source_id, external_id, team_id, method)
    SELECT id, :external_id, :team_id, :method FROM data_sources WHERE key = :source
    ON CONFLICT (source_id, external_id) DO NOTHING
""")


def clean_name(name: str) -> str:
    """One spelling per name: composed accents and single spaces. Letters and case are kept."""
    return " ".join(unicodedata.normalize("NFC", name).split())


def resolve_team(connection: Connection, reference: TeamReference) -> int | None:
    """Our team id, or None when a person has to decide.

    Raises IdentityConflictError when the identifier and the name belong to different teams.
    """
    by_name = connection.execute(
        _BY_NAME,
        {
            "source": reference.source,
            "country_code": reference.country_code,
            "name": clean_name(reference.name),
        },
    ).scalar_one_or_none()
    if reference.external_id is None:
        return by_name
    by_id = connection.execute(
        _BY_ID, {"source": reference.source, "external_id": reference.external_id}
    ).scalar_one_or_none()
    if by_id is not None and by_name is not None and by_id != by_name:
        raise IdentityConflictError(
            f"{reference.source}: identifier {reference.external_id} is team {by_id}, "
            f"but the name {clean_name(reference.name)!r} is team {by_name}"
        )
    return by_id if by_id is not None else by_name


def add_name(connection: Connection, reference: TeamReference, team_id: int, method: NameMethod, evidence: str) -> bool:
    """Records the reference's name as the team's. False if it already was; a name that belongs to
    another team is refused, never moved. A better reason for the same decision replaces the old one."""
    name = clean_name(reference.name)
    parameters = {
        "source": reference.source,
        "country_code": reference.country_code,
        "name": name,
        "team_id": team_id,
        "method": method.value,
        "evidence": evidence,
    }
    added = connection.execute(_ADD_NAME, parameters).rowcount == 1
    if not added:
        connection.execute(_UPDATE_EVIDENCE, parameters)
    owner = connection.execute(_BY_NAME, parameters).scalar_one_or_none()
    _check_owner(reference.source, f"name {name!r}", owner, team_id)
    return added


def add_external_id(connection: Connection, source: str, external_id: str, team_id: int, method: LinkMethod) -> bool:
    """Records the source's identifier as the team's, with the same rules as add_name."""
    parameters = {"source": source, "external_id": external_id, "team_id": team_id, "method": method.value}
    added = connection.execute(_ADD_ID, parameters).rowcount == 1
    owner = connection.execute(_BY_ID, parameters).scalar_one_or_none()
    _check_owner(source, f"identifier {external_id}", owner, team_id)
    return added


def _check_owner(source: str, what: str, owner: int | None, team_id: int) -> None:
    if owner is None:
        raise IdentityConflictError(f"{source} is not a registered source")
    if owner != team_id:
        raise IdentityConflictError(f"{source}: the {what} already belongs to team {owner}, not {team_id}")
