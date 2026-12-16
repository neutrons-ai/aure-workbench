"""A record on Tiled, version by version: a fit's, or a catalog record's.

Each push that changes a record replaces its metadata, and Tiled keeps the
metadata it replaced as a numbered revision, with the time it was replaced.
Every version carries the record's own ``pushed_by``, ``pushed_as`` and
``pushed_at``, so the versions say who pushed what, and when. This reads them;
it writes nothing.

A catalog record is named as the catalog's log names it: ``experiment``,
``samples/<id>`` or ``runs/<run>-<kind>``. A run's or a sample's is a node in
``context/``. The experiment's context is kept in ``context/``'s own metadata,
beside the header a push writes there, so its versions are those of
``context/`` in which it differs from the version before.

Tiled's client pages a slice of revisions wrongly past its first page, so the
revisions are read one by one.
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from nr_workbench.experiment.changelog import EXPERIMENT_RECORD
from nr_workbench.tiled.analysis import ANALYSIS_TREE, FILES

#: Record fields that say who pushed a version, not what it holds.
SIGNATURE = ANALYSIS_TREE.ignore

#: Record fields that are not parts of the record: who pushed it; a fit's log
#: of changes to its files, which changes whenever a file does; and a catalog
#: record's revision and the time of its last edit, this project's own count.
NOT_PARTS = (*SIGNATURE, "changes", "rev", "updated_at")


class FitNotOnTiled(LookupError):
    """No fit on Tiled has the id asked for, or several do."""


class RecordNotOnTiled(LookupError):
    """No catalog record on Tiled has the name asked for."""


def is_record(name: str) -> bool:
    """Whether *name* names a catalog record rather than a fit."""
    from nr_workbench.tiled.context import MEASUREMENTS, RUNS, SAMPLES

    return name == EXPERIMENT_RECORD or name.startswith(
        (f"{RUNS}/", f"{MEASUREMENTS}/", f"{SAMPLES}/")
    )


def find_record(
    experiment: Any, name: str, where: str, *, path: str
) -> tuple[Any, str | None]:
    """The node that holds catalog record *name*, and the key of its metadata
    the record is under: ``None`` when the metadata is the record.

    Args:
        experiment: The experiment's node.
        name: ``experiment``, ``samples/<id>``, or a measurement: as nrw
            names it, ``runs/<run>-<kind>``, or as the experiment's schema
            set names it on Tiled (``measurements/<run>-<kind>`` in a
            facility's).
        where: The ``context/`` node's address, for the refusal.
        path: The experiment's node's path, whose schema set names the
            containers.

    Raises:
        RecordNotOnTiled: *name* is not such a name, or Tiled holds no such
            record.
    """
    from nr_workbench.tiled.context import (
        CONTEXT,
        CONTEXT_TREE,
        EXPERIMENT,
        RUNS,
        SAMPLES,
    )
    from nr_workbench.tiled.schema import schema_set_for

    schema_set = schema_set_for(path)
    container, _, key = name.partition("/")
    kept = container if container in (RUNS, SAMPLES) else None
    kept = kept or CONTEXT_TREE.kept(container, schema_set)
    if name != EXPERIMENT_RECORD and (
        kept not in (RUNS, SAMPLES) or not key or "/" in key
    ):
        runs = CONTEXT_TREE.on_tiled(RUNS, schema_set)
        raise RecordNotOnTiled(
            f"{name} names no catalog record: name one as experiment, "
            f"samples/<id> or {runs}/<run>-<kind>."
        )
    try:
        context = experiment[CONTEXT]
        if name == EXPERIMENT_RECORD:
            if not isinstance(dict(context.metadata).get(EXPERIMENT), Mapping):
                raise KeyError(name)
            return context, EXPERIMENT
        return context[CONTEXT_TREE.on_tiled(kept, schema_set)][key], None
    except KeyError:
        raise RecordNotOnTiled(
            f"No {name} in {where}: it has not been pushed from this experiment."
        ) from None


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


def versions(node: Any, part: str | None = None) -> list[Version]:
    """Every version of the record at *node*, oldest first, ending with now.

    Args:
        node: A fit's node in ``analysis/``, or a catalog record's.
        part: The key of *node*'s metadata the record is under, from
            :func:`find_record`; ``None`` when the metadata is the record.
    """
    from nr_workbench.tiled.schema import as_kept

    revisions = node.metadata_revisions
    found = []
    for position in range(len(revisions)):
        revision = revisions[position]
        attributes = revision.get("attributes") or {}
        found.append(
            Version(
                number=int(revision.get("revision_number") or position + 1),
                record=as_kept(
                    attributes.get("specs") or (), attributes.get("metadata") or {}
                ),
                replaced_at=_stamp(attributes.get("time_updated")),
            )
        )
    found.sort(key=lambda version: version.number)
    last = found[-1].number if found else 0
    now = as_kept(getattr(node, "specs", None) or (), node.metadata)
    found.append(Version(number=last + 1, record=now, current=True))
    return found if part is None else _of_part(found, part)


def _of_part(found: list[Version], part: str) -> list[Version]:
    """The versions of the record under *part*: those in which it differs from
    the version before, each standing until the last of its run is replaced.
    A version without it, from before it was first written, is left out."""
    kept: list[Version] = []
    for version in found:
        record = version.record.get(part)
        if not isinstance(record, Mapping):
            continue
        if kept and kept[-1].record == record:
            kept[-1] = replace(
                kept[-1], replaced_at=version.replaced_at, current=version.current
            )
            continue
        kept.append(replace(version, record=dict(record)))
    return kept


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


def field_diff(older: Version, newer: Version, name: str) -> list[str]:
    """One field's text differences between two versions of a catalog
    record, as a unified diff; empty when it is the same in both."""
    return list(
        difflib.unified_diff(
            _value(older.record.get(name)).splitlines(keepends=True),
            _value(newer.record.get(name)).splitlines(keepends=True),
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


def _value(value: Any) -> str:
    """A field's value as text, ending with a line end, so that a diff of two
    values without one reads as two lines."""
    text = "" if value is None else str(value)
    return text if not text or text.endswith("\n") else text + "\n"


def _stamp(value: Any) -> str | None:
    """A revision's time as ISO-8601 UTC; the client gives a datetime."""
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=UTC)
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None if value is None else str(value)
