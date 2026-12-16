"""The trees nrw writes in the experiment's node on Tiled, and the push.

``context/`` holds the catalog: ``runs/`` and ``samples/``, with one container
per record, whose metadata is nrw's fields and whose one spec names what it
is; on the facility's node, nrw's records of measurements are in
``measurements/``, and ``runs/`` holds the facility's own record of each run,
which nrw reads and never writes. Its own metadata is a small header, and the
experiment's own context under ``experiment``. ``analysis/`` holds the fits,
one container per sample with a container per fit in it
(:mod:`nr_workbench.tiled.analysis`).

A push writes the records it is given: a record whose fields differ is
replaced, one that matches is left alone, and fields another program keeps on
a record stay. ``nrw tiled push`` gives it none whose copy on Tiled changed
since the two sides last agreed. Nothing else is touched: a record only Tiled
holds, another program's node, anything outside the tree. Whatever is made takes its
parent's access tags, because a node made without them is its maker's alone,
unseen by everyone else on the experiment; a parent with none is refused.

Each record names what it is joined to, so a reader without nrw follows paths
rather than guessing the join: a run its sample and its reduced files, a
sample its fits, a fit its sample, its runs and each file it read. Every link
is a path on the server, under the tree's ``server``; the tree's ``guide``
says what each field is and which query answers which question.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from nr_workbench.experiment.model import Catalog, RunKey
from nr_workbench.tiled import server as server_module
from nr_workbench.tiled.schema import ISAAC, NEUTRONS
from nr_workbench.tiled.server import TiledSyncError, tags_of

#: The containers a push writes, in the experiment's own node.
CONTEXT = "context"
RUNS = "runs"
SAMPLES = "samples"
ANALYSIS = "analysis"

#: Where a facility's experiment keeps nrw's records of measurements, which
#: nrw calls :data:`RUNS`: ``runs/`` there holds the facility's own record of
#: each run.
MEASUREMENTS = "measurements"

#: Where in ``context/``'s own metadata the experiment's context is kept:
#: one key, so nrw's three fields sit apart from what other programs write
#: there.
EXPERIMENT = "experiment"

#: The fields that say who wrote a version of a record, and when: their
#: login, the time, and the identity they authenticated to Tiled as. A push
#: writes them on each catalog record it writes, and on the experiment's
#: context; a fit's record carries its own.
SIGNED = ("pushed_by", "pushed_at", "pushed_as")

#: What each node says it is: a spec's name, and its fields' version.
CONTEXT_SPEC = ("context-experiment", "1")
RUN_SPEC = ("context-run", "2")
SAMPLE_SPEC = ("context-sample", "2")

#: What the facility's own record of a run says it is, in ``context/runs/``
#: of a facility's experiment: written by the facility's programs, read by
#: nrw.
FACILITY_RUN_SPEC = ("context-run", "4")

#: What a reader finds in a tree's header, beside ``server`` and
#: ``experiment``: each tree, its spec, its fields and its links, and the
#: query that answers each usual question, in the Tiled client's own terms.
GUIDE: dict[str, Any] = {
    "about": (
        "Written by nr-workbench. Every link is a path on `server`, under "
        "`node`, the experiment's own node. Search keys are top-level fields. "
        "Each record, and context's `experiment`, says who wrote it: "
        "pushed_by (their login), pushed_at, and pushed_as (the identity they "
        "authenticated to this server as). `schemas` holds the JSON Schema of "
        "each spec in the tree, by name and version: what each field means, "
        "and how to write it."
    ),
    "trees": {
        "context/runs/<run>-<kind>": (
            "one measurement (spec context-run 2): run, kind, sample_id, "
            "measurement, condition, include, note, title, start_time, ipts; "
            "links.sample, links.data (its reduced files)"
        ),
        "context/samples/<sample_id>": (
            "one sample (spec context-sample 2): title, description, mounting, "
            "measurement_conditions, fits_to_perform, ipts; links.fits"
        ),
        "analysis/<sample_id>/<fit_id>": (
            "one fit as analysed data (spec analysis-fit 3): sample_id, runs, "
            "labels, starred, chisq, parameters, problem (bumps' file of the "
            "fitted problem), data (each reduced file as the fit read it, with "
            "its sha256 and its `tiled` node); links.sample, links.runs"
        ),
        "autoreduction/<file>": (
            "one reduced file, as the facility's reduction wrote it; not "
            "written by nr-workbench"
        ),
    },
    "queries": {
        "the runs of a sample": "context/runs: Key('sample_id') == <sample_id>",
        "a run": "context/runs/<run>-steady, or context/runs: Key('run') == <run>",
        "the reduced files of a run": "the run's links.data",
        "the fits of a sample": "the children of analysis/<sample_id>",
        "the fits that used a run": (
            "analysis/<sample_id>: Contains('runs', <run>); the sample is the "
            "run's sample_id"
        ),
        "a sample's final fit": "analysis/<sample_id>: Contains('labels', 'final')",
        "the starred fits of a sample": "analysis/<sample_id>: Key('starred') == True",
    },
}


#: :data:`GUIDE` in a facility's experiment, whose nodes the ``neutrons``
#: schema set names.
NEUTRONS_GUIDE: dict[str, Any] = {
    "about": (
        f"{GUIDE['about']} What only nr-workbench keeps on a record is under "
        "`nr_workbench`."
    ),
    "trees": {
        "context/measurements/<run>-<kind>": (
            "one measurement, named for its first run (spec context-measurement "
            "1): run, kind, sample_id, measurement_type, condition, include, "
            "note, name (empty: its first run's title), ipts, written_by; "
            "links.sample, links.data (its reduced files), links.runs (the "
            "facility's record of each of its runs, which holds its title and "
            "start time)"
        ),
        "context/runs/<run>": (
            "the facility's own record of one run (spec context-run 4): run, "
            "title, start_time, measurement (first_run, segment, segments); "
            "written by the facility's programs, not by nr-workbench; any "
            "program may correct measurement.segment and measurement.segments"
        ),
        "context/samples/<sample_id>": (
            "one sample (spec context-sample 3): title, description, mounting, "
            "measurement_conditions, analysis_plan, ipts, written_by; links.fits"
        ),
        "analysis/<sample_id>/<fit_id>": (
            "one fit as analysed data (spec analysis-fit 4): sample_id, runs, "
            "labels, starred, chisq, parameters, problem (bumps' file of the "
            "fitted problem), data (each reduced file as the fit read it, with "
            "its sha256 and its `tiled` node); links.sample, links.runs"
        ),
        "reduced/<run>/<version>/<file>": (
            "one reduced file, of one reduction of a run (`latest` is the "
            "newest), as the facility's reduction wrote it; not written by "
            "nr-workbench"
        ),
    },
    "queries": {
        "the measurements of a sample": (
            "context/measurements: Key('sample_id') == <sample_id>"
        ),
        "a measurement": (
            "context/measurements/<run>-steady, or context/measurements: "
            "Key('run') == <run>"
        ),
        "the reduced files of a measurement": "the measurement's links.data",
        "the title of a measurement": "context/runs/<run>, its first run's",
        "the fits of a sample": "the children of analysis/<sample_id>",
        "the fits that used a run": (
            "analysis/<sample_id>: Contains('runs', <run>); the sample is the "
            "measurement's sample_id"
        ),
        "a sample's final fit": "analysis/<sample_id>: Contains('labels', 'final')",
        "the starred fits of a sample": "analysis/<sample_id>: Key('starred') == True",
    },
}


@dataclass(frozen=True)
class Tree:
    """One tree a push writes in the experiment's node.

    Attributes:
        name: Its container there.
        spec: What its container says it is.
        fixed: The containers made in it by any push that finds them missing.
            Any other a record is in is made with that record, and takes the
            spec ``part_spec`` and the metadata ``{part_key: its name}``.
        part_spec: What such a container says it is. A container in the tree
            that says otherwise is another program's, and is left alone.
        part_key: The metadata field that names such a container.
        ignore: The fields left out when a record is compared with Tiled's
            copy: who wrote it, and when, rather than what it says.
        holds: The specs of its records.
        named: Each of its containers a schema set names otherwise on Tiled:
            by set, nrw's name and the set's. nrw's own name stays its name
            everywhere but on Tiled.
        theirs: The containers other programs write records in, by schema
            set, each with its records' spec: nrw reads them and never writes
            them.
    """

    name: str
    spec: tuple[str, str]
    fixed: tuple[str, ...] = ()
    part_spec: tuple[str, str] | None = None
    part_key: str | None = None
    ignore: tuple[str, ...] = ()
    holds: tuple[tuple[str, str], ...] = ()
    named: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    theirs: Mapping[str, Mapping[str, tuple[str, str]]] = field(default_factory=dict)

    @property
    def specs(self) -> list[tuple[str, str]]:
        """Every spec of a node in it, its own first."""
        part = [self.part_spec] if self.part_spec is not None else []
        return [self.spec, *part, *self.holds]

    def on_tiled(self, name: str, schema_set: str) -> str:
        """The container nrw calls *name*, as *schema_set* names it on Tiled."""
        return self.named.get(schema_set, {}).get(name, name)

    def kept(self, name: str, schema_set: str) -> str | None:
        """The container *name* on Tiled, in *schema_set*, as nrw calls it;
        ``None`` when the set names another program's container so."""
        named = self.named.get(schema_set, {})
        for ours, theirs in named.items():
            if name == theirs:
                return ours
        return None if name in named else name

    def shown(self, path: str, schema_set: str) -> str:
        """A record's path, such as ``runs/234277-steady``, as *schema_set*
        names it on Tiled."""
        container, slash, key = path.partition("/")
        return self.on_tiled(container, schema_set) + slash + key


#: ``context/``: the catalog's runs and samples. A record's revision is this
#: project's own count of its edits, so a record pulled from Tiled matches it
#: when what it says does.
CONTEXT_TREE = Tree(
    CONTEXT,
    CONTEXT_SPEC,
    fixed=(RUNS, SAMPLES),
    ignore=("rev", "updated_at"),
    holds=(RUN_SPEC, SAMPLE_SPEC),
    named={NEUTRONS: {RUNS: MEASUREMENTS}},
    theirs={NEUTRONS: {RUNS: FACILITY_RUN_SPEC}},
)


@dataclass(frozen=True)
class Record:
    """One record, as a push writes it.

    Attributes:
        container: The container it is in: ``runs``, ``samples``, or a
            sample's in ``analysis/``.
        key: Its name there: ``234277-steady``, a sample's id, a fit's id.
        fields: nrw's fields of it, which are its metadata.
        spec: What it says it is.
    """

    container: str
    key: str
    fields: Mapping[str, Any]
    spec: tuple[str, str]

    @property
    def path(self) -> str:
        """``samples/S1``, as a person reads it."""
        return f"{self.container}/{self.key}"


@dataclass(frozen=True)
class Planned:
    """What a push does with one record: ``create``, ``replace`` or ``same``.

    Attributes:
        action: What it does.
        record: The record.
        changed: For ``replace``, the fields that differ from Tiled's copy.
    """

    action: str
    record: Record
    changed: tuple[str, ...] = ()


@dataclass
class Remote:
    """A tree as one read found it.

    Attributes:
        node: Its container; ``None`` when it is not made yet.
        metadata: Its container's own metadata, as read.
        containers: The containers in it, by name.
        records: Each record there, as nrw keeps it
            (:func:`~nr_workbench.tiled.schema.as_kept`), by container and key.
        others: What else the tree holds, which nrw does not write, as named
            on Tiled.
        raw: Each record's metadata as it is there, by container and key.
        schema_set: The schema set of the experiment it is in.
        theirs: Each record of another program's that nrw reads
            (:attr:`Tree.theirs`), by its container and key on Tiled.
    """

    node: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)
    containers: dict[str, Any] = field(default_factory=dict)
    records: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    others: list[str] = field(default_factory=list)
    raw: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    schema_set: str = ISAAC
    theirs: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)


def facility_runs(remote: Remote) -> dict[int, dict[str, Any]]:
    """The facility's record of each run, by run, in a facility's
    ``context/runs/``; none in a project's experiment."""
    found: dict[int, dict[str, Any]] = {}
    for (container, _), record in remote.theirs.items():
        run = record.get("run")
        if container == RUNS and isinstance(run, int) and not isinstance(run, bool):
            found[run] = record
    return found


def facility_fields(remote: Remote) -> dict[int, dict[str, Any]]:
    """A measurement's fields its experiment's schema set leaves to the
    facility (:func:`~nr_workbench.tiled.schema.unwritten`), as the
    facility's record of each run holds them, by run: a measurement's are
    those of its first run. Each is trimmed, as the catalog keeps it."""
    from nr_workbench.experiment.model import clean_title_snapshot
    from nr_workbench.tiled.schema import unwritten

    left = unwritten(RUN_SPEC, remote.schema_set)
    return {
        run: {
            name: clean_title_snapshot(record[name]) for name in left if name in record
        }
        for run, record in facility_runs(remote).items()
    }


@dataclass(frozen=True)
class SegmentsWrite:
    """A measurement's segment count, to write into the facility's record of
    one of its runs.

    Attributes:
        key: The record's key in the facility's ``context/runs/``.
        run: The run.
        first_run: The measurement's first run.
        was: What the record says now; ``None`` when it says nothing.
        segments: The catalog's count.
    """

    key: str
    run: int
    first_run: int
    was: Any
    segments: int


def plan_segments(catalog: Catalog, remote: Remote) -> list[SegmentsWrite]:
    """Each facility record of a run whose ``measurement.segments`` is not
    the count the catalog gives its measurement. Only a record that says
    which measurement its run is of: one that says none is the facility's to
    make, as nrw may not write its ``first_run``."""
    from nr_workbench.experiment.model import SERIES

    keyed = {
        record["run"]: (key, record)
        for (container, key), record in remote.theirs.items()
        if container == RUNS
        and isinstance(record.get("run"), int)
        and not isinstance(record.get("run"), bool)
    }
    there = {run: record for run, (_, record) in keyed.items()}
    planned = []
    for key, entry in sorted(catalog.runs.items()):
        if key.kind == SERIES or not entry.segments:
            continue
        for run in _runs_of(key.run, there):
            tiled_key, record = keyed[run]
            measurement = record.get("measurement")
            if isinstance(measurement, Mapping) and (
                measurement.get("segments") != entry.segments
            ):
                planned.append(
                    SegmentsWrite(
                        tiled_key,
                        run,
                        key.run,
                        measurement.get("segments"),
                        entry.segments,
                    )
                )
    return planned


def write_segments(
    remote: Remote, planned: list[SegmentsWrite], *, unless_moved: bool = False
) -> list[SegmentsWrite]:
    """Write each of *planned* into the facility's record of its run: its
    ``measurement.segments``, and ``written_by``, which any program may
    write; every other field stays as the facility wrote it.

    Args:
        remote: ``context/`` as it was read for *planned*.
        planned: From :func:`plan_segments`.
        unless_moved: Leave a record whose copy on Tiled is no longer as
            *remote* read it.

    Returns:
        What was written.

    Raises:
        TiledSyncError: A write failed, or a record would break its schema or
            who may write it; the message names what was written before it.
    """
    from nr_workbench.tiled.schema import PROGRAM, not_nrws, problems

    written: list[SegmentsWrite] = []
    if not planned or remote.node is None:
        return written
    where = f"{CONTEXT}/{RUNS}/"
    try:
        container = remote.node[RUNS]
        for item in planned:
            where = f"{CONTEXT}/{RUNS}/{item.key}"
            there = container[item.key]
            held = dict(there.metadata)
            if unless_moved and held != remote.theirs.get((RUNS, item.key)):
                continue
            measurement = held.get("measurement")
            if not isinstance(measurement, Mapping):
                continue
            change = {"measurement": {"segments": item.segments}, "written_by": PROGRAM}
            wanted = {
                **held,
                **change,
                "measurement": {**measurement, "segments": item.segments},
            }
            broken = problems(FACILITY_RUN_SPEC, wanted, NEUTRONS) + not_nrws(
                FACILITY_RUN_SPEC, change, held, NEUTRONS
            )
            if broken:
                raise TiledSyncError(
                    f"{where} would break its schema: {'; '.join(broken)}. "
                    f"{len(written)} facility record(s) were written before it."
                )
            there.replace_metadata(metadata=wanted)
            written.append(item)
    except (KeyError, *server_module.http_errors()) as exc:
        raise TiledSyncError(
            f"{where} could not be written: {exc}. {len(written)} facility "
            "record(s) were written before it; push again to write the rest."
        ) from None
    return written


def run_key(key: RunKey) -> str:
    """A run's name on Tiled: ``234277-steady``. A key there holds no ``:``."""
    return f"{key.run}-{key.kind}"


def path_in(node: str, *parts: str) -> str:
    """A path in the experiment's node, *node*, as a link names it."""
    return "/".join((node, *parts))


def header(
    ipts: str, node: str, url: str = "", tree: Tree = CONTEXT_TREE
) -> dict[str, Any]:
    """*tree*'s own metadata: whose it is, who writes it, where its links
    lead, the guide to reading it, and the schema of each spec in it, nrw's
    and other programs', by name and version, from the experiment's schema
    set. ``node`` is the
    experiment's path: not ``experiment``, which is where ``context/`` keeps
    the experiment's own context."""
    from nr_workbench.tiled.schema import schema_of, schema_set_for, spec_in

    schema_set = schema_set_for(node)
    schemas: dict[str, dict[str, Any]] = {}
    held = [spec_in(kept, schema_set) for kept in tree.specs]
    for name, version in [*held, *tree.theirs.get(schema_set, {}).values()]:
        schemas.setdefault(name, {})[version] = schema_of((name, version), schema_set)
    return {
        "ipts": ipts,
        "written_by": "nr-workbench",
        "server": url,
        "node": node,
        "guide": guide_for(schema_set),
        "schemas": schemas,
    }


def guide_for(schema_set: str) -> dict[str, Any]:
    """The guide a tree's header carries in *schema_set*."""
    return NEUTRONS_GUIDE if schema_set == NEUTRONS else GUIDE


@dataclass(frozen=True)
class ExperimentPlan:
    """What a push does with the experiment's own context.

    Attributes:
        action: ``create`` when Tiled has no copy of it, ``replace``,
            ``same``, or ``none`` when there is nothing of it to write.
        fields: The fields a push writes.
        changed: Those that differ from Tiled's copy.
    """

    action: str
    fields: Mapping[str, str] = field(default_factory=dict)
    changed: tuple[str, ...] = ()

    @property
    def writes(self) -> bool:
        """Whether a push writes anything for it."""
        return self.action in ("create", "replace")


def plan_experiment(catalog: Catalog, remote: Remote) -> ExperimentPlan:
    """What a push of *catalog*'s experiment context over *remote* would do."""
    from nr_workbench.experiment.model import EXPERIMENT_FIELDS

    if not catalog.experiment.rev:
        return ExperimentPlan("none")
    # A field cleared on the page is written as cleared.
    fields = {name: getattr(catalog.experiment, name) for name in EXPERIMENT_FIELDS}
    there = (
        dict(remote.node.metadata).get(EXPERIMENT) if remote.node is not None else None
    )
    if not isinstance(there, Mapping):
        return ExperimentPlan("create", fields, tuple(fields))
    changed = tuple(name for name, value in fields.items() if there.get(name) != value)
    return ExperimentPlan("replace" if changed else "same", fields, changed)


def records_of(
    catalog: Catalog,
    *,
    ipts: str,
    node: str,
    reduced: Mapping[int, Mapping[str, str]],
    runs_there: Mapping[int, Mapping[str, Any]] | None = None,
) -> list[Record]:
    """The catalog's records as a push writes them: samples, then runs, so a
    reader never meets a run whose sample is not there yet. A run's fields
    nrw never writes in the experiment's schema set are left out
    (:func:`~nr_workbench.tiled.schema.never_written`).

    Args:
        catalog: The project's catalog.
        ipts: The experiment.
        node: Its own node's path, which every link is under.
        reduced: The reduced files in the experiment's node, by run, each
            one's path there by name
            (:func:`~nr_workbench.tiled.data.reduced_by_run`): a run's record
            links each of its own.
        runs_there: The facility's record of each run (:func:`facility_runs`):
            in a facility's experiment, a measurement's record links those of
            its runs.
    """
    from nr_workbench.experiment.store import run_fields, sample_fields
    from nr_workbench.tiled.schema import never_written, schema_set_for

    schema_set = schema_set_for(node)
    left = never_written(RUN_SPEC, schema_set)
    linked = RUNS in CONTEXT_TREE.theirs.get(schema_set, {})

    # nrw's own fields alone: a column a newer nrw wrote is that nrw's to
    # send, and its type is not known to be JSON's.
    samples = [
        Record(
            SAMPLES,
            sample_id,
            {
                **sample_fields(entry),
                "ipts": ipts,
                "links": {"fits": path_in(node, ANALYSIS, sample_id)},
            },
            SAMPLE_SPEC,
        )
        for sample_id, entry in sorted(catalog.samples.items())
    ]
    runs = []
    for key, entry in sorted(catalog.runs.items()):
        links: dict[str, Any] = {
            "sample": (
                path_in(node, CONTEXT, SAMPLES, entry.sample_id)
                if entry.sample_id
                else None
            ),
            "data": [
                path_in(node, where) for where in reduced.get(key.run, {}).values()
            ],
        }
        if linked:
            links["runs"] = [
                path_in(node, CONTEXT, RUNS, str(run))
                for run in _runs_of(key.run, runs_there or {})
            ]
        fields = {
            name: value for name, value in run_fields(entry).items() if name not in left
        }
        runs.append(
            Record(
                RUNS, run_key(key), {**fields, "ipts": ipts, "links": links}, RUN_SPEC
            )
        )
    return samples + runs


def _runs_of(first: int, runs_there: Mapping[int, Mapping[str, Any]]) -> list[int]:
    """The runs of the measurement whose first run is *first*, as the
    facility's records of them say: its own, and each that names it its
    measurement's first."""
    found = []
    for run, record in runs_there.items():
        measurement = record.get("measurement")
        named = (
            measurement.get("first_run") if isinstance(measurement, Mapping) else None
        )
        if run == first or named == first:
            found.append(run)
    return sorted(found)


def read_remote(
    experiment: Any, tree: Tree = CONTEXT_TREE, *, path: str | None = None
) -> Remote:
    """*tree* in the experiment's node *experiment*, read once. Its
    containers and records are named as nrw names them (:meth:`Tree.kept`);
    what else it holds is in ``others``, as named on Tiled.

    Args:
        experiment: The experiment's node.
        tree: The tree read.
        path: The experiment's node's path, whose schema set names the
            tree's containers; needed for a tree some set names otherwise.

    Raises:
        ValueError: *tree* has containers a set names otherwise, and no
            *path* says which set.
    """
    if path is None and tree.named:
        raise ValueError(f"reading {tree.name}/ needs the experiment's path")
    try:
        node = experiment[tree.name]
    except KeyError:
        return Remote()
    from nr_workbench.tiled.schema import as_kept, schema_set_for

    schema_set = schema_set_for(path or "")
    remote = Remote(node=node, metadata=dict(node.metadata), schema_set=schema_set)
    for name, container in node.items():
        if name in tree.theirs.get(schema_set, {}):
            for key, child in container.items():
                remote.theirs[(name, key)] = dict(child.metadata)
        kept = tree.kept(name, schema_set)
        if (
            kept is None
            or (tree.fixed and kept not in tree.fixed)
            or (tree.part_spec and not _says(container, tree.part_spec))
        ):
            remote.others.append(name)
            continue
        remote.containers[kept] = container
        for key, child in container.items():
            raw = dict(child.metadata)
            remote.raw[(kept, key)] = raw
            remote.records[(kept, key)] = as_kept(_specs_of(child), raw)
    remote.others.sort()
    return remote


def plan_push(
    records: list[Record], remote: Remote, tree: Tree = CONTEXT_TREE
) -> list[Planned]:
    """What a push of *records* over *remote* would do, record by record."""
    planned = []
    for record in records:
        there = remote.records.get((record.container, record.key))
        if there is None:
            planned.append(Planned("create", record))
            continue
        changed = tuple(
            name
            for name, value in record.fields.items()
            if name not in tree.ignore and there.get(name, _ABSENT) != value
        )
        planned.append(Planned("replace" if changed else "same", record, changed))
    return planned


_ABSENT = object()


def push(
    experiment: Any,
    remote: Remote,
    planned: list[Planned],
    *,
    ipts: str,
    path: str,
    url: str = "",
    tree: Tree = CONTEXT_TREE,
    context_plan: ExperimentPlan | None = None,
    signed: Mapping[str, Any] | None = None,
    unless_moved: bool = False,
) -> list[Planned]:
    """Write what *planned* changes, in its order; make what it is written in.

    The tree's header, and the experiment's own context for ``context/``, are
    written first, into the tree's own metadata: with the header when the
    tree is made, or merged over what is there, so another program's keys
    stay.

    Args:
        experiment: The experiment's own node.
        remote: *tree* as it was read for *planned*.
        planned: From :func:`plan_push`.
        ipts: The experiment's IPTS, for the tree's header.
        path: The experiment's own node's path, for the tree's header.
        url: The server, which the header names.
        tree: The tree written.
        context_plan: From :func:`plan_experiment`, for ``context/`` alone;
            nothing is written for the experiment's context without one.
        signed: Who writes, and when (:data:`SIGNED`), added to each record
            written and to the experiment's context when it is written. A
            fit's record carries its own, and is given none.
        unless_moved: Leave a record whose copy on Tiled is no longer as
            *remote* read it: written over, a change made there since would
            be lost unseen. Tiled cannot write a record only if it is
            unchanged, so this narrows the window to the moment of the write.

    Returns:
        What was written, in order.

    Raises:
        TiledSyncError: A node to make something in has no access tags, the
            first node made was read back without the tags it was given, or a
            write failed. The message names what was written before it: a
            push run again writes only what is still different.
    """
    from nr_workbench.tiled.schema import (
        as_kept,
        as_written,
        schema_set_for,
        spec_in,
        written_over,
    )

    Spec = server_module.library().Spec  # noqa: N806 - the client's class
    schema_set = schema_set_for(path)
    writes = context_plan is not None and context_plan.writes
    mark = dict(signed or {})
    own = {**context_plan.fields, **mark} if writes else None
    _check_schemas(
        remote, planned, ipts=ipts, path=path, url=url, tree=tree, mark=mark, own=own
    )
    written: list[Planned] = []
    where = f"{tree.name}/"
    unchecked = True

    def check(parent: Any, key: str, tags: list[str]) -> None:
        # The first node made is read back: which tags a server keeps depends
        # on its version and the client's alone, so it answers for the rest.
        nonlocal unchecked
        if unchecked:
            unchecked = False
            _kept(parent[key], tags, where)

    try:
        node, node_tags = remote.node, None
        if node is None:
            node_tags = _given(experiment, "The experiment's own node")
            node = experiment.create_container(
                tree.name,
                metadata=_tree_metadata(None, ipts, path, url, own, tree),
                specs=[Spec(*spec_in(tree.spec, schema_set))],
                access_tags=node_tags,
            )
            check(experiment, tree.name, node_tags)
        else:
            metadata = dict(node.metadata)
            wanted = _tree_metadata(metadata, ipts, path, url, own, tree)
            if wanted != metadata:
                node.replace_metadata(metadata=wanted)
        containers: dict[str, tuple[Any, list[str] | None]] = {
            name: (container, None) for name, container in remote.containers.items()
        }

        def container(name: str) -> tuple[Any, list[str] | None]:
            nonlocal where
            if name not in containers:
                # Made with the tree's tags, as given or as read, and named
                # as the schema set names it.
                tags = node_tags or _given(node, f"{tree.name}/")
                named = tree.on_tiled(name, schema_set)
                where = f"{tree.name}/{named}/"
                part = name not in tree.fixed and tree.part_spec is not None
                made = node.create_container(
                    named,
                    metadata={tree.part_key: name} if part and tree.part_key else None,
                    specs=(
                        [Spec(*spec_in(tree.part_spec, schema_set))]
                        if part and tree.part_spec
                        else None
                    ),
                    access_tags=tags,
                )
                check(node, named, tags)
                containers[name] = (made, tags)
            return containers[name]

        for name in tree.fixed:
            container(name)
        for item in planned:
            if item.action == "same":
                continue
            record = item.record
            parent, tags = container(record.container)
            where = tree.shown(record.path, schema_set)
            spec = spec_in(record.spec, schema_set)
            fields = as_written(record.spec, record.fields, schema_set)
            if item.action == "create":
                if unless_moved and record.key in parent:
                    continue
                given = tags or _given(
                    parent, f"{tree.on_tiled(record.container, schema_set)}/"
                )
                parent.create_container(
                    record.key,
                    metadata={**fields, **mark},
                    specs=[Spec(*spec)],
                    access_tags=given,
                )
                check(parent, record.key, given)
            else:
                there = parent[record.key]
                if unless_moved and as_kept(
                    _specs_of(there), there.metadata
                ) != remote.records.get((record.container, record.key)):
                    continue
                # Fields another program keeps on it stay; nrw's are written
                # over theirs. It says what it is now in the record's spec,
                # which replaces any version of it; another program's specs
                # and its tags stay.
                others = [
                    own
                    for own in _specs_of(there)
                    if getattr(own, "name", None) != spec[0]
                ]
                there.replace_metadata(
                    metadata={**written_over(there.metadata, fields), **mark},
                    specs=[Spec(*spec), *others],
                )
            written.append(item)
    except server_module.http_errors() as exc:
        raise TiledSyncError(
            f"{where} could not be written: {exc}. {len(written)} record(s) "
            "were written before it; push again to write the rest."
        ) from None
    return written


def _tree_metadata(
    there: Mapping[str, Any] | None,
    ipts: str,
    path: str,
    url: str,
    own: Mapping[str, Any] | None,
    tree: Tree,
) -> dict[str, Any]:
    """*tree*'s own metadata as a push writes it: the header over what is
    *there*, and the experiment's context, *own*, when it is written, over
    the context there. A key another program keeps there stays."""
    wanted = {**(there or {}), **header(ipts, path, url, tree)}
    if own is not None:
        held = (there or {}).get(EXPERIMENT)
        wanted[EXPERIMENT] = {**(held if isinstance(held, Mapping) else {}), **own}
    return wanted


def _check_schemas(
    remote: Remote,
    planned: list[Planned],
    *,
    ipts: str,
    path: str,
    url: str,
    tree: Tree,
    mark: Mapping[str, Any],
    own: Mapping[str, Any] | None,
) -> None:
    """Check each node a push would write, as it would write it, against its
    spec's schema in the experiment's schema set
    (:func:`~nr_workbench.tiled.schema.schema_set_for`): what it would hold,
    and who may write what in it
    (:func:`~nr_workbench.tiled.schema.not_nrws`).

    Raises:
        TiledSyncError: One breaks its schema, or writes a field that is not
            nrw's to write or changes a fixed one; nothing is written. The
            message names each node, its spec, and how.
    """
    from nr_workbench.tiled.schema import (
        as_written,
        not_nrws,
        problems,
        schema_set_for,
        spec_in,
        written_over,
    )

    schema_set = schema_set_for(path)
    there = dict(remote.node.metadata) if remote.node is not None else {}
    wanted = _tree_metadata(there or None, ipts, path, url, own, tree)
    writes = [
        *header(ipts, path, url, tree),
        *([EXPERIMENT] if own is not None else []),
    ]
    # Each node: where it is, its spec, the fields nrw writes, what it holds.
    nodes = [
        (
            f"{tree.name}/",
            spec_in(tree.spec, schema_set),
            {name: wanted[name] for name in writes},
            there,
        )
    ]
    made: set[str] = set()
    for item in planned:
        if item.action == "same":
            continue
        record = item.record
        name = record.container
        part = name not in tree.fixed and tree.part_spec is not None
        if part and name not in remote.containers and name not in made:
            made.add(name)
            metadata = {tree.part_key: name} if tree.part_key else {}
            nodes.append(
                (
                    f"{tree.name}/{tree.on_tiled(name, schema_set)}/",
                    spec_in(tree.part_spec, schema_set),
                    metadata,
                    {},
                )
            )
        fields = as_written(record.spec, record.fields, schema_set)
        nodes.append(
            (
                f"{tree.name}/{tree.shown(record.path, schema_set)}",
                spec_in(record.spec, schema_set),
                {**fields, **mark},
                remote.raw.get((name, record.key)) or {},
            )
        )
    checked = [node for node in nodes if node[1] is not None]
    broken = [
        f"  {where} ({' '.join(spec)}): {problem}"
        for where, spec, written, held in checked
        for problem in problems(spec, written_over(held, written), schema_set)
    ]
    if broken:
        raise TiledSyncError(
            f"Nothing was written: what nrw would write breaks the {schema_set} "
            "schema of its spec:\n" + "\n".join(broken)
        )
    theirs = [
        f"  {where} ({' '.join(spec)}): {problem}"
        for where, spec, written, held in checked
        for problem in not_nrws(spec, written, held, schema_set)
    ]
    if theirs:
        raise TiledSyncError(
            "Nothing was written: what nrw would write is not nrw's to write, "
            f"as the {schema_set} schema of its spec says:\n" + "\n".join(theirs)
        )


def _kept(node: Any, given: list[str], where: str) -> None:
    """Whether *node*, as the server read back holds it, has each tag it was
    *given*.

    Raises:
        TiledSyncError: It lacks one: the server dropped what it was sent.
    """
    held = tags_of(node)
    if set(given) <= set(held):
        return
    raise TiledSyncError(
        f"{where} was made on Tiled without the tags it was given "
        f"({', '.join(given)}): it has {', '.join(held) or 'none'}, so it is its "
        "maker's alone, unseen by everyone else on the experiment. Nothing more "
        "was made. A server keeps only tags sent as its own version of Tiled "
        "sends them: the Tiled client here and the server differ in version."
    )


def _specs_of(node: Any) -> list[Any]:
    """The specs *node* names, as the client gives them."""
    return list(getattr(node, "specs", None) or ())


def _says(node: Any, spec: tuple[str, str]) -> bool:
    """Whether *node*'s specs name *spec*."""
    return any(
        (getattr(own, "name", None), getattr(own, "version", None)) == spec
        for own in getattr(node, "specs", None) or ()
    )


def _given(node: Any, what: str) -> list[str]:
    """The tags what is made in *node* is given: its own.

    Raises:
        TiledSyncError: It has none, and what nrw made in it would be its
            maker's alone.
    """
    tags = tags_of(node)
    if not tags:
        raise TiledSyncError(
            f"{what} on Tiled has no access tags: what nrw made in it would be "
            "its maker's alone, unseen by everyone else on the experiment. "
            "Nothing more was made."
        )
    return tags
