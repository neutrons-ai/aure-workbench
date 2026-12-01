"""A fit's record on Tiled, version by version.

Each push that changes a fit's record replaces its metadata, and Tiled keeps
the metadata it replaced as a numbered revision, with the time it was
replaced. Every version carries the record's own ``pushed_by``, ``pushed_as``
and ``pushed_at``, so the versions say who pushed what, and when. This reads
them; it writes nothing.

Tiled's client pages a slice of revisions wrongly past its first page, so the
revisions are read one by one.
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from nr_workbench.tiled.analysis import ANALYSIS_TREE, FILES

#: Record fields that say who pushed a version, not what it holds.
SIGNATURE = ANALYSIS_TREE.ignore

#: Record fields that are not parts of the fit: who pushed it, and the log of
#: changes to its files, which changes whenever a file does.
NOT_PARTS = (*SIGNATURE, "changes")


class FitNotOnTiled(LookupError):
    """No fit on Tiled has the id asked for, or several do."""


def find_fit(experiment: Any, fit: str, where: str) -> tuple[str, str, Any]:
    """The sample, fit id and node of the one fit in ``analysis/`` *fit* names:
    its id, or its end (the hash) or its start.

    Args:
        experiment: The experiment's node.
        fit: What names the fit.
        where: The ``analysis/`` node's address, for the refusal.

    Raises:
        FitNotOnTiled: No fit there matches, or several do.
    """
    from nr_workbench.tiled.context import read_remote

    remote = read_remote(experiment, ANALYSIS_TREE)
    found = list(remote.records)
    exact = [(sample, key) for sample, key in found if key == fit]
    matches = exact or [
        (sample, key)
        for sample, key in found
        if key.endswith(f"-{fit}") or key.startswith(fit)
    ]
    if not matches:
        raise FitNotOnTiled(
            f"No fit {fit} in {where}: it has not been pushed from this experiment."
        )
    if len(matches) > 1:
        named = ", ".join(f"{sample}/{key}" for sample, key in matches)
        raise FitNotOnTiled(f"{fit} names several fits in {where}: {named}.")
    sample, key = matches[0]
    return sample, key, remote.containers[sample][key]


@dataclass(frozen=True)
class Version:
    """One version of a fit's record.

    Attributes:
        number: Its number: Tiled's revision number, and for the record as
            it is now, one more than the last revision.
        record: The record's fields.
        replaced_at: When Tiled replaced it, ISO-8601 UTC; ``None`` for the
            record as it is now, or when Tiled gave no time.
        current: Whether it is the record as it is now.
    """

    number: int
    record: Mapping[str, Any]
    replaced_at: str | None = None
    current: bool = False


def versions(node: Any) -> list[Version]:
    """Every version of the record at *node*, oldest first, ending with now.

    Args:
        node: A fit's node in ``analysis/``.
    """
    revisions = node.metadata_revisions
    found = []
    for position in range(len(revisions)):
        revision = revisions[position]
        attributes = revision.get("attributes") or {}
        found.append(
            Version(
                number=int(revision.get("revision_number") or position + 1),
                record=dict(attributes.get("metadata") or {}),
                replaced_at=_stamp(attributes.get("time_updated")),
            )
        )
    found.sort(key=lambda version: version.number)
    last = found[-1].number if found else 0
    found.append(Version(number=last + 1, record=dict(node.metadata), current=True))
    return found


def changed_parts(older: Mapping[str, Any], newer: Mapping[str, Any]) -> list[str]:
    """The parts of a record that differ between two versions.

    Each carried file is named by its file name (``NOTES.md``); every other
    part by its field. Who pushed a version and when, and its log of changes
    (:data:`NOT_PARTS`), are not parts.

    Args:
        older: The earlier version's record.
        newer: The later one's.

    Returns:
        The carried files first, in the order a record carries them, then
        the other fields, alphabetically.
    """
    old_files, new_files = _files(older), _files(newer)
    files = [
        name
        for name in (*FILES, *sorted((set(old_files) | set(new_files)) - set(FILES)))
        if _text(old_files.get(name)) != _text(new_files.get(name))
    ]
    fields = sorted(
        key
        for key in set(older) | set(newer)
        if key not in NOT_PARTS and key != "files" and older.get(key) != newer.get(key)
    )
    return files + fields


def file_diff(older: Version, newer: Version, name: str) -> list[str]:
    """One carried file's text differences between two versions, as a
    unified diff; empty when the file is the same in both."""
    return list(
        difflib.unified_diff(
            _text(_files(older.record).get(name)).splitlines(keepends=True),
            _text(_files(newer.record).get(name)).splitlines(keepends=True),
            fromfile=f"{name}, version {older.number}",
            tofile=f"{name}, version {newer.number}",
        )
    )


def signature(record: Mapping[str, Any]) -> str:
    """Who pushed a version and when, as a person reads it."""
    who = record.get("pushed_by") or "someone not recorded"
    as_ = record.get("pushed_as")
    when = record.get("pushed_at") or "at a time not recorded"
    return f"pushed {when} by {who}" + (f" as {as_}" if as_ else "")


def pairs(found: Sequence[Version]) -> list[tuple[Version, Version | None]]:
    """Each version with the one before it, newest first; the oldest has none."""
    ordered = list(found)
    return [
        (ordered[i], ordered[i - 1] if i > 0 else None)
        for i in range(len(ordered) - 1, -1, -1)
    ]


def _files(record: Mapping[str, Any]) -> dict[str, Any]:
    files = record.get("files")
    return dict(files) if isinstance(files, Mapping) else {}


def _text(carried: Any) -> str:
    """A carried file's text: a record holds ``{text, sha256, bytes}``."""
    if isinstance(carried, Mapping):
        return str(carried.get("text") or "")
    return "" if carried is None else str(carried)


def _stamp(value: Any) -> str | None:
    """A revision's time as ISO-8601 UTC; the client gives a datetime."""
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=UTC)
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None if value is None else str(value)
