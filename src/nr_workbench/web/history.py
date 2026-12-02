"""A fit's history for its page, from the fit index and nothing else.

One timeline, oldest first: the fit run; each change to its files, as
:mod:`nr_workbench.provenance.changes` logged it; what a person decided about
it (stars, discards, promotions, with their reasons); its pushes to Tiled and
publishes to ISAAC; and the copies of it a pull found on Tiled. Each version of
``NOTES.md`` and ``model.md`` kept beside the results comes with its
differences from the version before, so the page can show what changed, not
only that it did.

Nothing here reads the network. Tiled's own versions are fetched on request
(:meth:`nr_workbench.web.project.ProjectData.tiled_history`).
"""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any

from nr_workbench.notes import is_blank
from nr_workbench.provenance.changes import (
    COPY_TILED,
    EVENT_CHANGE,
    EVENT_TILED_PUSH,
    HOW_FIT_RUN,
    HOW_OUTSIDE,
    SNAPSHOTS,
)
from nr_workbench.provenance.curation import (
    EVENT_DELETE,
    EVENT_DISCARD,
    EVENT_PUBLISH,
    EVENT_RESTORE,
    EVENT_STAR,
    EVENT_UNSTAR,
)
from nr_workbench.provenance.index import EVENT_PROMOTE, EVENT_SUPERSEDE

#: What each decision is called on the page.
DECIDED = {
    EVENT_STAR: "starred",
    EVENT_UNSTAR: "unstarred",
    EVENT_DISCARD: "set aside",
    EVENT_RESTORE: "restored",
    EVENT_DELETE: "files deleted",
}


def fit_history(
    root: Path, entries: list[dict[str, Any]], fit_id: str, run: dict[str, Any]
) -> list[dict[str, Any]]:
    """The fit's timeline, oldest first.

    Args:
        root: The project.
        entries: Every index entry, oldest first.
        fit_id: The fit.
        run: Its index line: when it ran, and how.

    Returns:
        One item per event: ``kind`` (``run``, ``change``, ``decision``,
        ``push`` or ``publish``), ``at``, ``who``, ``title``, ``detail``, and
        for a change its ``files``, each with its ``diff`` against the
        version before, or its ``text`` when it is the first version kept.
    """
    items: list[dict[str, Any]] = []
    mine = [entry for entry in entries if entry.get("fit_id") == fit_id]
    # The run comes first, whatever its time says: everything after is about it.
    # A fit run logs its files as a change, which then stands for it.
    first = (
        []
        if any(
            entry.get("event") == EVENT_CHANGE and entry.get("how") == HOW_FIT_RUN
            for entry in mine
        )
        else [_run(run)]
    )
    yours: dict[str, str] = {}
    for entry in mine:
        event = entry.get("event")
        if event == EVENT_CHANGE:
            items.append(_change(root, entry, yours))
        elif event in DECIDED:
            items.append(_decision(entry, DECIDED[str(event)]))
        elif event == EVENT_PROMOTE:
            items.append(_decision(entry, f"promoted to {entry.get('label')}"))
        elif event == EVENT_TILED_PUSH:
            items.append(_push(entry))
        elif event == EVENT_PUBLISH:
            items.append(_publish(entry))
    for entry in entries:
        if entry.get("event") == EVENT_SUPERSEDE and entry.get("fit_id") == fit_id:
            label = entry.get("label")
            by = entry.get("superseded_by")
            items.append(
                _item(
                    "decision",
                    entry,
                    f"no longer {label}",
                    f"{by} was promoted to {label}" if by else "",
                )
            )
    # Stable: what was logged in one second keeps the order it was logged in.
    return first + sorted(items, key=lambda item: str(item.get("at") or ""))


def _item(kind: str, entry: dict[str, Any], title: str, detail: str = "") -> dict:
    return {
        "kind": kind,
        "at": entry.get("at"),
        "who": entry.get("who"),
        "title": title,
        "detail": detail,
    }


def _run(run: dict[str, Any]) -> dict[str, Any]:
    method = (run.get("settings") or {}).get("method") or run.get("method")
    chisq = run.get("chisq")
    detail = ", ".join(
        part
        for part in (
            str(method) if method else "",
            f"chi-squared {chisq:.4g}" if isinstance(chisq, int | float) else "",
        )
        if part
    )
    return {
        "kind": "run",
        "at": run.get("started_at"),
        "who": None,
        "title": "fit run",
        "detail": detail,
    }


def _change(root: Path, entry: dict[str, Any], yours: dict[str, str]) -> dict[str, Any]:
    """One change, each kept version with its differences from the one before.

    *yours* holds the text of each file as this project last kept it, and is
    brought up to date here; a copy found on Tiled is compared with it, and
    leaves it as it is.
    """
    tiled = entry.get("copy") == COPY_TILED
    how = str(entry.get("how") or "")
    if tiled:
        as_ = entry.get("pushed_as")
        title = "Tiled's copy differs from yours"
        detail = (
            f"found by {entry.get('how')}; pushed {entry.get('pushed_at')} by "
            f"{entry.get('pushed_by')}" + (f" as {as_}" if as_ else "")
        )
    elif how == HOW_OUTSIDE:
        title, detail = HOW_OUTSIDE, f"found by {entry.get('found_by')}"
    else:
        title, detail = how, ""
    files = []
    for name, change in sorted((entry.get("files") or {}).items()):
        change = change if isinstance(change, dict) else {}
        shown: dict[str, Any] = {
            "name": name,
            "gone": change.get("now") is None and not tiled,
            "added": change.get("was") is None and not tiled,
            "modified": change.get("modified"),
            "snapshot": change.get("snapshot"),
            "diff": None,
            "text": None,
        }
        text = _snapshot(root, change.get("snapshot"))
        if name in SNAPSHOTS and text is not None:
            before = yours.get(name)
            if before is not None:
                shown["diff"] = _diff(before, text, name, tiled=tiled)
            elif not is_blank(text):
                # An unfilled template is not a note: shown, its prompts read
                # as something someone wrote.
                shown["text"] = text.splitlines()
            if not tiled:
                yours[name] = text
        files.append(shown)
    item = _item("change", entry, title, detail)
    item.update(files=files, tiled=tiled, outside=how == HOW_OUTSIDE)
    return item


def _decision(entry: dict[str, Any], title: str) -> dict[str, Any]:
    return _item("decision", entry, title, str(entry.get("reason") or ""))


def _push(entry: dict[str, Any]) -> dict[str, Any]:
    as_ = entry.get("as")
    what = "the whole record" if entry.get("whole") else "its curation alone"
    detail = f"{what}" + (f", as {as_}" if as_ else "")
    return _item("push", entry, "pushed to Tiled", detail)


def _publish(entry: dict[str, Any]) -> dict[str, Any]:
    done = entry.get("complete")
    title = "published to ISAAC" if done is not False else "ISAAC push stopped"
    return _item("publish", entry, title, str(entry.get("portal") or ""))


def _diff(before: str, after: str, name: str, *, tiled: bool) -> list[dict[str, str]]:
    return unified(
        before,
        after,
        f"{name}, yours" if tiled else f"{name}, the version before",
        f"{name}, Tiled's" if tiled else f"{name}, this version",
    )


def unified(
    before: str, after: str, fromfile: str, tofile: str
) -> list[dict[str, str]]:
    """The differences between two texts, each line with its kind: ``add``,
    ``del``, ``hunk``, ``file`` or ``same``."""
    lines = difflib.unified_diff(
        before.splitlines(),
        after.splitlines(),
        fromfile=fromfile,
        tofile=tofile,
        lineterm="",
    )
    return [{"kind": _kind(line), "line": line} for line in lines]


def _kind(line: str) -> str:
    if line.startswith(("+++", "---")):
        return "file"
    if line.startswith("@@"):
        return "hunk"
    if line.startswith("+"):
        return "add"
    if line.startswith("-"):
        return "del"
    return "same"


def _snapshot(root: Path, recorded: Any) -> str | None:
    """A kept version's text, read only from a history folder in the project;
    ``None`` when the path names anything else, or the file is gone."""
    if not isinstance(recorded, str) or not recorded:
        return None
    base = root.resolve()
    path = (base / recorded).resolve()
    if not path.is_relative_to(base) or "history" not in path.relative_to(base).parts:
        return None
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return None
