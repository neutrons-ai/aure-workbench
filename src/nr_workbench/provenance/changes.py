"""Each change to a fit's files after it ran: who, when, how, and what.

A fit's result directory is not frozen. ``nrw note`` and ``nrw assess`` write
its ``NOTES.md`` and ``assessment.json``, a person edits ``NOTES.md`` by hand,
and a pull writes a colleague's fit. Each of these is a ``change`` event,
appended to ``.nrw/index.jsonl`` as curation is, never rewritten, with who and
when, how, and each file's sha256 before and after.

**What is tracked.** The files a fit's record on Tiled carries
(:data:`nr_workbench.tiled.analysis.FILES` and ``JSON_FILES``), so the log
covers exactly what a push shows others. Every version of the two meant to be
edited, ``NOTES.md`` and ``model.md``, is also kept as a file, beside the fit's
results: ``samples/<sample>/history/<fit_id>/<when>-NOTES.md``. The others are
frozen when the fit runs, and a change to one is logged by its digest.

**A change nrw did not make** is found by its digest: :func:`notice` compares
each file with the digest the log last gave it, and logs what differs as
"edited outside nrw", with the file's modification time and who found it --
who edited it nrw cannot know. A fit the log has never seen gets one "first
seen" event, so a project started before the log has a history from then on.

**Two copies.** An event with ``copy`` ``"here"`` says what this project's
files are. One with ``copy`` ``"tiled"`` says what a version on Tiled holds
that differs from them, as a pull found it; it says nothing about the files
here, so it is never compared with them.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nr_workbench.project.layout import ProjectLayout
from nr_workbench.provenance.index import FitIndex

#: The index event kind.
EVENT_CHANGE = "change"

#: The index event a push to Tiled appends for each fit it writes: who pushed
#: it (``who``, and ``as``, the identity Tiled took the login to be), when,
#: and whether the record was written whole or its curation alone.
EVENT_TILED_PUSH = "tiled-push"

#: How a change was made.
HOW_FIT_RUN = "nrw fit run"
HOW_NOTE = "nrw note"
HOW_ASSESS = "nrw assess"
HOW_PULL = "nrw tiled pull"
HOW_OUTSIDE = "edited outside nrw"
HOW_FIRST_SEEN = "first seen"

#: Which copy an event describes.
COPY_HERE = "here"
COPY_TILED = "tiled"

#: The files kept as snapshots: those meant to be edited after the fit.
SNAPSHOTS = ("NOTES.md", "model.md", "assessment.json")

#: The folder beside ``results/`` that holds the snapshots.
HISTORY = "history"

#: A time as the log writes one, and the only form a snapshot is named from.
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


def tracked() -> tuple[str, ...]:
    """The files a fit's record carries, by their paths in its directory."""
    from nr_workbench.tiled.analysis import FILES, JSON_FILES

    return (*FILES, *JSON_FILES.values())


def digests(directory: Path) -> dict[str, str | None]:
    """Each tracked file's sha256, or ``None`` when it is not there."""
    return {name: _sha256(directory / name) for name in tracked()}


def events_of(index: FitIndex, fit_id: str) -> list[dict[str, Any]]:
    """The fit's change events, oldest first."""
    return [
        entry
        for entry in index.entries()
        if entry.get("event") == EVENT_CHANGE and entry.get("fit_id") == fit_id
    ]


def logged(events: list[dict[str, Any]]) -> dict[str, str | None]:
    """What the log last said each file here is, from *events* (oldest
    first); a file it never named is absent."""
    state: dict[str, str | None] = {}
    for event in events:
        if event.get("copy", COPY_HERE) != COPY_HERE:
            continue
        for name, change in (event.get("files") or {}).items():
            if isinstance(change, Mapping):
                state[name] = change.get("now")
    return state


def history_dir(directory: Path) -> Path:
    """Where a fit's snapshots go: ``history/<fit_id>/`` beside its
    ``results/``."""
    return directory.parent.parent / HISTORY / directory.name


def notice(
    layout: ProjectLayout, index: FitIndex, entry: Mapping[str, Any], directory: Path
) -> dict[str, Any] | None:
    """Log what changed in a fit's files since the log last said, if anything.

    A fit the log has never seen gets a "first seen" event; files that differ
    from their last logged digest, an "edited outside nrw" one.

    Args:
        layout: The project.
        index: Its fit index.
        entry: The fit's index entry.
        directory: Its result directory.

    Returns:
        The event appended, or ``None`` when nothing changed.
    """
    fit_id = str(entry.get("fit_id") or directory.name)
    events = events_of(index, fit_id)
    now = digests(directory)
    if not events:
        files = {name: {"was": None, "now": sha} for name, sha in now.items() if sha}
        return _append(
            layout, index, entry, directory, HOW_FIRST_SEEN, files, who=_user()
        )
    before = logged(events)
    files = {}
    for name, sha in now.items():
        if sha == before.get(name) or (sha is None and name not in before):
            continue
        change: dict[str, Any] = {"was": before.get(name), "now": sha}
        if sha is not None:
            change["modified"] = _mtime(directory / name)
        files[name] = change
    if not files:
        return None
    return _append(
        layout,
        index,
        entry,
        directory,
        HOW_OUTSIDE,
        files,
        who=None,
        found_by=_user(),
    )


@contextmanager
def changing(
    layout: ProjectLayout,
    entry: Mapping[str, Any],
    directory: Path,
    how: str,
) -> Iterator[None]:
    """Log what the code inside changes in a fit's files, as *how*.

    Whatever changed before it, outside nrw, is logged first and apart
    (:func:`notice`), so the event says what this command did and nothing
    else. Nothing is logged when the code raises.
    """
    index = FitIndex(layout.index_file)
    notice(layout, index, entry, directory)
    before = digests(directory)
    yield
    after = digests(directory)
    files = {
        name: {"was": before[name], "now": sha}
        for name, sha in after.items()
        if sha != before[name]
    }
    if files:
        _append(layout, index, entry, directory, how, files, who=_user())


def log_written(
    layout: ProjectLayout, entry: Mapping[str, Any], directory: Path, how: str
) -> dict[str, Any] | None:
    """Log a fit's files as one command wrote them, all new: a fit run, or a
    pull that rebuilt the fit."""
    files = {
        name: {"was": None, "now": sha}
        for name, sha in digests(directory).items()
        if sha
    }
    if not files:
        return None
    index = FitIndex(layout.index_file)
    return _append(layout, index, entry, directory, how, files, who=_user())


def log_pushed(index: FitIndex, written: list[Any], where: str) -> None:
    """Log each fit a push to Tiled wrote, one ``tiled-push`` event each.

    Args:
        index: The project's fit index.
        written: The pushed :class:`~nr_workbench.tiled.context.Planned`
            items, in ``analysis/``.
        where: The ``analysis/`` node's address on the server.
    """
    for item in written:
        fields = item.record.fields
        index.append(
            {
                "fit_id": item.record.key,
                "sample": item.record.container,
                "who": fields.get("pushed_by"),
                "as": fields.get("pushed_as"),
                "at": fields.get("pushed_at"),
                "whole": "files" in fields,
                "where": f"{where}/{item.record.container}/{item.record.key}",
            },
            event=EVENT_TILED_PUSH,
        )


def adopt(index: FitIndex, entry: Mapping[str, Any], events: Any) -> int:
    """Append the events a pulled record carries that the index lacks, by
    their ids, as events of that record's fit: a record speaks for its own fit
    and its own files, never another's. Returns how many were appended.

    A record is another person's: an event is taken only in the shape the log
    reads (:func:`_well_formed`), and only with the fields it uses, so one that
    is not cannot stop every later reading of the index.
    """
    known = {
        entry.get("id")
        for entry in index.entries()
        if entry.get("event") == EVENT_CHANGE
    }
    added = 0
    for event in events if isinstance(events, list) else []:
        fields = _well_formed(event)
        if fields is None or fields["id"] in known:
            continue
        fields.update(
            fit_id=entry.get("fit_id"), sample=entry.get("sample"), copy=COPY_HERE
        )
        index.append(fields, event=EVENT_CHANGE)
        known.add(fields["id"])
        added += 1
    return added


#: An event's fields the log reads, each a string or ``None``.
_EVENT_FIELDS = ("id", "how", "who", "at", "found_by")

#: A file's change's fields the log reads, each a string or ``None``.
_CHANGE_FIELDS = ("was", "now", "modified")


def _well_formed(event: Any) -> dict[str, Any] | None:
    """*event*'s fields the log reads, or ``None`` when it is not in their
    shape: a non-empty string ``id``, string-or-``None`` fields, and ``files``
    mapping each name to a change of string-or-``None`` digests. A snapshot's
    path is the pusher's, and is not taken."""
    if not isinstance(event, Mapping):
        return None
    if not isinstance(event.get("id"), str) or not event["id"]:
        return None
    if not all(_text_or_none(event.get(key)) for key in _EVENT_FIELDS):
        return None
    files = event.get("files")
    if not isinstance(files, Mapping):
        return None
    kept: dict[str, dict[str, Any]] = {}
    for name, change in files.items():
        if not isinstance(name, str) or not isinstance(change, Mapping):
            return None
        if not all(_text_or_none(change.get(key)) for key in _CHANGE_FIELDS):
            return None
        kept[name] = {key: change[key] for key in _CHANGE_FIELDS if key in change}
    fields = {key: event[key] for key in _EVENT_FIELDS if key in event}
    fields["files"] = kept
    return fields


def _text_or_none(value: Any) -> bool:
    return value is None or isinstance(value, str)


def carried(index: FitIndex, fit_id: str) -> list[dict[str, Any]]:
    """The events a fit's record carries to Tiled: the changes to its files.

    A pull's own event stays here: it says what was copied, not a change to
    the fit, and it records the digests of this project's rebuilt files. So do
    events about Tiled's copy, and the snapshots' paths, which are in this
    project; each version pushed is in Tiled's history of the record
    (`nrw tiled history`). A record pulled and pushed again carries what it
    was pulled with.
    """
    return [
        {
            **{key: value for key, value in event.items() if key != "event"},
            "files": {
                name: {key: value for key, value in change.items() if key != "snapshot"}
                for name, change in (event.get("files") or {}).items()
                if isinstance(change, Mapping)
            },
        }
        for event in events_of(index, fit_id)
        if event.get("copy", COPY_HERE) == COPY_HERE and event.get("how") != HOW_PULL
    ]


def tiled_differs(
    layout: ProjectLayout,
    entry: Mapping[str, Any],
    directory: Path,
    there: Mapping[str, Any],
    *,
    write: bool = True,
) -> list[dict[str, Any]]:
    """The carried files Tiled's version of a fit holds differently from here.

    Each differing ``NOTES.md`` or ``model.md`` is kept as a snapshot, named
    for when its version was pushed, and logged once as Tiled's copy. Nothing
    here is overwritten.

    Args:
        layout: The project.
        entry: The fit's index entry.
        directory: Its result directory here.
        there: Its record on Tiled.
        write: Keep and log; ``False`` only says.

    Returns:
        One item per differing file: its ``name``, ``snapshot`` (its path in
        the project, or ``None`` for a file not kept, or with ``write`` off),
        and who pushed Tiled's version and when.
    """
    from nr_workbench.tiled.analysis import FILES

    carried_files = there.get("files")
    if not isinstance(carried_files, Mapping):
        carried_files = {}
    index = FitIndex(layout.index_file)
    fit_id = str(entry.get("fit_id") or directory.name)
    # Each version of Tiled's already logged, and the snapshot it was kept as.
    seen = {
        (name, change.get("now")): change.get("snapshot")
        for event in events_of(index, fit_id)
        if event.get("copy") == COPY_TILED
        for name, change in (event.get("files") or {}).items()
        if isinstance(change, Mapping)
    }
    signed = {key: there.get(key) for key in ("pushed_by", "pushed_as", "pushed_at")}
    differing: list[dict[str, Any]] = []
    files: dict[str, Any] = {}
    for name in FILES:
        item = carried_files.get(name)
        if not isinstance(item, Mapping):
            continue
        data = str(item.get("text") or "").encode("utf-8")
        sha = hashlib.sha256(data).hexdigest()
        here = _sha256(directory / name)
        if sha == here:
            continue
        snapshot = seen.get((name, sha))
        if write and (name, sha) not in seen:
            change: dict[str, Any] = {"here": here, "now": sha}
            if name in SNAPSHOTS:
                stamp = _stamp_of(signed["pushed_at"])
                snapshot = _keep(layout, directory, name, data, stamp, "tiled")
                change["snapshot"] = snapshot
            files[name] = change
        differing.append({"name": name, "snapshot": snapshot, **signed})
    if files:
        fields = {
            "id": secrets.token_hex(6),
            "fit_id": fit_id,
            "sample": entry.get("sample"),
            "how": HOW_PULL,
            "who": _user(),
            "at": _now(),
            "copy": COPY_TILED,
            "files": files,
            **signed,
        }
        index.append(fields, event=EVENT_CHANGE)
    return differing


def _append(
    layout: ProjectLayout,
    index: FitIndex,
    entry: Mapping[str, Any],
    directory: Path,
    how: str,
    files: dict[str, dict[str, Any]],
    *,
    who: str | None,
    found_by: str | None = None,
) -> dict[str, Any]:
    """Append one change event, keeping a snapshot of each snapshot file it
    gives a new version of."""
    at = _now()
    for name, change in files.items():
        if name in SNAPSHOTS and change.get("now"):
            data = (directory / name).read_bytes()
            change["snapshot"] = _keep(layout, directory, name, data, _stamp_of(at))
    fields: dict[str, Any] = {
        "id": secrets.token_hex(6),
        "fit_id": str(entry.get("fit_id") or directory.name),
        "sample": entry.get("sample"),
        "how": how,
        "who": who,
        "at": at,
        "copy": COPY_HERE,
        "files": files,
    }
    if found_by is not None:
        fields["found_by"] = found_by
    index.append(fields, event=EVENT_CHANGE)
    return {"event": EVENT_CHANGE, **fields}


def _keep(
    layout: ProjectLayout,
    directory: Path,
    name: str,
    data: bytes,
    stamp: str,
    source: str = "",
) -> str:
    """Write one version of *name*, byte for byte, into the fit's history
    folder; its path in the project. Two versions in the same second are told
    apart by a count.

    Raises:
        ValueError: The name would put it outside that folder.
    """
    folder = history_dir(directory)
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{stamp}-{source + '-' if source else ''}{name}"
    target, count = folder / stem, 1
    while target.exists() and target.read_bytes() != data:
        count += 1
        target = folder / f"{stamp}-{count}-{source + '-' if source else ''}{name}"
    if target.resolve().parent != folder.resolve():
        raise ValueError(f"{stem} names a place outside {folder}")
    if not target.exists():
        target.write_bytes(data)
    return target.relative_to(layout.root).as_posix()


def _sha256(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _mtime(path: Path) -> str:
    moment = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp_of(at: Any) -> str:
    """A time as a snapshot's name starts: ``20261201T191648Z``. A time that
    is not ISO-8601 UTC to the second -- a record's, which another person
    wrote -- names nothing, and now is used instead."""
    text = at if isinstance(at, str) and _STAMP.fullmatch(at) else _now()
    return text.replace("-", "").replace(":", "")


def _user() -> str:
    from nr_workbench.provenance.curation import current_user

    return current_user()
