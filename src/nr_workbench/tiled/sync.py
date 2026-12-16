"""Where each catalog record stands against its copy on Tiled.

Each record -- the experiment's context, a sample, a run -- is seen three
ways: as the catalog holds it here, as Tiled holds it, and as both last
agreed, its *base*: the fields a push wrote or a pull took. Comparing each
side with the base says who changed what since:

- ``same``: here and Tiled say the same.
- ``yours``: changed here, not on Tiled (or only here): a push writes it.
- ``theirs``: changed on Tiled, not here (or only on Tiled): a pull takes it.
- ``both``: changed on both sides, in different fields: the two merge, each
  side's change kept.
- ``conflict``: one field changed on both sides, to different values: a
  person chooses.
- ``deleted``: a record both last held that is gone here, a sample deleted
  on the page, and that Tiled still holds. A push never removes anything on
  Tiled, and a pull does not bring it back.
- ``gone``: a record both last held that Tiled no longer holds: removed there.
  A push does not put it back unasked.

A run's fields its experiment's schema set leaves to another program -- on
a facility's node, its title and start time, which the facility's record of
the measurement's first run holds -- are that program's alone: a difference
in one is always Tiled's, taken here, never pushed.

Without a base -- a checkout that never pushed or pulled since it began to
keep one, or whose base was cleared -- a record held on one side only is that
side's, and one the two hold differently is a conflict: nothing says which
side changed.

A record whose revision here is lower than the one both last agreed went
back, by ``git`` or a restore, not forward by an edit: it is a conflict too,
never pushed unasked.

The base is this checkout's, kept in ``.nrw/cache/tiled-base.json`` for one
experiment's address on one server, with each record's revision here; a base
kept for another is not used.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nr_workbench.experiment.changelog import (
    EXPERIMENT_RECORD,
    run_record,
    sample_record,
)
from nr_workbench.experiment.model import (
    EXPERIMENT_FIELDS,
    RUN_FIELDS,
    RUN_SNAPSHOT_FIELDS,
    SAMPLE_FIELDS,
    STEADY,
    Catalog,
    CatalogValidationError,
    RunKey,
)
from nr_workbench.fsutil import advisory_lock, atomic_write_bytes
from nr_workbench.project.layout import ProjectLayout
from nr_workbench.tiled.context import (
    EXPERIMENT,
    RUN_SPEC,
    RUNS,
    SAMPLES,
    Remote,
    facility_fields,
)
from nr_workbench.tiled.schema import unwritten

SAME = "same"
YOURS = "yours"
THEIRS = "theirs"
BOTH = "both"
CONFLICT = "conflict"
DELETED = "deleted"
GONE = "gone"

#: The base's file, in the project's cache: this checkout's alone.
BASE_FILE = "tiled-base.json"

#: The fields compared, by kind of record: those a pull writes.
RUN_COMPARED = RUN_FIELDS + RUN_SNAPSHOT_FIELDS
SAMPLE_COMPARED = SAMPLE_FIELDS
EXPERIMENT_COMPARED = EXPERIMENT_FIELDS


@dataclass(frozen=True)
class RecordState:
    """One record, here and on Tiled.

    Attributes:
        name: Its name, as the catalog's log names it: ``experiment``,
            ``samples/<id>``, ``runs/<run>-<kind>``.
        state: One of :data:`SAME`, :data:`YOURS`, :data:`THEIRS`,
            :data:`BOTH`, :data:`CONFLICT`, :data:`DELETED`, :data:`GONE`.
        here: Its compared fields here; ``None`` when only Tiled holds it.
        tiled: Its compared fields on Tiled; ``None`` when Tiled holds none.
        base: What both last agreed; ``None`` without a base.
        changed_here: The fields changed here since the base.
        changed_tiled: The fields changed on Tiled since the base.
        conflicts: The fields changed on both sides to different values.
        merged: For ``both``, the record with each side's change.
    """

    name: str
    state: str
    here: Mapping[str, Any] | None
    tiled: Mapping[str, Any] | None
    base: Mapping[str, Any] | None
    changed_here: tuple[str, ...] = ()
    changed_tiled: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    merged: Mapping[str, Any] | None = None


def here_fields(catalog: Catalog) -> dict[str, dict[str, Any]]:
    """Each record the catalog holds, by name, with its compared fields."""
    found: dict[str, dict[str, Any]] = {}
    if catalog.experiment.rev:
        found[EXPERIMENT_RECORD] = {
            name: getattr(catalog.experiment, name) for name in EXPERIMENT_COMPARED
        }
    for sample_id, entry in catalog.samples.items():
        found[sample_record(sample_id)] = {
            name: getattr(entry, name) for name in SAMPLE_COMPARED
        }
    for key, entry in catalog.runs.items():
        found[run_record(key)] = {name: getattr(entry, name) for name in RUN_COMPARED}
    return found


def here_revs(catalog: Catalog) -> dict[str, int]:
    """Each record the catalog holds, by name, with its revision here."""
    found = {sample_record(s): e.rev for s, e in catalog.samples.items()}
    found.update({run_record(k): e.rev for k, e in catalog.runs.items()})
    if catalog.experiment.rev:
        found[EXPERIMENT_RECORD] = catalog.experiment.rev
    return found


def tiled_records(remote: Remote) -> dict[str, Mapping[str, Any]]:
    """Each record ``context/`` holds, by name, with all its metadata; a
    run's with the fields the facility writes (:func:`facility_fields`)."""
    given = facility_fields(remote)
    found: dict[str, Mapping[str, Any]] = {}
    there = remote.metadata.get(EXPERIMENT)
    if isinstance(there, Mapping):
        found[EXPERIMENT_RECORD] = there
    for (container, key), fields in remote.records.items():
        if container == SAMPLES:
            found[sample_record(str(fields.get("sample_id") or key))] = fields
        elif container == RUNS and isinstance(fields.get("run"), int):
            try:
                run = RunKey(fields["run"], fields.get("kind") or STEADY)
            except CatalogValidationError:
                continue  # not a run this nrw can name; a pull refuses it
            found[run_record(run)] = {**fields, **given.get(run.run, {})}
    return found


def tiled_fields(remote: Remote) -> dict[str, dict[str, Any]]:
    """Each record ``context/`` holds, by name, with the compared fields it
    has: a field Tiled's copy lacks is not compared, as a pull leaves it."""
    compared = {
        EXPERIMENT_RECORD: EXPERIMENT_COMPARED,
        "samples": SAMPLE_COMPARED,
        "runs": RUN_COMPARED,
    }
    return {
        name: _held(fields, compared.get(name) or compared[name.partition("/")[0]])
        for name, fields in tiled_records(remote).items()
    }


def states(
    catalog: Catalog,
    remote: Remote,
    base: Mapping[str, Mapping[str, Any]],
    revs: Mapping[str, int] | None = None,
) -> list[RecordState]:
    """Every record held here or on Tiled, and where it stands.

    Args:
        catalog: The catalog here.
        remote: ``context/`` as it was read.
        base: What both last agreed, by record name (:meth:`SyncBase.load`).
        revs: Each record's revision here when both agreed
            (:meth:`SyncBase.revs`): one lower here now went back.

    Returns:
        One state per record: the experiment's context, then samples, then
        runs, each by name.
    """
    here, tiled = here_fields(catalog), tiled_fields(remote)
    there = tiled.get(EXPERIMENT_RECORD)
    # The experiment's context never written here is held empty: alike when
    # Tiled's is empty too, and compared as such once both have agreed. Before
    # that, Tiled's is only Tiled's.
    if (
        there is not None
        and EXPERIMENT_RECORD not in here
        and (EXPERIMENT_RECORD in base or not any(there.values()))
    ):
        here[EXPERIMENT_RECORD] = {
            name: getattr(catalog.experiment, name) for name in EXPERIMENT_COMPARED
        }
    names = sorted(set(here) | set(tiled), key=_order)
    now, then = here_revs(catalog), revs or {}
    elsewhere = unwritten(RUN_SPEC, remote.schema_set)
    return [
        _state(
            name,
            here.get(name),
            tiled.get(name),
            base.get(name),
            back=name in then and name in now and now[name] < then[name],
            elsewhere=elsewhere if name.startswith(f"{RUNS}/") else (),
        )
        for name in names
    ]


def held(catalog: Catalog, remote: Remote) -> set[str]:
    """Every record held here or on Tiled, by name."""
    return set(here_fields(catalog)) | set(tiled_fields(remote))


def changed_on_tiled(found: Iterable[RecordState]) -> list[RecordState]:
    """The records held on both sides whose copy on Tiled changed since both
    last agreed: taken, merged or a conflict. Without a base, each the two
    sides hold differently: nothing says Tiled's did not change."""
    return [
        state
        for state in found
        if state.state in (THEIRS, BOTH, CONFLICT)
        and state.here is not None
        and state.tiled is not None
    ]


def agreed(found: Iterable[RecordState]) -> dict[str, dict[str, Any]]:
    """The records whose two sides say the same, by name, with their fields:
    what to keep as their base."""
    return {
        state.name: dict(state.tiled)
        for state in found
        if state.state == SAME and state.tiled is not None
    }


def state_of(
    name: str,
    here: Mapping[str, Any] | None,
    tiled: Mapping[str, Any] | None,
    base: Mapping[str, Any] | None,
) -> RecordState:
    """One record's state, from its fields here, on Tiled, and as both last
    agreed: the same rules for a catalog record and for a fit's parts."""
    return _state(name, here, tiled, base)


def _state(
    name: str,
    here: Mapping[str, Any] | None,
    tiled: Mapping[str, Any] | None,
    base: Mapping[str, Any] | None,
    *,
    back: bool = False,
    elsewhere: tuple[str, ...] = (),
) -> RecordState:
    """One record's state; a difference in a field of *elsewhere*, which
    another program writes, is always Tiled's."""
    if here is None:
        # A base is kept only for what both held: gone here since.
        state = DELETED if base is not None else THEIRS
        return RecordState(name, state, None, tiled, base)
    if tiled is None:
        # Likewise: removed on Tiled since.
        state = GONE if base is not None else YOURS
        return RecordState(name, state, here, None, base)
    # Only the fields Tiled's copy has are compared, on both sides.
    mine = {field: here.get(field) for field in tiled}
    if mine == dict(tiled):
        return RecordState(name, SAME, mine, tiled, base)
    differ = tuple(sorted(f for f in tiled if mine.get(f) != tiled.get(f)))
    if base is None or back:
        clash = tuple(f for f in differ if f not in elsewhere)
        if not clash:
            return RecordState(name, THEIRS, mine, tiled, base, changed_tiled=differ)
        return RecordState(name, CONFLICT, mine, tiled, base, conflicts=clash)
    # A field another program writes never changed here.
    then = {**base, **{f: mine.get(f) for f in elsewhere if f in tiled}}
    ours = tuple(sorted(f for f in tiled if mine.get(f) != then.get(f)))
    theirs = tuple(sorted(f for f in tiled if tiled.get(f) != then.get(f)))
    if not theirs:
        return RecordState(name, YOURS, mine, tiled, base, changed_here=ours)
    if not ours:
        return RecordState(name, THEIRS, mine, tiled, base, changed_tiled=theirs)
    clash = tuple(f for f in ours if f in theirs and mine.get(f) != tiled.get(f))
    if clash:
        return RecordState(name, CONFLICT, mine, tiled, base, ours, theirs, clash)
    merged = {
        **then,
        **{f: mine.get(f) for f in ours},
        **{f: tiled[f] for f in theirs},
    }
    return RecordState(name, BOTH, mine, tiled, base, ours, theirs, (), merged)


class SyncBase:
    """What this checkout and Tiled last agreed on, record by record.

    Args:
        root: The project.
        where: The address of the tree on its server, ``context/`` or
            ``analysis/``. A base kept for another address is not this one's.
        file: The base's file in the project's cache: one per tree.
    """

    def __init__(self, root: Path, where: str, file: str = BASE_FILE) -> None:
        layout = ProjectLayout(root=Path(root))
        self.path = layout.cache_dir / file
        self.scratch = layout.cache_dir
        self.where = where

    def held(self) -> list[str]:
        """The records kept back until the person shares them: what was
        here alone when this checkout began to keep a base."""
        try:
            kept = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(kept, dict) or kept.get("where") != self.where:
            return []
        held = kept.get("held")
        return [n for n in held if isinstance(n, str)] if isinstance(held, list) else []

    def since(self) -> str | None:
        """When this checkout first kept a base for this address, ISO-8601
        UTC; ``None`` before it has."""
        try:
            kept = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(kept, dict) or kept.get("where") != self.where:
            return None
        since = kept.get("since")
        return since if isinstance(since, str) else None

    def revs(self) -> dict[str, int]:
        """Each kept record's revision here when it was agreed."""
        try:
            kept = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(kept, dict) or kept.get("where") != self.where:
            return {}
        revs = kept.get("revs")
        if not isinstance(revs, dict):
            return {}
        return {
            n: r for n, r in revs.items() if isinstance(n, str) and isinstance(r, int)
        }

    def load(self) -> dict[str, dict[str, Any]]:
        """The base, by record name; empty when none is kept for this address.

        A file that cannot be read is no base: every record then compares as
        it would before any push or pull.
        """
        try:
            kept = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(kept, dict) or kept.get("where") != self.where:
            return {}
        records = kept.get("records")
        if not isinstance(records, dict):
            return {}
        return {
            name: dict(fields)
            for name, fields in records.items()
            if isinstance(name, str) and isinstance(fields, dict)
        }

    def record(
        self,
        agreed: Mapping[str, Mapping[str, Any]],
        held: Iterable[str] | None = None,
        revs: Mapping[str, int] | None = None,
        held_back: Iterable[str] | None = None,
    ) -> None:
        """Keep *agreed* as what both sides now hold, over what was kept for
        those records; the rest stay as they were, but for those neither side
        holds any longer.

        Args:
            agreed: The records both sides now hold alike, by name.
            held: Every record either side holds; a kept record not among
                them is forgotten. ``None`` forgets nothing.
            revs: The revision here of each record in *agreed*
                (:func:`here_revs`).
            held_back: The records kept back until the person shares them
                (:meth:`held`); ``None`` keeps those kept.
        """
        holding = set(held) if held is not None else None
        if not agreed and holding is None and held_back is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with advisory_lock(self.path):
            records = {
                name: fields
                for name, fields in self.load().items()
                if holding is None or name in holding
            }
            records.update({n: dict(f) for n, f in agreed.items()})
            kept_revs = {n: r for n, r in self.revs().items() if n in records}
            kept_revs.update({n: r for n, r in (revs or {}).items() if n in agreed})
            since = self.since() or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            data = json.dumps(
                {
                    "where": self.where,
                    "since": since,
                    "held": self.held() if held_back is None else sorted(held_back),
                    "records": records,
                    "revs": kept_revs,
                },
                indent=1,
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
            atomic_write_bytes(self.path, data, scratch=self.scratch)


def push_catalog(
    root: Path,
    experiment: Any,
    remote: Remote,
    planned: list[Any],
    context_plan: Any,
    catalog: Catalog,
    *,
    ipts: str,
    path: str,
    url: str,
    pushed_as: str | None,
    where: str,
    unless_moved: bool = False,
) -> tuple[list[Any], dict[str, dict[str, Any]], list[Any]]:
    """Write *planned* to ``context/``, and the experiment's context when
    *context_plan* writes it, each signed with who pushed it and when, and
    log each record written in the catalog's log; and on the facility's node,
    each measurement's segment count into the facility's records of its runs
    (:func:`~nr_workbench.tiled.context.plan_segments`).

    Args:
        root: The project.
        experiment: The experiment's own node.
        remote: ``context/`` as it was read for *planned*.
        planned: From :func:`~nr_workbench.tiled.context.plan_push`.
        context_plan: From :func:`~nr_workbench.tiled.context.plan_experiment`,
            or ``None`` to leave the experiment's context.
        catalog: The catalog *planned* was made from.
        ipts: The experiment's IPTS.
        path: Its own node's path.
        url: The server.
        pushed_as: The identity the push authenticated as.
        where: ``context/``'s address, for the log.
        unless_moved: Leave each record, and the experiment's context, whose
            copy on Tiled changed since *remote* was read: the next look sees
            the change.

    Returns:
        What was written; by name, each planned record's fields, which Tiled
        now holds as they are here: what to keep as their base; and each
        segment count written into a facility record.

    Raises:
        TiledSyncError: A write failed (:func:`~nr_workbench.tiled.context.push`).
    """
    from datetime import UTC, datetime

    from nr_workbench.experiment.changelog import pushed_lines
    from nr_workbench.experiment.store import ParquetCatalogStore
    from nr_workbench.provenance import curation
    from nr_workbench.tiled.context import CONTEXT, plan_segments, push, write_segments

    if unless_moved and context_plan is not None and remote.node is not None:
        now = dict(experiment[CONTEXT].metadata).get(EXPERIMENT)
        if now != remote.metadata.get(EXPERIMENT):
            context_plan = None
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    who = curation.current_user()
    written = push(
        experiment,
        remote,
        planned,
        ipts=ipts,
        path=path,
        url=url,
        context_plan=context_plan,
        signed={"pushed_by": who, "pushed_at": at, "pushed_as": pushed_as},
        unless_moved=unless_moved,
    )
    records = [(item.record.path, int(item.record.fields["rev"])) for item in written]
    with_context = context_plan is not None and context_plan.writes
    if with_context:
        records.append((EXPERIMENT_RECORD, catalog.experiment.rev))
    ParquetCatalogStore.for_project(root).note(
        pushed_lines(records, at=at, who=who, pushed_as=pushed_as, where=where)
    )
    here = here_fields(catalog)
    wrote = {item.record.path for item in written}
    alike = {
        item.record.path: here[item.record.path]
        for item in planned
        if item.record.path in here
        and (item.action == "same" or item.record.path in wrote)
    }
    if context_plan is not None and context_plan.action != "none":
        alike[EXPERIMENT_RECORD] = here.get(
            EXPERIMENT_RECORD,
            {name: getattr(catalog.experiment, name) for name in EXPERIMENT_COMPARED},
        )
    segments = write_segments(
        remote, plan_segments(catalog, remote), unless_moved=unless_moved
    )
    return written, alike, segments


def _held(fields: Mapping[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    return {name: fields[name] for name in names if name in fields}


def _order(name: str) -> tuple[int, str]:
    if name == EXPERIMENT_RECORD:
        return (0, "")
    return (1 if name.startswith("samples/") else 2, name)
