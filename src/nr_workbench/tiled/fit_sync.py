"""Starred and final fits kept in step with Tiled, as the catalog is.

After a fit has run, only some of it can change: what a person says of it,
and what is written about it. Those are its *parts*, compared here, on
Tiled, and as both last agreed (:mod:`nr_workbench.tiled.sync`):

- ``starred``, ``labels`` with each one's reason, ``discarded`` and
  ``deleted``: its curation;
- ``NOTES.md`` and ``model.md``: its notes and its model's description;
- ``assessment``: what ``nrw assess`` wrote of it.

Its model, its results and its data are what it ran with, and never change.

A fit here is compared when it is starred or final, or already on Tiled
under its own sample. One starred or final is compared whole; one that is
not -- unstarred, set aside, its files deleted -- by its curation alone, as a
push writes only that of it. One changed here only is pushed. One starred
before this checkout began to sync, and not on Tiled, is held back until the
person shares it (:func:`held_back`): those here alone, starred or final,
when the fits' base was first kept. One changed on Tiled is offered, and
taken part by part: notes and the assessment written over this project's
(each version they replace kept in the sample's ``history/``, and logged), a
star given, a fit set aside, a label taken as it was given there. Nothing is
taken away here: not a file Tiled's copy lacks, not a label Tiled no longer
gives, not the files of a fit deleted there. A fit only on Tiled is listed,
and rebuilt here only when asked (:func:`rebuild`).

The base is kept beside the catalog's, for ``analysis/``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nr_workbench.tiled.sync import SyncBase, state_of

_LOG = logging.getLogger(__name__)

#: A fit's name among the records synced.
PREFIX = "fits/"

#: The parts of a fit's curation, which a push writes for any fit on Tiled.
CURATION_PARTS = ("starred", "labels", "discarded", "deleted")

#: The parts a push writes of a fit starred or final, beside its curation.
FILE_PARTS = ("NOTES.md", "model.md", "assessment")

#: The fits' base, apart from the catalog's.
BASE_FILE = "tiled-base-fits.json"


def fit_name(fit_id: str) -> str:
    """A fit's name among the records synced: ``fits/<fit_id>``."""
    return f"{PREFIX}{fit_id}"


def base_of(root: Path, address: str) -> SyncBase:
    """The fits' base, for the experiment at *address*."""
    from nr_workbench.tiled.context import ANALYSIS

    return SyncBase(root, f"{address}/{ANALYSIS}", BASE_FILE)


@dataclass(frozen=True)
class Here:
    """The fits compared here.

    Attributes:
        parts: By name, each fit's parts: all of them for a fit starred or
            final, its curation alone otherwise.
        samples: By name, each fit's sample.
        unreadable: The fits whose notes are not text: left out, and said.
    """

    parts: dict[str, dict[str, Any]]
    samples: dict[str, str]
    unreadable: list[str]


def here_fits(root: Path, tiled: Collection[str]) -> Here:
    """Each fit compared here: starred or final and not set aside, or one
    whose name is in *tiled*."""
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.provenance.curation import FINAL, replay
    from nr_workbench.provenance.index import FitIndex
    from nr_workbench.provenance.lookup import fit_dir

    layout = ProjectLayout(root=Path(root))
    index = FitIndex(layout.index_file)
    state = replay(index.entries())
    found = Here({}, {}, [])
    for entry in index.fits():
        fit_id = str(entry.get("fit_id") or "")
        name = fit_name(fit_id)
        curation = state.of(fit_id)
        wanted = (curation.starred or FINAL in curation.labels) and not (
            curation.discarded or curation.deleted
        )
        if not (wanted or name in tiled) or not entry.get("sample"):
            continue
        directory = fit_dir(layout, entry)
        if directory is None and not curation.deleted:
            continue
        parts: dict[str, Any] = {
            "starred": bool(curation.starred),
            "labels": {
                label: str(promotion.get("reason") or "")
                for label, promotion in curation.promotions.items()
            },
            "discarded": bool(curation.discarded),
            "deleted": bool(curation.deleted),
        }
        if wanted and directory is not None:
            try:
                parts.update(
                    {
                        "NOTES.md": _text(directory / "NOTES.md"),
                        "model.md": _text(directory / "model.md"),
                        "assessment": _json(directory / "assessment.json"),
                    }
                )
            except ValueError as exc:
                _LOG.warning("Leaving %s out of the sync: %s", fit_id, exc)
                found.unreadable.append(name)
                continue
        found.parts[name] = parts
        found.samples[name] = str(entry.get("sample"))
    return found


@dataclass(frozen=True)
class OnTiled:
    """The fits ``analysis/`` holds.

    Attributes:
        parts: By name, each fit's parts.
        samples: By name, the sample it is under.
        promotions: By name, each label's promotion as Tiled records it:
            its reason, who made it, when, and whether it was forced.
        records: By name, its record, and the key it is under.
    """

    parts: dict[str, dict[str, Any]]
    samples: dict[str, str]
    promotions: dict[str, dict[str, Any]]
    records: dict[str, tuple[str, str, Mapping[str, Any]]]


def tiled_fits(remote: Any) -> OnTiled:
    """Each fit ``analysis/`` holds, by name, with its parts."""
    found = OnTiled({}, {}, {}, {})
    for (sample, fit_id), record in sorted(remote.records.items()):
        curation = record.get("curation")
        curation = curation if isinstance(curation, Mapping) else {}
        promotions = curation.get("promotions")
        promotions = promotions if isinstance(promotions, Mapping) else {}
        files = record.get("files")
        files = files if isinstance(files, Mapping) else {}
        name = fit_name(str(fit_id))
        found.parts[name] = {
            "starred": bool(curation.get("starred")),
            "labels": {
                str(label): str(p.get("reason") or "") if isinstance(p, Mapping) else ""
                for label, p in promotions.items()
            },
            "discarded": bool(curation.get("discarded")),
            "deleted": bool(curation.get("deleted")),
            "NOTES.md": _carried(files.get("NOTES.md")),
            "model.md": _carried(files.get("model.md")),
            "assessment": record.get("assessment"),
        }
        found.samples[name] = str(sample)
        found.promotions[name] = {
            str(label): dict(p)
            for label, p in promotions.items()
            if isinstance(p, Mapping)
        }
        found.records[name] = (str(sample), str(fit_id), record)
    return found


def fit_states(
    root: Path, remote: Any, base: Mapping[str, Mapping[str, Any]]
) -> list[Any]:
    """Each fit compared, here or on Tiled, and where it stands.

    A fit here is compared with its record under its own sample; one Tiled
    holds under another is not this fit's. Of a fit compared by its curation
    alone, only Tiled's curation is compared.
    """
    tiled = tiled_fits(remote)
    here = here_fits(root, tiled.parts)
    found = []
    for name in sorted(set(here.parts) | set(tiled.parts)):
        if name in here.unreadable:
            continue
        mine = here.parts.get(name)
        theirs = tiled.parts.get(name)
        if mine is not None and theirs is not None:
            if tiled.samples[name] != here.samples[name]:
                theirs = None
            else:
                theirs = {part: theirs.get(part) for part in mine}
        found.append(state_of(name, mine, theirs, base.get(name)))
    return found


def held_back(found: list[Any], base: SyncBase) -> list[str]:
    """The fits only here that were starred or final when this checkout
    began to sync: shared when the person asks, not on their own. Before it
    has begun, every fit only here is."""
    from nr_workbench.tiled.sync import YOURS

    alone = [s.name for s in found if s.state == YOURS and s.tiled is None]
    if base.since() is None:
        return alone
    kept = set(base.held())
    return [name for name in alone if name in kept]


def push_fits(
    root: Path,
    experiment: Any,
    remote: Any,
    names: Collection[str],
    *,
    ipts: str,
    path: str,
    url: str,
    pushed_as: str | None,
    where: str,
) -> dict[str, dict[str, Any]]:
    """Push the fits *names* names -- whole when starred or final, their
    curation alone otherwise -- each left that changed on Tiled since
    *remote* was read; log each one written. Returns the parts Tiled now
    holds as here, by name: what to keep as their base."""
    from nr_workbench.commands.provenance_cmd import notice_changes
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.provenance.changes import log_pushed
    from nr_workbench.provenance.index import FitIndex
    from nr_workbench.tiled.analysis import ANALYSIS_TREE, fit_records
    from nr_workbench.tiled.context import plan_push, push
    from nr_workbench.tiled.data import reduced_by_run

    layout = ProjectLayout(root=Path(root))
    index = FitIndex(layout.index_file)
    # What changed since the log last said, logged first, so each record
    # carries a complete history.
    notice_changes(layout, index)
    reduced = reduced_by_run(experiment)
    wanted = {name.removeprefix(PREFIX) for name in names}
    records, _ = fit_records(
        root, remote, ipts=ipts, node=path, reduced=reduced, pushed_as=pushed_as
    )
    planned = plan_push(
        [record for record in records if record.key in wanted], remote, ANALYSIS_TREE
    )
    written = push(
        experiment,
        remote,
        planned,
        ipts=ipts,
        path=path,
        url=url,
        tree=ANALYSIS_TREE,
        unless_moved=True,
    )
    log_pushed(index, written, where)
    wrote = {item.record.key for item in written}
    here = here_fits(root, set(names)).parts
    return {
        fit_name(item.record.key): here[fit_name(item.record.key)]
        for item in planned
        if fit_name(item.record.key) in here
        and (item.action == "same" or item.record.key in wrote)
    }


def keep_agreed(root: Path, address: str, remote: Any) -> list[Any]:
    """Keep as the base each fit the two sides hold alike, forget those
    neither holds, and say where each fit stands.

    Args:
        root: The project.
        address: The experiment's address.
        remote: ``analysis/`` as it was just read.
    """
    from nr_workbench.tiled.sync import agreed

    base = base_of(root, address)
    found = fit_states(root, remote, base.load())
    # Kept for the first time: what is here alone now waits to be shared.
    first = held_back(found, base) if base.since() is None else None
    base.record(agreed(found), {s.name for s in found}, held_back=first)
    return fit_states(root, remote, base.load())


def take(
    root: Path,
    name: str,
    parts: Mapping[str, Any],
    promotions: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    """Make the fit *name* here hold *parts*, as Tiled gives them.

    Notes and the assessment are written as one change, logged as a pull
    with each version they replace kept. A star is given or taken back; a
    fit is set aside or restored; a label is taken as Tiled records its
    promotion -- its reason, who made it and when -- over the fit of the
    same sample that held it. Nothing is taken away here: a file Tiled's
    copy lacks stays, a label Tiled no longer gives stays, and a fit deleted
    there keeps its files.

    Args:
        root: The project.
        name: The fit's name.
        parts: Its parts as they are to be.
        promotions: Tiled's promotions of it, by label.

    Returns:
        The parts not taken: a label to take away, a deletion, or a label
        whose fit's inputs changed here since it ran.
    """
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.provenance import curation
    from nr_workbench.provenance.changes import HOW_PULL, changing
    from nr_workbench.provenance.index import FitIndex
    from nr_workbench.provenance.lookup import fit_dir

    layout = ProjectLayout(root=Path(root))
    fit_id = name.removeprefix(PREFIX)
    entry = FitIndex(layout.index_file).find(fit_id)
    directory = fit_dir(layout, entry) if entry else None
    if entry is None or directory is None:
        return list(parts)
    here = here_fits(root, {name}).parts.get(name, {})
    written = {
        part: value
        for part, value in parts.items()
        if part in FILE_PARTS and value is not None and here.get(part) != value
    }
    if written:
        with changing(layout, entry, directory, HOW_PULL):
            for part, value in written.items():
                if part == "assessment":
                    (directory / "assessment.json").write_text(
                        json.dumps(value, indent=2) + "\n", encoding="utf-8"
                    )
                else:
                    (directory / part).write_bytes(str(value).encode("utf-8"))
    left: list[str] = []
    if "deleted" in parts and parts["deleted"] and not here.get("deleted"):
        left.append("deleted")
    if "discarded" in parts and bool(parts["discarded"]) != here.get("discarded"):
        if parts["discarded"]:
            curation.discard(layout, fit_id, reason="set aside on Tiled")
        else:
            curation.restore(layout, fit_id)
    if "starred" in parts and bool(parts["starred"]) != here.get("starred"):
        curation.star(layout, fit_id, starred=bool(parts["starred"]))
    if "labels" in parts:
        wanted = dict(parts["labels"] or {})
        held = dict(here.get("labels") or {})
        for label, reason in wanted.items():
            if held.get(label) == reason:
                continue
            said = {"reason": reason, **(promotions.get(label) or {})}
            try:
                curation.take_promotion(layout, fit_id, label=label, said=said)
            except curation.InputsChanged:
                left.append("labels")
        if set(held) - set(wanted):
            left.append("labels")
    return left


def rebuild(root: Path, remote: Any, fit_id: str) -> list[Any]:
    """Rebuild one fit only Tiled holds, as ``nrw tiled pull --fits`` does.

    Raises:
        LookupError: No such fit on Tiled.
    """
    from nr_workbench.tiled.pull import fits_of, pull_fits

    found = [fit for fit in fits_of(remote) if fit[1] == fit_id]
    if not found:
        raise LookupError(f"No fit {fit_id} on Tiled.")
    return pull_fits(Path(root), found)


def _text(path: Path) -> str | None:
    """A file's text, as a push reads it: its bytes, decoded.

    Raises:
        ValueError: It is not UTF-8.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return data.decode("utf-8")


def _json(path: Path) -> Any:
    """A JSON file as a push carries it."""
    from nr_workbench.tiled.analysis import jsonable

    try:
        return jsonable(json.loads(path.read_bytes().decode("utf-8")))
    except OSError:
        return None
    except ValueError:
        return None


def _carried(item: Any) -> str | None:
    """A carried file's text: a record holds ``{text, sha256, bytes}``."""
    if isinstance(item, Mapping):
        text = item.get("text")
        return None if text is None else str(text)
    return None
