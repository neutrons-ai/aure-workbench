"""Reduced files copied in from Tiled, when the data mount is out of reach.

The experiment's node holds the files the reduction wrote, one ``bytes`` node
per file, named as the file (another process registers them), in one of two
layouts. A facility's node (``neutrons/REF_L/IPTS-1``) keeps them in
``reduced/``: a node per run, holding a node per reduction of it, named for
its time, and ``latest``, the newest; a reduction's files may sit in a folder
of it (``new_reduction/``). A project's node (``projects/isaac/IPTS-1``) keeps
them in ``autoreduction/``, by name. Of a facility's, the files of each run's
newest reduction are read, at the path of that reduction.

A pull copies each one the data folder lacks into that folder, and nothing
else: a file the folder holds already, or comes to hold while the pull runs,
is left as it is, since a size or a time would not tell a re-reduction from
the same file. The folder watcher does the rest, as for any file that appears.

Only names the reduction writes are copied. Each is written under a hidden
name and renamed whole, so the watcher never reads half of one. Nothing is
written on Tiled.

Each file is fetched by the route the client's own ``raw_export`` takes, but
not through it: in tiled 0.2.18 that logs a failed download as a line of
output, rather than raising it, and draws a progress bar for every file.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nr_workbench.tiled.server import TiledSyncError, http_errors

#: Where a project's node keeps the reduced files, by name.
AUTOREDUCTION = "autoreduction"

#: Where a facility's node keeps them: a node per run, each holding a node per
#: reduction of the run and :data:`LATEST`, the newest.
REDUCED = "reduced"

#: A run's newest reduction, in a facility's node.
LATEST = "latest"

#: Where nrw.toml says what a chosen pull copies of a measurement.
PULL_TABLE = "tiled.pull"


@dataclass(frozen=True)
class PullSettings:
    """What a chosen pull copies of a measurement unless told otherwise:
    ``[tiled.pull]`` in nrw.toml, and these defaults without it.

    Attributes:
        reduction: Which reduction's segment files: ``"partial"``
            (``_partial.txt``) or ``"autoreduction"`` (``_autoreduction.dat``).
        combined: Whether that reduction's combined file too.
    """

    reduction: str = "partial"
    combined: bool = False


def read_pull_settings(document: Mapping[str, Any]) -> PullSettings:
    """Read ``[tiled.pull]`` of a parsed ``nrw.toml``.

    Args:
        document: The parsed file (``ProjectConfig.raw``).

    Returns:
        The settings; the defaults for what it does not set.

    Raises:
        ProjectConfigError: A table, key or value is not one this reads: a
            setting misspelled must not read as one that holds.
    """
    from nr_workbench.instrument.reduced import AUTOREDUCTION_DIALECT, PARTIAL_DIALECT
    from nr_workbench.project.config import ProjectConfigError

    tiled = document.get("tiled", {})
    if not isinstance(tiled, Mapping):
        raise ProjectConfigError(f"[tiled] must be a table, not {tiled!r}.")
    table = tiled.get("pull", {})
    if not isinstance(table, Mapping):
        raise ProjectConfigError(f"[{PULL_TABLE}] must be a table, not {table!r}.")
    unknown = sorted(set(table) - {"reduction", "combined"})
    if unknown:
        raise ProjectConfigError(
            f"[{PULL_TABLE}] sets reduction and combined, not {', '.join(unknown)}."
        )
    defaults = PullSettings()
    reduction = table.get("reduction", defaults.reduction)
    reductions = (PARTIAL_DIALECT, AUTOREDUCTION_DIALECT)
    if reduction not in reductions:
        raise ProjectConfigError(
            f"[{PULL_TABLE}] reduction is {' or '.join(map(repr, reductions))}, "
            f"not {reduction!r}."
        )
    combined = table.get("combined", defaults.combined)
    if not isinstance(combined, bool):
        raise ProjectConfigError(
            f"[{PULL_TABLE}] combined is true or false, not {combined!r}."
        )
    return PullSettings(reduction, combined)


@dataclass(frozen=True)
class OnTiled:
    """A reduced file on Tiled.

    Attributes:
        name: Its name, there and in the data folder.
        node: Its node.
        path: Where it is in the experiment's node: what a link names.
    """

    name: str
    node: Any
    path: str


@dataclass(frozen=True)
class Reduced:
    """The reduced files an experiment's node holds.

    Attributes:
        tree: Where it keeps them: :data:`REDUCED` or :data:`AUTOREDUCTION`.
        files: Each file, by name, in name order.
    """

    tree: str
    files: dict[str, OnTiled]


@dataclass(frozen=True)
class Missing:
    """A file on Tiled the folder lacks: its name, there and here, and node."""

    name: str
    node: Any


def run_of(name: str) -> int | None:
    """The run a reduced file's *name* belongs to; ``None`` when it is no name
    the reduction writes."""
    from nr_workbench.instrument.reduced import ReducedName, canonical_name

    parsed = canonical_name(name)
    if isinstance(parsed, ReducedName):
        return parsed.run
    return parsed


def reduced_by_run(experiment: Any) -> dict[int, dict[str, str]]:
    """The reduced files in the experiment's node, by run: each one's path
    there, by name, in name order. What a run's record and a fit's link to.
    Nothing when the experiment has none, or none shared with this login."""
    found = reduced_files(experiment)
    by_run: dict[int, dict[str, str]] = {}
    for name, file in found.files.items() if found is not None else ():
        run = run_of(name)
        if run is not None:
            by_run.setdefault(run, {})[name] = file.path
    return by_run


def reduced_files(experiment: Any) -> Reduced | None:
    """The reduced files the experiment's node holds: in ``reduced/``, a
    facility's, or ``autoreduction/``, a project's. ``None`` when it holds
    neither, or neither shared with this login: the server says the same for
    both."""
    reduced = _child(experiment, REDUCED)
    if reduced is not None:
        files: dict[str, OnTiled] = {}
        for run, node in sorted(reduced.items()):
            version, newest = _newest(node)
            if newest is None:
                continue
            for where, name, file in _files_in(newest):
                path = "/".join((REDUCED, run, version, *where, name))
                files.setdefault(name, OnTiled(name, file, path))
        return Reduced(REDUCED, dict(sorted(files.items())))
    autoreduction = _child(experiment, AUTOREDUCTION)
    if autoreduction is None:
        return None
    return Reduced(
        AUTOREDUCTION,
        {
            name: OnTiled(name, node, f"{AUTOREDUCTION}/{name}")
            for name, node in sorted(autoreduction.items())
        },
    )


def _child(node: Any, key: str) -> Any | None:
    """*node*'s child *key*; ``None`` when it has none shared with this
    login."""
    try:
        return node[key]
    except KeyError:
        return None


def _newest(run: Any) -> tuple[str, Any | None]:
    """A run's newest reduction in a facility's node, and the name of its
    node: the one ``latest`` names, and ``latest`` when it names none of the
    run's; the last by name when the run has no ``latest``."""
    versions = dict(run.items())
    latest = versions.pop(LATEST, None)
    if latest is None:
        if not versions:
            return LATEST, None
        named = max(versions)
        return named, versions[named]
    version = (latest.metadata or {}).get("version")
    if not (isinstance(version, str) and version in versions):
        version = LATEST
    return version, latest


def _files_in(
    node: Any, where: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], str, Any]]:
    """Each file in *node*, at any depth: the folders it is in, its name, and
    its node."""
    for key, child in node.items():
        if child.item["attributes"].get("structure_family") == "container":
            yield from _files_in(child, (*where, key))
        else:
            yield where, key, child


def plan_pull(
    files: Mapping[str, OnTiled], folder: Path | None
) -> tuple[list[Missing], int]:
    """What a pull would copy of *files* into *folder*.

    Args:
        files: The reduced files on Tiled, by name (:attr:`Reduced.files`).
        folder: The data folder; ``None`` when it cannot be worked out, and
            so holds nothing.

    Returns:
        The files to copy, by name; and how many the folder holds already.
    """
    missing, held = [], 0
    for name, file in files.items():
        if run_of(name) is None:
            continue
        if folder is not None and (folder / name).exists():
            held += 1
        else:
            missing.append(Missing(name, file.node))
    return sorted(missing, key=lambda m: m.name), held


def content_of(node: Any) -> bytes | None:
    """The one file a ``bytes`` node holds; ``None`` when it holds other than
    one file.

    Raises:
        Exception: One of :func:`~nr_workbench.tiled.server.http_errors`: the
            download failed, or the server refused it.
    """
    assets = [asset for source in node.data_sources() or () for asset in source.assets]
    if len(assets) != 1 or assets[0].is_directory:
        return None
    link = node.item["links"]["self"].replace("/metadata", "/asset/bytes", 1)
    response = node.context.http_client.get(
        link, params={"id": assets[0].id}, headers={"Accept-Encoding": "identity"}
    )
    response.raise_for_status()
    return response.content


def writable(folder: Path) -> bool:
    """Whether *folder* is a directory this account can write files into."""
    return folder.is_dir() and os.access(folder, os.W_OK | os.X_OK)


def pull(missing: Iterable[Missing], folder: Path) -> list[Path]:
    """Copy each of *missing* into *folder*, whole.

    Returns:
        The files written, in order.

    Raises:
        TiledSyncError: *folder* is not a directory nrw may write, or a file
            could not be downloaded. The message names what was copied
            before it: a pull run again copies only what is still missing.
    """
    if not writable(folder):
        raise TiledSyncError(
            f"{folder} is not a folder nrw can write: create it, or point "
            "[experiment.source] location at one of yours."
        )
    written: list[Path] = []
    for item in missing:
        target = folder / item.name
        partial: Path | None = None
        try:
            data = content_of(item.node)
            if data is None:
                raise TiledSyncError(
                    f"{item.name} on Tiled is not one file: nothing of it was "
                    f"copied. {_before(written)}"
                )
            partial = _staged(folder, item.name, data)
            if target.exists():
                continue  # written meanwhile, by the reduction or a person
            os.replace(partial, target)
        except http_errors() as exc:
            raise TiledSyncError(
                f"{item.name} could not be downloaded: {exc}. {_before(written)}"
            ) from None
        except OSError as exc:
            raise TiledSyncError(
                f"{target} could not be written: {exc}. {_before(written)}"
            ) from None
        finally:
            if partial is not None:
                partial.unlink(missing_ok=True)
        written.append(target)
    return written


def _staged(folder: Path, name: str, data: bytes) -> Path:
    """*data* in a hidden file of *folder* made by this call alone, to be
    renamed to *name*: its name is new, and it is created only where nothing,
    a link included, is there already."""
    partial = folder / f".{name}.{secrets.token_hex(6)}.nrw-pull"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(partial, flags, 0o644)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return partial


@dataclass(frozen=True)
class Stale:
    """A file the folder holds that Tiled has a newer reduction of.

    Attributes:
        name: Its name, there and here.
        node: Its node on Tiled.
        sha256: What the newer bytes hash to, as their reduction says;
            ``None`` when it says nothing.
        replaces: What the folder's file may hash to for it to be replaced:
            what an earlier reduction on Tiled hashed to.
    """

    name: str
    node: Any
    sha256: str | None
    replaces: frozenset[str]


def replace(
    stale: Iterable[Stale], folder: Path, *, aside: Path | None = None
) -> dict[str, str]:
    """Replace each of *stale* in *folder* with Tiled's newer bytes, whole,
    when the folder's file still hashes to one it replaces: a file written
    meanwhile, by the reduction or a person, is left. With *aside*, a folder
    in *folder*, the file replaced is moved there first, not written over.

    Returns:
        The sha256 of the bytes each replaced file held, by name.

    Raises:
        TiledSyncError: *folder* is not a directory nrw may write, or a file
            could not be downloaded, or Tiled's bytes are not those its
            reduction names. The message names what was replaced before it.
    """
    import hashlib

    if not writable(folder):
        raise TiledSyncError(
            f"{folder} is not a folder nrw can write: create it, or point "
            "[experiment.source] location at one of yours."
        )
    from nr_workbench.fsutil import ConfinementError, confined

    if aside is not None:
        try:
            confined(folder, aside)
        except ConfinementError as exc:
            raise TiledSyncError(f"{exc} Nothing was replaced.") from None
    replaced: dict[str, str] = {}
    for item in stale:
        target = folder / item.name
        partial: Path | None = None
        try:
            data = content_of(item.node)
            if data is None:
                raise TiledSyncError(
                    f"{item.name} on Tiled is not one file: it was not replaced. "
                    f"{_replaced_before(replaced)}"
                )
            if item.sha256 and hashlib.sha256(data).hexdigest() != item.sha256:
                raise TiledSyncError(
                    f"{item.name} on Tiled is not the bytes its reduction names: "
                    f"reduced again meanwhile? It was not replaced. "
                    f"{_replaced_before(replaced)}"
                )
            partial = _staged(folder, item.name, data)
            try:
                held = hashlib.sha256(target.read_bytes()).hexdigest()
            except OSError:
                held = None
            if held not in item.replaces:
                continue  # written meanwhile, by the reduction or a person
            if aside is not None:
                aside.mkdir(exist_ok=True)
                try:
                    confined(folder, aside)
                except ConfinementError as exc:
                    raise TiledSyncError(
                        f"{exc} {_replaced_before(replaced)}"
                    ) from None
                os.replace(target, aside / item.name)
            os.replace(partial, target)
        except http_errors() as exc:
            raise TiledSyncError(
                f"{item.name} could not be downloaded: {exc}. "
                f"{_replaced_before(replaced)}"
            ) from None
        except OSError as exc:
            raise TiledSyncError(
                f"{target} could not be written: {exc}. {_replaced_before(replaced)}"
            ) from None
        finally:
            if partial is not None:
                partial.unlink(missing_ok=True)
        replaced[item.name] = held
    return replaced


def _replaced_before(replaced: Mapping[str, str]) -> str:
    return (
        f"{len(replaced)} file(s) were replaced before it; pull again to replace "
        "the rest."
    )


def _before(written: list[Path]) -> str:
    return f"{len(written)} file(s) were copied before it; pull again to copy the rest."
