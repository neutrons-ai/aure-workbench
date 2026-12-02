"""The catalog's history for the history page, from ``experiment/changes.jsonl``.

Each line of the log (:mod:`nr_workbench.experiment.changelog`) is one entry,
newest first: a save that changed a record, a pull that took Tiled's copy of
one, or a push that wrote one to Tiled. Each changed field is shown inline
when both its values are short and on one line, and otherwise as the
differences between them.

Nothing here reads the network. Tiled's own versions of a record are fetched
on request (:meth:`nr_workbench.web.project.ProjectData.record_tiled_history`).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from nr_workbench.experiment.changelog import (
    CHANGES_FILE,
    EXPERIMENT_RECORD,
    HOW_PULL,
    HOW_PUSH,
)
from nr_workbench.web.history import unified

#: A value longer than this, or on more than one line, is shown as a diff.
INLINE = 80


def read_log(directory: Path) -> tuple[list[dict[str, Any]], int]:
    """The log's lines in the order they were written, and how many could
    not be read: a line a git merge left marked, or one cut short.

    Args:
        directory: The catalog's directory, ``experiment/``.
    """
    path = Path(directory) / CHANGES_FILE
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return [], 0
    lines: list[dict[str, Any]] = []
    unreadable = 0
    for raw in text.split("\n"):
        if not raw.strip():
            continue
        try:
            line = json.loads(raw)
        except ValueError:
            unreadable += 1
            continue
        if isinstance(line, dict) and isinstance(line.get("record"), str):
            lines.append(line)
        else:
            unreadable += 1
    return lines, unreadable


def catalog_history(
    root: Path,
    directory: Path,
    record: str | None = None,
    held: Iterable[str] = (),
) -> dict[str, Any]:
    """The history page's content.

    Args:
        root: The project, for the links to each sample's page.
        directory: The catalog's directory.
        record: The one record to show; every record when ``None``.
        held: The records the catalog holds, by their names in the log.

    Returns:
        ``record``, its ``link`` (the page it is edited on), ``groups`` (the
        records to choose from: the experiment's context, each sample and
        each run the catalog holds or the log names, and the one shown,
        grouped, as ``label`` and ``records``), ``entries`` (newest first)
        and ``unreadable`` (the lines that could not be read).
    """
    lines, unreadable = read_log(directory)
    named = {EXPERIMENT_RECORD, *held, *(line["record"] for line in lines)}
    if record:
        named.add(record)
    chosen = [line for line in lines if record is None or line["record"] == record]
    # Newest first: of two lines of one second, the one written later.
    ordered = [
        line
        for _, line in sorted(
            enumerate(chosen),
            key=lambda item: (str(item[1].get("at") or ""), item[0]),
            reverse=True,
        )
    ]
    return {
        "record": record,
        "link": _link(root, record) if record else None,
        "groups": _groups(named),
        "entries": [_entry(root, line) for line in ordered],
        "unreadable": unreadable,
    }


def _groups(names: set[str]) -> list[dict[str, Any]]:
    """*names* grouped for the record picker, in its order: the experiment's
    context, samples by id, runs by number, and anything else."""

    def group(name: str) -> int:
        if name == EXPERIMENT_RECORD:
            return 0
        if name.startswith("samples/"):
            return 1
        return 2 if name.startswith("runs/") else 3

    labels = ("The experiment", "Samples", "Runs", "Other")
    return [
        {"label": label, "records": mine}
        for number, label in enumerate(labels)
        if (mine := sorted((n for n in names if group(n) == number), key=_order))
    ]


def _order(name: str) -> tuple[int, str]:
    """Runs by number, then kind; anything else by name."""
    run, _, kind = name.removeprefix("runs/").partition("-")
    if name.startswith("runs/") and run.isdigit():
        return (int(run), kind)
    return (0, name)


def _entry(root: Path, line: Mapping[str, Any]) -> dict[str, Any]:
    how = str(line.get("how") or "")
    rev = line.get("rev") if isinstance(line.get("rev"), Mapping) else {}
    was, now = rev.get("was"), rev.get("now")
    if how == HOW_PUSH:
        kind = "push"
        as_ = line.get("pushed_as")
        detail = f"to {line.get('where')}" + (f", as {as_}" if as_ else "")
    elif how == HOW_PULL:
        kind = "pull"
        as_ = line.get("pushed_as")
        detail = (
            f"Tiled's copy, pushed {line.get('pushed_at') or 'at a time not recorded'}"
            f" by {line.get('pushed_by') or 'someone not recorded'}"
            + (f" as {as_}" if as_ else "")
        )
    else:
        kind, detail = "change", ""
    if how == HOW_PUSH:
        revision = f"revision {now}"
    elif not was:
        revision = "made"
    elif not now:
        revision = "deleted"
    else:
        revision = f"revision {was} → {now}"
    fields = line.get("fields") if isinstance(line.get("fields"), Mapping) else {}
    return {
        "kind": kind,
        "at": line.get("at"),
        "who": line.get("who"),
        "how": how,
        "record": line["record"],
        "link": _link(root, line["record"]),
        "detail": detail,
        "revision": revision,
        "fields": [
            field_change(str(name), change.get("was"), change.get("now"))
            for name, change in fields.items()
            if isinstance(change, Mapping)
        ],
    }


def version_changes(
    before: Mapping[str, Any] | None, record: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """What one of Tiled's versions of a catalog record changed from the
    version *before* it: each changed field, as :func:`field_change` gives
    it. The first version, with none before it, gives each field it was made
    with."""
    from nr_workbench.tiled.history import NOT_PARTS, changed_parts

    if before is None:
        return [
            field_change(name, None, value)
            for name, value in record.items()
            if name not in NOT_PARTS and _text(value)
        ]
    return [
        field_change(name, before.get(name), record.get(name))
        for name in changed_parts(before, record)
    ]


def field_change(name: str, was: Any, now: Any) -> dict[str, Any]:
    """One field's change: its ``name``, ``was`` and ``now`` as the page writes
    them inline, and ``diff``, the differences between them when either is
    long or on several lines, ``None`` otherwise."""
    shown: dict[str, Any] = {"name": name, "was": _shown(was), "now": _shown(now)}
    if _short(was) and _short(now):
        shown["diff"] = None
    else:
        shown["diff"] = unified(
            _text(was), _text(now), f"{name}, before", f"{name}, after"
        )
    return shown


def _short(value: Any) -> bool:
    text = _text(value)
    return "\n" not in text and len(text) <= INLINE


def _text(value: Any) -> str:
    """A value as text: a record's nested value, such as its links, as
    formatted JSON, so that its differences read line by line."""
    if value is None:
        return ""
    if isinstance(value, Mapping | list):
        return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False)
    return str(value)


def _shown(value: Any) -> str:
    """A value as the page writes it inline."""
    if value is None:
        return "—"
    if value == "":
        return "(empty)"
    return _text(value)


def _link(root: Path, record: str) -> str | None:
    """The page a record is edited on: a sample's own page once it has a
    folder, and the Experiment page for the rest."""
    container, _, key = record.partition("/")
    if container == "samples" and key and (Path(root) / "samples" / key).is_dir():
        return f"/s/{key}"
    return "/experiment"
