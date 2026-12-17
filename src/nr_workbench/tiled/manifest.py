"""What Tiled holds of the experiment's reduced files, measurement by
measurement, and how each file compares with the one in the data folder.

The facility registers each run's reduced files under ``reduced/<run>/``: a
node per reduction of the run, named for its time, each with
``files: {name: sha256}`` in its metadata, and ``latest``, the newest
(:mod:`nr_workbench.tiled.data`). One measurement's segments sit under several
runs, one per run that measured them, and its name says which: a segment file
``REFL_<first run>_<segment>_<run>_partial.txt`` (or ``_autoreduction.dat``,
the other reduction), a combined file ``REFL_<first run>_combined_data_auto.txt``
(or ``_combined_autoreduction.dat``). A facility's combined file may be stale:
registered with the first segment, and not again.

What was read is kept in ``.nrw/cache/tiled-reduced.json``, never pushed or
committed: for each run its reductions, and the newest one's files, each with
its path, its sha256 and those of the earlier reductions at its name. Every
command that reads it refreshes it first: a run whose ``latest`` names the
reduction kept, and has no reduction more or less, is not read again
(:func:`refresh`). With it the file keeps each measurement, as compared with
the data folder at that refresh: its segments by reduction, its combined
file, and the state of each.

A project's node (``autoreduction/``) keeps one copy of each file and no
hashes: a file there is here or missing, and nothing more is known of it.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nr_workbench.fsutil import advisory_lock, atomic_write_bytes
from nr_workbench.instrument.reduced import (
    AUTOREDUCTION_DIALECT,
    PARTIAL_DIALECT,
    canonical_combined_autoreduction,
    canonical_name,
)
from nr_workbench.project.layout import ProjectLayout
from nr_workbench.tiled.data import AUTOREDUCTION, LATEST, REDUCED, _files_in

#: The manifest, in the project's cache.
MANIFEST_FILE = "tiled-reduced.json"

#: The reductions, by the name ``[tiled.pull] reduction`` gives each.
REDUCTIONS = (PARTIAL_DIALECT, AUTOREDUCTION_DIALECT)

#: A file on Tiled the data folder does not hold.
MISSING = "missing"
#: The data folder holds the newest reduction's bytes.
HERE = "here"
#: The data folder holds an earlier reduction's bytes: Tiled has a newer one.
RE_REDUCED = "re-reduced"
#: The data folder holds a file nr-watcher rebuilt from the monitor's report.
REBUILT = "rebuilt"
#: The data folder holds bytes no reduction on Tiled had: edited, or reduced
#: elsewhere.
DIFFERS = "differs"

#: How much of a file's head is read for its header.
_HEAD_BYTES = 65536


@dataclass(frozen=True)
class TiledFile:
    """A reduced file on Tiled, as its run's newest reduction holds it.

    Attributes:
        name: Its name, there and in the data folder.
        run: The run it is under: the one that measured it.
        version: The reduction it is of; ``latest`` when that names none.
        path: Where it is in the experiment's node.
        sha256: What its reduction's metadata says its bytes hash to;
            ``None`` when it says nothing.
        earlier: What the earlier reductions of its run, at its name, hashed to.
    """

    name: str
    run: int
    version: str
    path: str
    sha256: str | None
    earlier: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "earlier": list(self.earlier),
        }


@dataclass(frozen=True)
class RunOnTiled:
    """One run's reductions on Tiled, as last read.

    Attributes:
        run: The run.
        version: Its newest reduction: the one ``latest`` names.
        versions: Every reduction of it, ``latest`` aside, by name.
        time: When the newest was registered, as its metadata says.
        files: Each file of the newest, by name.
    """

    run: int
    version: str
    versions: tuple[str, ...]
    time: str | None
    files: dict[str, TiledFile]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "versions": list(self.versions),
            "time": self.time,
            "files": {name: f.to_dict() for name, f in self.files.items()},
        }

    @classmethod
    def from_dict(cls, run: int, kept: Mapping[str, Any]) -> RunOnTiled | None:
        """A run kept in the manifest; ``None`` when it was not kept as this
        writes it, to be read again."""
        version, versions, files = (
            kept.get("version"),
            kept.get("versions"),
            kept.get("files"),
        )
        if not (
            isinstance(version, str)
            and isinstance(versions, list)
            and all(isinstance(v, str) for v in versions)
            and isinstance(files, dict)
        ):
            return None
        read: dict[str, TiledFile] = {}
        prefix = f"{REDUCED}/{run}/{version}/"
        for name, held in files.items():
            if not (isinstance(held, dict) and isinstance(held.get("path"), str)):
                return None
            # A path is put in a request with the person's login: only one
            # rebuilt alike from the run's own reduction and the file's name.
            path = held["path"]
            if not (
                path.startswith(prefix)
                and _node_path(run, version, path[len(prefix) :]) == path
                and path.rsplit("/", 1)[-1] == name
            ):
                return None
            sha, earlier = held.get("sha256"), held.get("earlier", [])
            if not (sha is None or isinstance(sha, str)) or not isinstance(
                earlier, list
            ):
                return None
            read[name] = TiledFile(
                name,
                run,
                version,
                path,
                sha,
                tuple(e for e in earlier if isinstance(e, str)),
            )
        time = kept.get("time")
        return cls(
            run, version, tuple(versions), time if isinstance(time, str) else None, read
        )


@dataclass(frozen=True)
class Reduction:
    """One reduction of a measurement, as Tiled holds it.

    Attributes:
        segments: Each segment's file, by segment number.
        combined: Its combined file, possibly stale; ``None`` when it has none.
    """

    segments: dict[int, TiledFile] = field(default_factory=dict)
    combined: TiledFile | None = None

    def files(self, *, combined: bool = False) -> list[TiledFile]:
        """Its segment files, in order, and its combined file when asked."""
        found = [self.segments[n] for n in sorted(self.segments)]
        if combined and self.combined is not None:
            found.append(self.combined)
        return found


@dataclass(frozen=True)
class Measurement:
    """One measurement's reduced files on Tiled.

    Attributes:
        run: Its first run, which names it.
        reductions: Each reduction Tiled holds of it, by name
            (:data:`REDUCTIONS`).
    """

    run: int
    reductions: dict[str, Reduction]

    def runs(self) -> list[int]:
        """The runs its files are under."""
        return sorted(
            {
                f.run
                for reduction in self.reductions.values()
                for f in reduction.files(combined=True)
            }
        )


@dataclass(frozen=True)
class Manifest:
    """What Tiled holds of an experiment's reduced files.

    Attributes:
        place: The experiment's address: its server and node.
        tree: Where its node keeps them: :data:`~nr_workbench.tiled.data.REDUCED`
            or :data:`~nr_workbench.tiled.data.AUTOREDUCTION`; ``None`` when
            it holds neither, or neither shared with this login.
        runs: Each run's reductions, by run.
    """

    place: str
    tree: str | None
    runs: dict[int, RunOnTiled]

    def files(self) -> dict[str, TiledFile]:
        """Every file, by name: of two runs holding one name, the later's."""
        return {
            name: f
            for run in sorted(self.runs)
            for name, f in self.runs[run].files.items()
        }

    def measurements(self) -> dict[int, Measurement]:
        """Each measurement Tiled holds files of, by its first run.

        A file whose name the reduction does not write (a template, say) is
        no measurement's.
        """
        found: dict[int, dict[str, Reduction]] = {}
        for name, file in self.files().items():
            named = _named(name)
            if named is None:
                continue
            first, reduction, segment = named
            held = found.setdefault(first, {}).setdefault(reduction, Reduction())
            if segment is None:
                found[first][reduction] = Reduction(held.segments, file)
            else:
                held.segments[segment] = file
        return {
            run: Measurement(run, dict(sorted(reductions.items())))
            for run, reductions in sorted(found.items())
        }


def _named(name: str) -> tuple[int, str, int | None] | None:
    """What a reduced file's name says: its measurement's first run, its
    reduction, and its segment (``None`` for a combined file); ``None`` when
    it is no name the reduction writes."""
    parsed = canonical_name(name)
    if isinstance(parsed, int):
        return parsed, PARTIAL_DIALECT, None
    if parsed is not None:
        return parsed.run, parsed.dialect, parsed.segment
    run = canonical_combined_autoreduction(name)
    if run is not None:
        return run, AUTOREDUCTION_DIALECT, None
    return None


# --------------------------------------------------------------------------
# Reading Tiled
# --------------------------------------------------------------------------


def read_runs(
    experiment: Any, kept: Mapping[int, RunOnTiled] | None = None
) -> tuple[str | None, dict[int, RunOnTiled]]:
    """Each run's reductions in the experiment's node.

    Args:
        experiment: The experiment's node.
        kept: What was read before, by run: a run whose ``latest`` names the
            same reduction, among the same reductions, is kept as it was.

    Returns:
        Where the node keeps its reduced files (``None`` when it holds
        neither tree, or neither shared with this login), and each run's.

    Raises:
        Exception: One of :func:`~nr_workbench.tiled.server.http_errors`.
    """
    kept = kept or {}
    reduced = _child(experiment, REDUCED)
    if reduced is not None:
        runs: dict[int, RunOnTiled] = {}
        for key, node in reduced.items():
            if not (key.isascii() and key.isdigit() and str(int(key)) == key):
                continue
            run = _run(int(key), node, kept.get(int(key)))
            if run is not None:
                runs[run.run] = run
        return REDUCED, dict(sorted(runs.items()))
    autoreduction = _child(experiment, AUTOREDUCTION)
    if autoreduction is None:
        return None, {}
    by_run: dict[int, dict[str, TiledFile]] = {}
    for name, _node in autoreduction.items():
        named = _named(name)
        if named is None:
            continue
        run = _subrun(name) or named[0]
        by_run.setdefault(run, {})[name] = TiledFile(
            name, run, LATEST, f"{AUTOREDUCTION}/{name}", None
        )
    return AUTOREDUCTION, {
        run: RunOnTiled(run, LATEST, (), None, dict(sorted(files.items())))
        for run, files in sorted(by_run.items())
    }


def _subrun(name: str) -> int | None:
    """The run a segment file's name says measured it."""
    parsed = canonical_name(name)
    return None if parsed is None or isinstance(parsed, int) else parsed.subrun


def _child(node: Any, key: str) -> Any | None:
    try:
        return node[key]
    except KeyError:
        return None


def read_run(experiment: Any, run: int) -> RunOnTiled | None:
    """Run *run*'s reductions in a facility's node, read now, whatever the
    manifest keeps; ``None`` when it has none, or none shared with this
    login."""
    node = _child(experiment, f"{REDUCED}/{run}")
    return _run(run, node, None) if node is not None else None


#: A node's key, as nrw puts it in a request path: no dot segment, no
#: separator, nothing a server would read as anything else.
_SAFE_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _node_path(run: int, version: str, relative: str) -> str | None:
    """Where the file at *relative* in run *run*'s reduction *version* is in
    the experiment's node; ``None`` when a part of it is no key nrw puts in a
    request (:data:`_SAFE_KEY`)."""
    parts = (str(run), version, *relative.split("/"))
    if not all(_SAFE_KEY.fullmatch(part) for part in parts):
        return None
    return "/".join((REDUCED, *parts))


def _run(number: int, node: Any, kept: RunOnTiled | None) -> RunOnTiled | None:
    """Run *number*'s reductions, read from its *node*; *kept* when it is what
    was read before. ``None`` when the run has no reduction."""
    versions = dict(node.items())
    latest = versions.pop(LATEST, None)
    if latest is not None:
        version = (latest.metadata or {}).get("version")
        newest = versions.get(version) if isinstance(version, str) else None
        if newest is None:
            version, newest = LATEST, latest
    elif versions:
        version = max(versions)
        newest = versions[version]
    else:
        return None
    names = tuple(sorted(versions))
    if kept is not None and kept.version == version and kept.versions == names:
        return kept
    hashes = _hashes(newest)
    before = [
        _hashes(child) for other, child in sorted(versions.items()) if other != version
    ]
    files: dict[str, TiledFile] = {}
    for where, name, _file in _files_in(newest):
        relative = "/".join((*where, name))
        path = _node_path(number, version, relative)
        if path is None:
            continue
        sha = hashes.get(relative) or hashes.get(name)
        earlier: list[str] = []
        for theirs in before:
            held = theirs.get(relative) or theirs.get(name)
            if held and held != sha and held not in earlier:
                earlier.append(held)
        files.setdefault(
            name,
            TiledFile(name, number, version, path, sha, tuple(earlier)),
        )
    time = (newest.metadata or {}).get("time")
    return RunOnTiled(
        number, version, names, str(time) if time else None, dict(sorted(files.items()))
    )


def _hashes(node: Any) -> dict[str, str]:
    """A reduction's ``files: {name: sha256}``, lower case."""
    files = (node.metadata or {}).get("files")
    if not isinstance(files, Mapping):
        return {}
    return {
        str(name): value.lower()
        for name, value in files.items()
        if isinstance(value, str) and value
    }


# --------------------------------------------------------------------------
# The data folder
# --------------------------------------------------------------------------


def sha256_of(path: Path) -> str | None:
    """The sha256 of the file at *path*; ``None`` when there is none to read."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def rebuilt(path: Path) -> bool:
    """Whether the file at *path* is one nr-watcher rebuilt from the monitor's
    reduction report: its header says so, in its ``# Reduction`` line or in
    its ``# Meta:``."""
    try:
        with path.open("rb") as handle:
            head = handle.read(_HEAD_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return False
    for line in head.splitlines():
        if not line.startswith("#"):
            break
        if line.startswith("# Reduction nr-watcher") and "rebuilt from" in line:
            return True
        if line.startswith("# Meta:"):
            try:
                meta = json.loads(line[len("# Meta:") :])
            except ValueError:
                continue
            if isinstance(meta, dict) and meta.get("source") == "nr-watcher":
                return True
    return False


def state_of(file: TiledFile, folder: Path | None) -> str:
    """How the data folder's file at *file*'s name compares with it."""
    path = folder / file.name if folder is not None else None
    if path is None or not path.is_file():
        return MISSING
    if file.sha256 is None and not file.earlier:
        # Nothing to compare with: a project's node keeps no hashes.
        return REBUILT if rebuilt(path) else HERE
    sha = sha256_of(path)
    if sha == file.sha256:
        return HERE
    if sha in file.earlier:
        return RE_REDUCED
    return REBUILT if rebuilt(path) else DIFFERS


# --------------------------------------------------------------------------
# The manifest
# --------------------------------------------------------------------------


def manifest_path(project: Path) -> Path:
    return ProjectLayout(root=Path(project)).cache_dir / MANIFEST_FILE


def load(project: Path, place: str) -> dict[int, RunOnTiled]:
    """The runs kept for the experiment at *place*; none when the manifest is
    of another experiment, or cannot be read."""
    try:
        kept = json.loads(manifest_path(project).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(kept, dict) or kept.get("place") != place:
        return {}
    runs = kept.get("runs")
    if not isinstance(runs, dict):
        return {}
    found: dict[int, RunOnTiled] = {}
    for key, held in runs.items():
        if isinstance(key, str) and key.isascii() and key.isdigit():
            run = (
                RunOnTiled.from_dict(int(key), held) if isinstance(held, dict) else None
            )
            if run is not None:
                found[int(key)] = run
    return found


def refresh(
    project: Path,
    experiment: Any,
    place: str,
    *,
    folder: Path | None,
    planned: Mapping[int, int] | None = None,
    wanted: str = PARTIAL_DIALECT,
    combined: bool = False,
) -> Manifest:
    """Read what Tiled holds of the experiment's reduced files, reading again
    only the runs that changed, and keep it with each measurement's state.

    Args:
        project: The project, whose cache keeps the manifest.
        experiment: The experiment's node; ``None`` when it is not on Tiled,
            or not shared with this login.
        place: The experiment's address: its server and node.
        folder: The data folder its files are compared with; ``None`` when it
            cannot be worked out.
        planned: How many segments each measurement has, by its first run, as
            the catalog says.
        wanted: The reduction a pull takes (``[tiled.pull] reduction``).
        combined: Whether a pull takes the combined file too.

    Raises:
        Exception: One of :func:`~nr_workbench.tiled.server.http_errors`.
    """
    if experiment is None:
        tree, runs = None, {}
    else:
        tree, runs = read_runs(experiment, load(project, place))
    manifest = Manifest(place, tree, runs)
    path = manifest_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(
        {
            "place": place,
            "tree": tree,
            "checked": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "folder": str(folder) if folder is not None else None,
            "runs": {str(run): r.to_dict() for run, r in runs.items()},
            "measurements": [
                summary(
                    m,
                    folder,
                    planned=(planned or {}).get(m.run),
                    wanted=wanted,
                    combined=combined,
                )
                for m in manifest.measurements().values()
            ],
        },
        indent=1,
        ensure_ascii=False,
    ).encode("utf-8")
    with advisory_lock(path):
        atomic_write_bytes(path, data, scratch=path.parent)
    return manifest


# --------------------------------------------------------------------------
# A measurement, against the data folder
# --------------------------------------------------------------------------

#: A measurement none of whose files the data folder holds.
NEW = "new"
#: Some of its files are here, and the rest not.
PARTLY_HERE = "partly here"
#: Each of its files is here, as Tiled's newest reduction has it.
ALL_HERE = "here"
#: One of its files here is rebuilt from the monitor's report.
REBUILT_HERE = "rebuilt here"
#: One of its files here is of an earlier reduction than Tiled's newest.
RE_REDUCED_SINCE = "re-reduced"
#: One of its files here is like no reduction on Tiled.
DIFFERS_HERE = "differs here"


def chosen_reduction(
    measurement: Measurement, folder: Path | None, wanted: str, *, insist: bool = False
) -> str:
    """The reduction of *measurement* to show and pull: *wanted*, when Tiled
    has it and a person asked for it by name (*insist*); else the one whose
    files the data folder holds, when one does (its second waits for a
    person's word); else *wanted* when Tiled has it; else the one it has."""
    if insist and wanted in measurement.reductions:
        return wanted
    here = held_reductions(measurement, folder)
    if here:
        return wanted if wanted in here else here[0]
    if wanted in measurement.reductions:
        return wanted
    return next(iter(measurement.reductions))


def held_reductions(measurement: Measurement, folder: Path | None) -> list[str]:
    """The reductions of *measurement* of which the data folder holds a
    segment file."""
    if folder is None:
        return []
    return [
        name
        for name, reduction in measurement.reductions.items()
        if any((folder / f.name).is_file() for f in reduction.segments.values())
    ]


def state(states: Iterable[str]) -> str:
    """A measurement's state, from its files' (:func:`state_of`)."""
    states = list(states)
    if REBUILT in states:
        return REBUILT_HERE
    if RE_REDUCED in states:
        return RE_REDUCED_SINCE
    if DIFFERS in states:
        return DIFFERS_HERE
    if all(s == MISSING for s in states):
        return NEW
    if MISSING in states:
        return PARTLY_HERE
    return ALL_HERE


def incomplete(reduction: Reduction, planned: int | None) -> bool:
    """Whether Tiled holds fewer of a reduction's segments than it has: fewer
    than *planned* when the catalog says how many, else a gap in their
    numbers."""
    numbers = sorted(reduction.segments)
    if planned is not None:
        return numbers != list(range(1, planned + 1))
    return bool(numbers) and numbers != list(range(1, numbers[-1] + 1))


def stale(reduction: Reduction) -> bool:
    """Whether a reduction's combined file may be stale: registered under an
    earlier run than its last segment's, and not again since."""
    if reduction.combined is None or not reduction.segments:
        return False
    return reduction.combined.run < max(f.run for f in reduction.segments.values())


def summary(
    measurement: Measurement,
    folder: Path | None,
    *,
    planned: int | None = None,
    wanted: str = PARTIAL_DIALECT,
    insist: bool = False,
    combined: bool = False,
) -> dict[str, Any]:
    """A measurement, as `nrw tiled data --json` and the manifest list it.

    Args:
        measurement: The measurement.
        folder: The data folder.
        planned: How many segments it has, as the catalog says.
        wanted: The reduction asked for (:func:`chosen_reduction`).
        insist: Whether a person asked for it by name.
        combined: Whether its combined file counts in its state.
    """
    reduction_name = chosen_reduction(measurement, folder, wanted, insist=insist)
    reduction = measurement.reductions[reduction_name]
    files = {f.name: state_of(f, folder) for f in reduction.files(combined=True)}
    counted = [files[f.name] for f in reduction.files(combined=combined)]
    others = [name for name in measurement.reductions if name != reduction_name]
    return {
        "run": measurement.run,
        "runs": measurement.runs(),
        "reduction": reduction_name,
        "state": state(counted),
        "incomplete": incomplete(reduction, planned),
        "planned": planned,
        "segments": {
            str(n): {"name": f.name, "state": files[f.name], "version": f.version}
            for n, f in sorted(reduction.segments.items())
        },
        "combined": (
            {
                "name": reduction.combined.name,
                "state": files[reduction.combined.name],
                "version": reduction.combined.version,
                "stale": stale(reduction),
            }
            if reduction.combined is not None
            else None
        ),
        "others": others,
        "others_here": [r for r in held_reductions(measurement, folder) if r in others],
    }
