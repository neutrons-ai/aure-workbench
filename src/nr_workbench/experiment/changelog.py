"""Who changed the catalog, when, how, and what.

Each save of the catalog appends one line to ``experiment/changes.jsonl`` for
each record whose revision it moved:

- ``at``: when, the time the save stamped on the records;
- ``who``: the login of whoever saved it;
- ``how``: what saved it, one of the ``HOW_*`` names here;
- ``record``: ``experiment``, ``samples/<id>`` or ``runs/<run>-<kind>``, the
  names a push gives them on Tiled;
- ``rev``: the record's revision, ``was`` and ``now``; ``0`` on the side where
  the record does not exist (made, or a sample deleted);
- ``fields``: each field that changed, its value ``was`` and ``now``; ``null``
  on the side where the record does not exist.

A line a pull writes also says who pushed the values it took from Tiled:
``pushed_by``, ``pushed_at`` and ``pushed_as``, as Tiled's copy records them.

A push changes no record here, and logs one line for each record it wrote to
Tiled: ``how`` is ``nrw tiled push``, ``rev`` the revision pushed (``was`` and
``now`` the same), ``fields`` empty, ``pushed_as`` the identity the push
authenticated as, and ``where`` the record's address on Tiled.

Values are written whole: the catalog's fields are short text, and the line
then says what the record held without anything else to read.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from nr_workbench.experiment.model import EXPERIMENT_FIELDS, Catalog, RunKey

#: The log, in the catalog's directory.
CHANGES_FILE = "changes.jsonl"

#: What saved a change.
HOW_PAGE = "Experiment page"
HOW_ASSIGN = "nrw experiment assign"
HOW_ADOPT = "sample.md adopted"
HOW_PULL = "nrw tiled pull"
HOW_PUSH = "nrw tiled push"
HOW_ASSESSMENT = "nrw experiment answer"

#: The experiment's own context, as a record.
EXPERIMENT_RECORD = "experiment"

#: A record's bookkeeping, which ``rev`` stands for.
_BOOKKEEPING = ("rev", "updated_at")


def run_record(key: RunKey) -> str:
    """A run's name in the log: ``runs/234277-steady``."""
    return f"runs/{key.run}-{key.kind}"


def sample_record(sample_id: str) -> str:
    """A sample's name in the log: ``samples/S1``."""
    return f"samples/{sample_id}"


def lines_for(
    before: Catalog,
    after: Catalog,
    *,
    at: str,
    who: str,
    how: str,
    origins: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """One line per record whose revision differs between *before* and
    *after*: samples, then runs, then the experiment's context.

    *origins* holds, by record name, fields added to that record's line: for
    a pull, who pushed the values it took from Tiled.
    """
    from nr_workbench.experiment.store import run_fields, sample_fields

    common = {"at": at, "who": who, "how": how}
    lines: list[dict[str, Any]] = []
    for sample_id in sorted(set(before.samples) | set(after.samples)):
        line = _line(
            sample_record(sample_id),
            before.samples.get(sample_id),
            after.samples.get(sample_id),
            sample_fields,
        )
        if line:
            lines.append({**common, **line})
    for key in sorted(set(before.runs) | set(after.runs)):
        line = _line(
            run_record(key), before.runs.get(key), after.runs.get(key), run_fields
        )
        if line:
            lines.append({**common, **line})
    line = _line(
        EXPERIMENT_RECORD,
        before.experiment if before.experiment.rev else None,
        after.experiment if after.experiment.rev else None,
        lambda entry: {name: getattr(entry, name) for name in EXPERIMENT_FIELDS},
    )
    if line:
        lines.append({**common, **line})
    found = origins or {}
    return [{**line, **found.get(line["record"], {})} for line in lines]


def pushed_lines(
    records: Iterable[tuple[str, int]],
    *,
    at: str,
    who: str,
    pushed_as: str | None,
    where: str,
) -> list[dict[str, Any]]:
    """One line per record a push wrote to Tiled.

    Args:
        records: Each record's name and the revision pushed.
        at: When the push wrote them.
        who: Who pushed: the login.
        pushed_as: The identity the push authenticated as.
        where: The address of ``context/`` on Tiled. A run's or a sample's
            record is under it; the experiment's context is its metadata.
    """
    return [
        {
            "at": at,
            "who": who,
            "how": HOW_PUSH,
            "record": name,
            "rev": {"was": rev, "now": rev},
            "fields": {},
            "pushed_as": pushed_as,
            "where": where if name == EXPERIMENT_RECORD else f"{where}/{name}",
        }
        for name, rev in records
    ]


def read(directory: Path) -> tuple[list[dict[str, Any]], int]:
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


def append(directory: Path, lines: list[dict[str, Any]]) -> None:
    """Append *lines* to the log in *directory*, in one write.

    The caller holds the catalog's lock, which every save takes.
    """
    if not lines:
        return
    text = "".join(
        json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n"
        for line in lines
    )
    with (Path(directory) / CHANGES_FILE).open("a", encoding="utf-8") as handle:
        handle.write(text)


def _line(
    record: str,
    was: Any,
    now: Any,
    fields_of: Callable[[Any], Mapping[str, Any]],
) -> dict[str, Any] | None:
    was_rev = was.rev if was is not None else 0
    now_rev = now.rev if now is not None else 0
    if was_rev == now_rev:
        return None
    before = dict(fields_of(was)) if was is not None else {}
    after = dict(fields_of(now)) if now is not None else {}
    fields = {
        name: {"was": before.get(name), "now": after.get(name)}
        for name in [*before, *(n for n in after if n not in before)]
        if name not in _BOOKKEEPING
        and before.get(name) != after.get(name)
        and not (_empty(before.get(name)) and _empty(after.get(name)))
    }
    return {"record": record, "rev": {"was": was_rev, "now": now_rev}, "fields": fields}


def _empty(value: Any) -> bool:
    # A field a record never filled in, on either side of it being made or
    # deleted, is not a change worth a line.
    return value is None or value == ""
