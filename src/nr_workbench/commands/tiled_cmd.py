"""``nrw tiled``: log in, say what is on Tiled for this experiment, push the
catalog and the starred and final fits to it, and pull them back with its
reduced files.

Each command is a person's: it acts with their login, and the guard refuses
them all to an agent. Every way the client fails is caught in one place,
:func:`nr_workbench.tiled.server.talking`.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import click

#: What a pull started outside a project is told, after "run `nrw init`".
OR_GIVE_IPTS = (
    " Or give --ipts, as `nrw tiled pull --ipts IPTS-34347` does: it makes the "
    "experiment's project in a folder of that name, and pulls into it."
)


def _start(root: str | None) -> Path | None:
    return Path(root).resolve() if root else None


def _project(root: str | None, *, or_else: str = "") -> Path:
    """The project: ``--root``, else the one the command runs in. *or_else*
    is said after the error when it runs in none."""
    from nr_workbench.project.layout import ProjectLayout, ProjectNotFoundError

    try:
        layout = (
            ProjectLayout(root=Path(root).resolve())
            if root
            else ProjectLayout.discover()
        )
    except ProjectNotFoundError as exc:
        raise click.ClickException(f"{exc}{or_else}") from exc
    return layout.root


def project_folder(root: str | None, ipts: str) -> Path:
    """The project a pull of the experiment *ipts* writes into, made or not.

    It is ``--root``, else the project the command runs in, else a folder
    named for the experiment, ``IPTS-34347``, in the working directory. A
    project there already must be the experiment's own.

    Raises:
        click.ClickException: The project there is another experiment's.
    """
    from nr_workbench.project.config import CONFIG_FILENAME
    from nr_workbench.project.experiment_schema import normalize_ipts
    from nr_workbench.project.layout import ProjectNotFoundError, find_project_root

    if root:
        project = Path(root).resolve()
    else:
        try:
            project = find_project_root()
        except ProjectNotFoundError:
            project = (Path.cwd() / ipts).resolve()
    if (project / CONFIG_FILENAME).is_file():
        held = _ipts(project)
        if normalize_ipts(held) != ipts:
            raise click.ClickException(
                f"{project} is the project of {held}, not of {ipts}: nothing was "
                f"pulled. Outside a project, --ipts {ipts} makes its own."
            )
    return project


def _project_of(root: str | None, ipts: str, *, dry_run: bool) -> Path:
    """The project ``pull --ipts`` writes into (:func:`project_folder`),
    made when it is not one yet: as ``nrw init --ipts`` makes it, once the
    experiment is found on Tiled with the person's login, so a mistyped
    number makes no folder.

    Raises:
        click.ClickException: *ipts* is not an IPTS; the project is another
            experiment's; the experiment is not on Tiled; or the project is
            still to make in a dry run, which writes nothing.
    """
    from nr_workbench.project.config import CONFIG_FILENAME
    from nr_workbench.project.experiment_schema import normalize_ipts
    from nr_workbench.tiled.server import connect, experiment_node

    named = normalize_ipts(ipts)
    if named is None:
        raise click.ClickException(
            f"--ipts {ipts} is not an IPTS: write it as IPTS-34347, or 34347."
        )
    project = project_folder(root, named)
    if (project / CONFIG_FILENAME).is_file():
        return project
    if dry_run:
        raise click.ClickException(
            f"{project} is not a project yet, and --dry-run writes nothing: pull "
            "without --dry-run, which makes it."
        )
    # Asked as the pull will ask once the project is made: of the same server,
    # with the same key or login.
    with _asking(project, to_make=True) as (chosen, _):
        path = chosen.experiment_path(named)
        if experiment_node(connect(project, to_make=True), path) is None:
            raise click.ClickException(
                f"{path} is not on {chosen.url}, or "
                f"not shared with this login: {project} was not made."
            )
    from nr_workbench.commands.init_cmd import run_init

    try:
        run_init(path=str(project), ipts=named)
    except OSError as exc:
        raise click.ClickException(
            f"{project} could not be made: {exc}. Nothing was pulled."
        ) from exc
    click.echo()
    return project


def _from_here(path: Path) -> str:
    """*path* as it is typed from the working directory."""
    here = Path.cwd().resolve()
    return str(path.relative_to(here)) if path.is_relative_to(here) else str(path)


def _ipts(project: Path) -> str:
    from nr_workbench.project.config import ProjectConfigError, load_config

    try:
        ipts = load_config(project).ipts
    except ProjectConfigError as exc:
        raise click.ClickException(str(exc)) from exc
    if not ipts:
        raise click.ClickException(
            "nrw.toml names no IPTS: set it first, as `nrw experiment settings "
            "--ipts IPTS-34347 --write` does."
        )
    return ipts


def _catalog(project: Path) -> Any:
    from nr_workbench.experiment.store import CatalogError, ParquetCatalogStore

    try:
        return ParquetCatalogStore.for_project(project).load()
    except CatalogError as exc:
        raise click.ClickException(str(exc)) from exc


@contextmanager
def _asking(start: Path | None, *, to_make: bool = False) -> Iterator[tuple[Any, Any]]:
    """The person's server and the client's parts, with every failure of the
    client said as a command's error. *to_make* is
    :func:`nr_workbench.tiled.server.server`'s."""
    from nr_workbench.tiled.server import TiledSyncError, library, server, talking

    try:
        chosen = server(start, to_make=to_make)
        tiled = library()
        with talking(chosen.url, tiled):
            yield chosen, tiled
    except TiledSyncError as exc:
        raise click.ClickException(str(exc)) from exc


def run_login(*, root: str | None = None) -> None:
    """Log in to the person's server, through Globus, as the client does."""
    from nr_workbench.tiled.server import connect, whoami

    start = _start(root)
    with _asking(start) as (chosen, _):
        if chosen.key is not None:
            raise click.ClickException(
                f"TILED_API_KEY, set in {chosen.key_source}, is sent to "
                f"{chosen.url} instead of a login: remove it to log in."
            )
        who = whoami(connect(start, login=True))
    click.echo(
        f"Logged in to {chosen.url} as {who}. The Tiled client keeps the login, "
        "and renews it; `nrw tiled logout` ends it."
    )


def run_logout(*, root: str | None = None) -> None:
    """End the login the client keeps for the person's server."""
    from nr_workbench.tiled.server import logout

    start = _start(root)
    with _asking(start):
        said = logout(start)
    click.echo(said)


def status(project: Path) -> dict[str, Any]:
    """What the person's server holds for this project's experiment.

    Raises:
        TiledSyncError: Not logged in, or the client failed (said as nrw's
            only inside :func:`_asking`).
    """
    from nr_workbench.tiled.context import (
        facility_runs,
        plan_experiment,
        plan_push,
        read_remote,
        records_of,
    )
    from nr_workbench.tiled.data import reduced_by_run
    from nr_workbench.tiled.server import (
        connect,
        experiment_node,
        server,
        tags_of,
        whoami,
    )

    ipts = _ipts(project)
    catalog = _catalog(project)
    chosen = server(project)
    client = connect(project)
    path = chosen.experiment_path(ipts)
    node = experiment_node(client, path)
    remote = read_remote(node, path=path) if node is not None else None
    reduced = reduced_by_run(node) if node is not None else {}
    planned = (
        plan_push(
            records_of(
                catalog,
                ipts=ipts,
                node=path,
                reduced=reduced,
                runs_there=facility_runs(remote),
            ),
            remote,
        )
        if remote is not None
        else []
    )
    context_plan = plan_experiment(catalog, remote) if remote is not None else None
    shown = _shown_in(path)
    by_action, alone = _compared(planned, remote)
    records = {action: [shown(n) for n in names] for action, names in by_action.items()}
    only_on_tiled = [shown(name) for name in alone]
    found = (
        [
            {**state, "name": shown(state["name"])}
            for state in _sync_states(
                project, chosen.address(ipts), catalog, remote, node
            )
        ]
        if remote is not None and remote.node is not None
        else []
    )
    return {
        "server": chosen.url,
        "server_set_in": chosen.source,
        "login": (
            f"TILED_API_KEY, set in {chosen.key_source}"
            if chosen.key is not None
            else "the login the Tiled client keeps"
        ),
        "who": whoami(client),
        "ipts": ipts,
        "experiment": path,
        "experiments_set_in": chosen.experiments_source,
        # What a collaborator pastes to join it: `nrw join <address>`.
        "address": chosen.address(ipts),
        "experiment_found": node is not None,
        "tags": tags_of(node) if node is not None else [],
        "context_found": remote is not None and remote.node is not None,
        # Each of this project's records against Tiled's copy.
        "records": records,
        "only_on_tiled": only_on_tiled,
        # Each record not the same on both sides, and which side changed it
        # since both last agreed (nr_workbench.tiled.sync).
        "sync": found,
        "others": list(remote.others) if remote is not None else [],
        # The experiment's own context against Tiled's copy, in context/'s
        # own metadata.
        "experiment_context": (
            {
                "state": context_plan.action,
                "changed": list(context_plan.changed),
            }
            if context_plan is not None
            else None
        ),
        # The fits there against this project's: what a push writes, and
        # what a pull would bring.
        "analysis": (
            _analysis_status(node, project, ipts=ipts, path=path, reduced=reduced)
            if node is not None
            else None
        ),
        # The reduced files there against the data folder: what a pull copies.
        "data": _data_status(node, project) if node is not None else None,
    }


def _sync_states(
    project: Path, address: str, catalog: Any, remote: Any, experiment: Any
) -> list[dict[str, Any]]:
    """Each record, and each fit, not the same here and on Tiled: its state
    against what both last agreed, and the fields each side changed."""
    from nr_workbench.tiled.analysis import ANALYSIS_TREE
    from nr_workbench.tiled.context import CONTEXT, read_remote
    from nr_workbench.tiled.fit_sync import base_of, fit_states, held_back
    from nr_workbench.tiled.sync import SAME, SyncBase, states

    base = SyncBase(project, f"{address}/{CONTEXT}")
    fits_base = base_of(project, address)
    fits = fit_states(project, read_remote(experiment, ANALYSIS_TREE), fits_base.load())
    held = set(held_back(fits, fits_base))
    found = states(catalog, remote, base.load(), base.revs()) + fits
    return [
        {
            "name": state.name,
            "state": state.state,
            "changed_here": list(state.changed_here),
            "changed_tiled": list(state.changed_tiled),
            "conflicts": list(state.conflicts),
            # Whether both sides had agreed on it before: without, a
            # difference says nothing of which side made it.
            "agreed": state.base is not None,
            # A fit only Tiled holds, which a sync leaves for a pull.
            "alone": _alone(state),
            # A fit starred before this checkout began to sync: kept back.
            "held": state.name in held,
        }
        for state in found
        if state.state != SAME
    ]


def _shown_in(path: str) -> Callable[[str], str]:
    """How a record's path, such as ``runs/234277-steady``, is named on Tiled
    in the experiment whose node is *path*."""
    from nr_workbench.tiled.context import CONTEXT_TREE
    from nr_workbench.tiled.schema import schema_set_for

    schema_set = schema_set_for(path)
    return lambda name: CONTEXT_TREE.shown(name, schema_set)


def _compared(
    planned: list[Any], remote: Any
) -> tuple[dict[str, list[str]], list[str]]:
    """This project's records against Tiled's copy, by what a push does with
    each, and the records Tiled alone holds."""
    ours = {(p.record.container, p.record.key) for p in planned}
    theirs = remote.records if remote is not None else {}
    by_action = {
        action: sorted(p.record.path for p in planned if p.action == action)
        for action in ("same", "replace", "create")
    }
    alone = sorted(f"{c}/{k}" for c, k in theirs if (c, k) not in ours)
    return by_action, alone


def _analysis_status(
    experiment: Any,
    project: Path,
    *,
    ipts: str,
    path: str,
    reduced: dict[int, dict[str, str]],
) -> dict[str, Any]:
    """``analysis/`` on Tiled against this project's fits; *path* is the
    experiment's node."""
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.provenance.index import FitIndex
    from nr_workbench.tiled.analysis import ANALYSIS_TREE, fit_records, label_of
    from nr_workbench.tiled.context import plan_push, read_remote
    from nr_workbench.tiled.pull import fits_of

    remote = read_remote(experiment, ANALYSIS_TREE)
    fits, left = fit_records(project, remote, ipts=ipts, node=path, reduced=reduced)
    records, only_on_tiled = _compared(plan_push(fits, remote, ANALYSIS_TREE), remote)
    index = FitIndex(ProjectLayout(root=project).index_file)
    known = {str(entry.get("fit_id")) for entry in index.fits()}
    return {
        "found": remote.node is not None,
        "records": records,
        "only_on_tiled": only_on_tiled,
        "left": [{"fit_id": fit.fit_id, "why": fit.why} for fit in left],
        "fits": [
            {
                "fit_id": fit_id,
                "sample": sample,
                "model": there.get("model"),
                "method": there.get("method"),
                "chisq": there.get("chisq"),
                "curation": label_of(dict(there)),
                "here": fit_id in known,
            }
            for sample, fit_id, there in fits_of(remote)
        ],
    }


def _data_status(experiment: Any, project: Path) -> dict[str, Any]:
    """The reduced files in *experiment* on Tiled against the data folder
    nrw.toml names: what `nrw tiled pull --data` would copy into it."""
    from nr_workbench.tiled.data import plan_pull, reduced_files, run_of

    folder = _folder_of(project)
    found = reduced_files(experiment)
    missing, held = plan_pull(found.files, folder) if found is not None else ([], 0)
    return {
        "on_tiled": found is not None,
        "folder": str(folder) if folder is not None else None,
        "files": len(missing) + held,
        "held": held,
        "missing": [item.name for item in missing],
        "missing_runs": sorted({run_of(item.name) for item in missing}),
    }


def run_status(*, root: str | None = None, as_json: bool = False) -> None:
    """Print :func:`status`."""
    project = _project(root)
    with _asking(project):
        found = status(project)
    if as_json:
        click.echo(json.dumps(found, indent=2))
        return
    click.echo(f"Tiled       {found['server']}  ({found['server_set_in']})")
    click.echo(f"login       {found['login']}: {found['who']}")
    if not found["experiment_found"]:
        click.secho(
            f"{found['ipts']:<11} {found['experiment']} is not there, or not "
            "shared with this login: the experiment may not be on Tiled yet.",
            fg="yellow",
        )
        return
    tags = ", ".join(found["tags"]) or "none"
    click.echo(f"{found['ipts']:<11} {found['experiment']}, tagged {tags}")
    _echo_context(found)
    _echo_analysis(found["analysis"])
    _echo_data(found["data"])
    click.echo(f"invite      nrw join {found['address']}")


def _echo_context(found: dict[str, Any]) -> None:
    """``context/`` on Tiled against this project's catalog, for a person."""
    if not found["context_found"]:
        click.echo("context/    not made yet: `nrw tiled push` makes it")
        return
    records = found["records"]
    click.echo(
        f"context/    {len(records['same'])} record(s) as this project has them, "
        f"{len(records['replace'])} different, {len(records['create'])} not "
        f"there yet, {len(found['only_on_tiled'])} on Tiled alone"
    )
    context = found["experiment_context"]
    shown = {
        "same": "as this project has it",
        "replace": f"different: {', '.join(context['changed'])}" if context else "",
        "create": "not there yet",
    }
    if context and context["state"] in shown:
        click.echo(f"            the experiment's context {shown[context['state']]}")
    for state in found["sync"]:
        if state["alone"]:
            click.echo(
                f"  + {state['name']}  (on Tiled alone: `nrw tiled pull --fits` "
                "rebuilds it)"
            )
            continue
        if state["held"]:
            click.echo(_HELD.format(name=state["name"]))
            continue
        _echo_state(
            state["name"],
            state["state"],
            state["conflicts"]
            or list(dict.fromkeys(state["changed_here"] + state["changed_tiled"])),
            _conflict_said(
                state["state"],
                state["agreed"],
                bool(state["changed_here"] or state["changed_tiled"]),
            ),
        )
    if found["others"]:
        click.echo(f"  others: {', '.join(found['others'])}  (not nrw's)")


def _echo_analysis(analysis: dict[str, Any]) -> None:
    """``analysis/`` on Tiled against this project's fits, for a person."""
    records = analysis["records"]
    if not analysis["found"]:
        click.echo(
            "analysis/   not made yet: `nrw tiled push` makes it once a fit is "
            "starred or final"
        )
    else:
        click.echo(
            f"analysis/   {len(records['same'])} fit(s) as this project has them, "
            f"{len(records['replace'])} different, {len(records['create'])} not "
            f"there yet, {len(analysis['only_on_tiled'])} on Tiled alone"
        )
    for path in records["replace"]:
        click.echo(f"  ~ {path}")
    for path in records["create"]:
        click.echo(f"  + {path}")
    for fit in analysis["left"]:
        click.echo(f"  left: {fit['fit_id']}, {fit['why']}")
    alone = set(analysis["only_on_tiled"])
    for fit in analysis["fits"]:
        path = f"{fit['sample']}/{fit['fit_id']}"
        if path in alone:
            where = (
                "here" if fit["here"] else "not here; `nrw tiled pull --fits` brings it"
            )
            click.echo(
                f"  = {path}  {fit['curation']}, {fit['method']}, chisq "
                f"{fit['chisq']}: {where}"
            )


def _echo_data(data: dict[str, Any]) -> None:
    """The reduced files on Tiled against the data folder, for a person."""
    if not data["on_tiled"]:
        click.echo("data        no reduced files on Tiled for this experiment yet")
        return
    files, missing, folder = data["files"], data["missing"], data["folder"]
    if folder is None:
        click.echo(
            f"data        {files} reduced file(s) on Tiled, and the data folder "
            "cannot be worked out from nrw.toml: `nrw tiled pull --data --into "
            "DIR` copies them"
        )
        return
    if not missing:
        click.echo(f"data        all {files} reduced file(s) on Tiled are in {folder}")
        return
    click.echo(
        f"data        {len(missing)} of the {files} reduced file(s) on Tiled are "
        f"not in {folder}: `nrw tiled pull --data` copies them"
    )
    click.echo(f"            from {_runs(data['missing_runs'])}")


def _runs(runs: list[int]) -> str:
    """Runs as a person reads them: each of a few, or the first and the last."""
    if len(runs) == 1:
        return f"run {runs[0]}"
    if len(runs) <= 6:
        return "runs " + ", ".join(str(run) for run in runs)
    return f"{len(runs)} runs, {runs[0]} to {runs[-1]} (`--json` lists each file)"


def run_push(
    *,
    root: str | None = None,
    only: str | None = None,
    dry_run: bool = False,
    overwrite: bool = False,
    yes: bool = False,
) -> None:
    """Write this project's catalog to ``context/``, and its starred and final
    fits to ``analysis/``, in its experiment's node on Tiled.

    Each record that differs is written over Tiled's copy, keeping the fields
    other programs keep on it; one that matches is left alone. One whose copy
    on Tiled changed since the two sides last agreed, or that differs when
    nothing says they agreed (:func:`~nr_workbench.tiled.sync.changed_on_tiled`),
    is held back and named, for ``nrw tiled sync``; ``--overwrite`` writes it
    too. Each is looked at again as it is written: one changed on Tiled while
    the person was asked is held back as well. One confirmation covers both
    trees. On the facility's node, a measurement's segment count is written
    into the facility's record of each of its runs
    (:func:`~nr_workbench.tiled.context.plan_segments`). ``--only`` narrows
    the push to one; ``--dry-run`` says what would be written, and writes
    nothing.
    """
    from nr_workbench.experiment.changelog import EXPERIMENT_RECORD
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.provenance.index import FitIndex
    from nr_workbench.tiled.analysis import ANALYSIS, ANALYSIS_TREE, fit_records
    from nr_workbench.tiled.context import (
        CONTEXT,
        ExperimentPlan,
        facility_runs,
        plan_experiment,
        plan_push,
        plan_segments,
        push,
        read_remote,
        records_of,
    )
    from nr_workbench.tiled.data import reduced_by_run
    from nr_workbench.tiled.fit_sync import base_of, fit_name, fit_states
    from nr_workbench.tiled.server import (
        TiledSyncError,
        connect,
        experiment_node,
        identity,
    )
    from nr_workbench.tiled.sync import SyncBase, changed_on_tiled, states

    project = _project(root)
    ipts = _ipts(project)
    catalog = _catalog(project) if only != "fits" else None
    with_catalog = catalog is not None and bool(
        catalog.runs or catalog.samples or catalog.experiment.rev
    )
    with_fits = only != "context" and bool(
        FitIndex(ProjectLayout(root=project).index_file).fits()
    )
    if not with_catalog and not with_fits:
        click.echo(
            "The catalog holds no records, and no fit is recorded: nothing to push."
        )
        return
    with _asking(project) as (chosen, _):
        path = chosen.experiment_path(ipts)
        client = connect(project)
        experiment = experiment_node(client, path)
        if experiment is None:
            raise TiledSyncError(
                f"{path} is not on {chosen.url}, or "
                "not shared with this login: nothing was pushed."
            )
        place = chosen.address(ipts)
        reduced = reduced_by_run(experiment)
        pushed_as = identity(client)
        remote = remote_fits = context_plan = None
        planned: list[Any] = []
        planned_fits: list[Any] = []
        segments_plan: list[Any] = []
        held: list[Any] = []
        held_fits: list[Any] = []
        if with_catalog:
            remote = read_remote(experiment, path=path)
            planned = plan_push(
                records_of(
                    catalog,
                    ipts=ipts,
                    node=path,
                    reduced=reduced,
                    runs_there=facility_runs(remote),
                ),
                remote,
            )
            context_plan = plan_experiment(catalog, remote)
            if not overwrite:
                base = SyncBase(project, f"{place}/{CONTEXT}")
                changed = {
                    state.name: state
                    for state in changed_on_tiled(
                        states(catalog, remote, base.load(), base.revs())
                    )
                }
                planned, held = _held_back(planned, changed, lambda r: r.path)
                if context_plan.writes and EXPERIMENT_RECORD in changed:
                    held.insert(0, changed[EXPERIMENT_RECORD])
                    context_plan = ExperimentPlan("none")
            segments_plan = plan_segments(catalog, remote)
            _echo_context_push(
                f"{place}/{CONTEXT}", planned, context_plan, _shown_in(path), held
            )
            for item in segments_plan:
                click.echo(
                    f"  ~ {CONTEXT}/runs/{item.key}  (the facility's record: "
                    f"measurement.segments {item.was} -> {item.segments})"
                )
        if with_fits:
            if not dry_run:
                # What changed since the log last said, logged first, so each
                # record carries a complete history.
                from nr_workbench.commands.provenance_cmd import notice_changes

                notice_changes(
                    ProjectLayout(root=project),
                    FitIndex(ProjectLayout(root=project).index_file),
                )
            remote_fits = read_remote(experiment, ANALYSIS_TREE)
            fits, left = fit_records(
                project,
                remote_fits,
                ipts=ipts,
                node=path,
                reduced=reduced,
                pushed_as=pushed_as,
            )
            planned_fits = plan_push(fits, remote_fits, ANALYSIS_TREE)
            if not overwrite:
                found = fit_states(project, remote_fits, base_of(project, place).load())
                changed = {state.name: state for state in changed_on_tiled(found)}
                planned_fits, held_fits = _held_back(
                    planned_fits, changed, lambda r: fit_name(r.key)
                )
            if planned_fits or left or held_fits:
                _echo_fits_push(f"{place}/{ANALYSIS}", planned_fits, left, held_fits)
            else:
                click.echo(
                    f"{place}/{ANALYSIS}: no fit is starred or final, so none is pushed"
                )
        writes_context = context_plan is not None and bool(
            _changes(planned) or context_plan.writes or segments_plan
        )
        writes_fits = bool(_changes(planned_fits))
        held_back = len(held) + len(held_fits)
        if not writes_context and not writes_fits:
            alike = ["this catalog"] if with_catalog else []
            if planned_fits:
                alike.append("these fits")
            if alike and not held_back:
                click.echo(f"Tiled already holds {' and '.join(alike)}.")
            if not dry_run and remote is not None and catalog is not None:
                _agreed(project, f"{place}/{CONTEXT}", catalog, remote)
            _say_held_back(held_back)
            return
        if dry_run:
            click.echo("Nothing written (--dry-run).")
            _say_held_back(held_back)
            return
        if not yes:
            click.confirm(
                "Write these over Tiled's copy, for everyone on the experiment?",
                abort=True,
            )
        if writes_context and context_plan is not None and catalog is not None:
            held_back += _push_context(
                project,
                experiment,
                remote,
                planned,
                context_plan,
                catalog,
                ipts=ipts,
                path=path,
                url=chosen.url,
                pushed_as=pushed_as,
                where=f"{place}/{CONTEXT}",
                overwrite=overwrite,
            )
        elif remote is not None and catalog is not None:
            # Only fits to write: the catalog's records were compared all the
            # same.
            _agreed(project, f"{place}/{CONTEXT}", catalog, remote)
        if writes_fits:
            written = push(
                experiment,
                remote_fits,
                planned_fits,
                ipts=ipts,
                path=path,
                url=chosen.url,
                tree=ANALYSIS_TREE,
                unless_moved=not overwrite,
            )
            from nr_workbench.provenance.changes import log_pushed

            log_pushed(
                FitIndex(ProjectLayout(root=project).index_file),
                written,
                f"{place}/{ANALYSIS}",
            )
            click.echo(f"Pushed {len(written)} fit(s) to {ANALYSIS}/.")
            moved = _moved(planned_fits, written, lambda r: r.path)
            _echo_moved(moved)
            held_back += len(moved)
            _keep_fits_agreed(project, place, experiment)
    _say_held_back(held_back)


def _held_back(
    planned: list[Any], changed: Mapping[str, Any], name_of: Callable[[Any], str]
) -> tuple[list[Any], list[Any]]:
    """*planned* without each record it would write over a copy on Tiled in
    *changed* (states by name, :func:`~nr_workbench.tiled.sync.changed_on_tiled`),
    each record named by *name_of*; and the states of those left out."""
    kept, held = [], []
    for item in planned:
        state = changed.get(name_of(item.record))
        if state is not None and item.action != "same":
            held.append(state)
        else:
            kept.append(item)
    return kept, held


def _moved(
    planned: list[Any], written: list[Any], name_of: Callable[[Any], str]
) -> list[str]:
    """The name, by *name_of*, of each record of *planned* a push meant to
    write and left: its copy on Tiled changed after it was read."""
    wrote = {name_of(item.record) for item in written}
    return [
        name_of(item.record)
        for item in _changes(planned)
        if name_of(item.record) not in wrote
    ]


def _echo_moved(names: list[str]) -> None:
    """Each record a push left because it changed on Tiled after it was
    read (:func:`_moved`)."""
    for name in names:
        click.echo(
            f"  ! {name}  (changed on Tiled while you were asked: left as Tiled has it)"
        )


def _say_held_back(count: int) -> None:
    """What to do about the records a push held back, when it held any."""
    if count:
        click.echo(
            f"Held back {count} record(s) changed on Tiled, marked above: `nrw "
            "tiled sync` takes Tiled's changes and keeps yours; `nrw tiled push "
            "--overwrite` writes yours over them."
        )


def run_history(
    *, record: str, diff: str | None = None, root: str | None = None
) -> None:
    """Say each version of a record on Tiled: who pushed it, when, when Tiled
    replaced it, and what changed from the version before.

    Args:
        record: A fit id, or its end (the hash) or its start; or a catalog
            record: ``experiment``, ``samples/<id>`` or ``runs/<run>-<kind>``.
        diff: For a fit, a carried file whose text differences to print as
            well; for a catalog record, a field.
        root: Project root.
    """
    from nr_workbench.tiled.analysis import ANALYSIS, FILES
    from nr_workbench.tiled.context import CONTEXT
    from nr_workbench.tiled.history import (
        RecordNotOnTiled,
        changed_parts,
        field_diff,
        file_diff,
        find_record,
        is_record,
        pairs,
        signature,
        versions,
    )
    from nr_workbench.tiled.server import TiledSyncError, connect, experiment_node

    catalogued = is_record(record)
    if diff is not None and not catalogued and diff not in FILES:
        raise click.ClickException(
            f"--diff takes a file a record carries: {', '.join(FILES)}."
        )
    project = _project(root)
    ipts = _ipts(project)
    with _asking(project) as (chosen, _):
        path = chosen.experiment_path(ipts)
        experiment = experiment_node(connect(project), path)
        if experiment is None:
            raise TiledSyncError(
                f"{path} is not on {chosen.url}, or not shared with this login."
            )
        if catalogued:
            where = f"{chosen.address(ipts)}/{CONTEXT}"
            try:
                node, part = find_record(experiment, record, where, path=path)
            except RecordNotOnTiled as exc:
                raise click.ClickException(str(exc)) from exc
            found = versions(node, part)
            named = _shown_in(path)(record)
            title = f"{where}, its {record}" if part else f"{where}/{named}"
        else:
            where = f"{chosen.address(ipts)}/{ANALYSIS}"
            sample, fit_id, node = _fit_on_tiled(experiment, record, where)
            found = versions(node)
            title = f"{where}/{sample}/{fit_id}"

    click.echo(f"{title}: {len(found)} version(s), newest first")
    for version, before in pairs(found):
        click.echo()
        click.echo(
            f"  version {version.number}" + (" (now)" if version.current else "")
        )
        click.echo(f"    {signature(version.record)}")
        if version.replaced_at:
            click.echo(f"    replaced {version.replaced_at}")
        if before is None:
            click.echo("    the first version on Tiled")
        else:
            parts = changed_parts(before.record, version.record)
            click.echo(
                "    changed: "
                + (", ".join(parts) if parts else "nothing but who pushed it and when")
            )
    if diff is None:
        return
    differences = field_diff if catalogued else file_diff
    shown = False
    for version, before in pairs(found):
        lines = differences(before, version, diff) if before is not None else []
        if lines:
            click.echo()
            click.echo("".join(lines).rstrip("\n"))
            shown = True
    if not shown:
        click.echo()
        click.echo(f"{diff} is the same in every version.")


def _agreed(project: Path, where: str, catalog: Any, remote: Any) -> None:
    """Keep as the base each record the two sides hold alike
    (:mod:`nr_workbench.tiled.sync`)."""
    from nr_workbench.tiled.sync import agreed, held, here_revs, states

    _keep_base(
        project,
        where,
        agreed(states(catalog, remote, {})),
        held(catalog, remote),
        here_revs(catalog),
    )


def _keep_fits_agreed(project: Path, place: str, experiment: Any) -> None:
    """Keep as the fits' base each fit the two sides hold alike, saying so
    when it cannot be kept."""
    from nr_workbench.tiled.analysis import ANALYSIS_TREE
    from nr_workbench.tiled.context import read_remote
    from nr_workbench.tiled.fit_sync import keep_agreed

    try:
        keep_agreed(project, place, read_remote(experiment, ANALYSIS_TREE))
    except OSError as exc:
        click.echo(
            f"What this project's fits and Tiled's hold alike could not be noted "
            f"({exc}); the next push or pull notes it."
        )


def _keep_base(
    project: Path,
    where: str,
    agreed: Mapping[str, Any],
    held: set[str],
    revs: Mapping[str, int],
) -> None:
    """Keep the base, saying so when it cannot be kept: what was pushed or
    pulled is done, and the next push or pull keeps it."""
    from nr_workbench.tiled.sync import SyncBase

    try:
        SyncBase(project, where).record(agreed, held, revs)
    except OSError as exc:
        click.echo(
            f"What this project and Tiled now hold alike could not be noted ({exc}); "
            "the next push or pull notes it."
        )


def _push_context(
    project: Path,
    experiment: Any,
    remote: Any,
    planned: list[Any],
    context_plan: Any,
    catalog: Any,
    *,
    ipts: str,
    path: str,
    url: str,
    pushed_as: str | None,
    where: str,
    overwrite: bool = False,
) -> int:
    """Write the catalog's records that differ to ``context/``, each signed
    with who pushed it, log each one written in the catalog's log, and keep
    each as what both sides now hold.

    Unless *overwrite*, a record, or the experiment's context, whose copy on
    Tiled changed after *remote* was read is left as Tiled has it, and named.
    Returns how many were left.
    """
    from nr_workbench.experiment.changelog import EXPERIMENT_RECORD
    from nr_workbench.tiled.sync import held, here_revs, push_catalog

    written, alike, segments = push_catalog(
        project,
        experiment,
        remote,
        planned,
        context_plan,
        catalog,
        ipts=ipts,
        path=path,
        url=url,
        pushed_as=pushed_as,
        where=where,
        unless_moved=not overwrite,
    )
    _keep_base(project, where, alike, held(catalog, remote), here_revs(catalog))
    shown = _shown_in(path)
    moved = _moved(planned, written, lambda r: shown(r.path))
    wrote_context = context_plan.writes and EXPERIMENT_RECORD in alike
    if context_plan.writes and not wrote_context:
        moved.insert(0, "the experiment's context")
    also = " and the experiment's context" if wrote_context else ""
    click.echo(f"Pushed {len(written)} record(s){also}.")
    if segments:
        click.echo(
            "Wrote the segment count into the facility's record of run(s) "
            + ", ".join(str(item.run) for item in segments)
            + "."
        )
    _echo_moved(moved)
    return len(moved)


def _fit_on_tiled(experiment: Any, fit: str, where: str) -> tuple[str, str, Any]:
    """:func:`nr_workbench.tiled.history.find_fit`, its refusal said as a
    command's error."""
    from nr_workbench.tiled.history import FitNotOnTiled, find_fit

    try:
        return find_fit(experiment, fit, where)
    except FitNotOnTiled as exc:
        raise click.ClickException(str(exc)) from exc


def run_sync(
    *, root: str | None = None, dry_run: bool = False, yes: bool = False
) -> None:
    """Push what changed here only, take what changed on Tiled only, write
    what changed on both sides in different fields with both changes, and
    stop on a conflict (:mod:`nr_workbench.tiled.catalog_sync`).

    What is said after it is what was done, read again from Tiled: a record
    changed there while the person was asked is not pushed, and is said as
    the conflict it now is.
    """
    from nr_workbench.tiled.catalog_sync import (
        CONFLICTS,
        IN_SYNC,
        UPDATES,
        CatalogSync,
        SyncRefused,
    )
    from nr_workbench.tiled.server import server
    from nr_workbench.tiled.sync import BOTH, CONFLICT, SAME, THEIRS, YOURS

    project = _project(root)
    sync = CatalogSync(project, enabled=True, autostart=False)
    with _asking(project):
        try:
            look = sync.look()
        except SyncRefused as exc:
            raise click.ClickException(str(exc)) from exc
        if not look.shared:
            click.echo(
                f"{look.where} is not made yet: Tiled holds no catalog of this "
                "experiment. `nrw tiled push` shares it, for everyone on it."
            )
            return
        click.echo(look.where)
        shown = _shown_in(server(project).experiment_path(_ipts(project)))
        _echo_states(look.found, held=look.held, shown=shown)
        yours = [
            s.name for s in look.found if s.state == YOURS and s.name not in look.held
        ]
        taken = [s for s in look.found if s.state in (THEIRS, BOTH) and not _alone(s)]
        conflicts = [s for s in look.found if s.state == CONFLICT]
        if not yours and not taken:
            click.echo(
                "The catalog and Tiled say the same."
                if all(s.state == SAME for s in look.found)
                else "Nothing to push or take."
            )
            _stop_on(conflicts)
            return
        if dry_run:
            click.echo("Nothing written (--dry-run).")
            _stop_on(conflicts)
            return
        if not yes:
            click.confirm(
                f"Push {len(yours)} record(s) and take {len(taken)} from Tiled?",
                abort=True,
            )
        checked = sync.check(force=True)
        if checked["state"] not in (IN_SYNC, UPDATES, CONFLICTS):
            raise click.ClickException(checked["message"])
        pushed = [n for n in yours if checked["records"].get(n) == SAME]
        try:
            result = sync.pull({})
        except SyncRefused as exc:
            raise click.ClickException(str(exc)) from exc
        after = sync.look()
    click.echo(
        f"Pushed {len(pushed)} record(s); took {len(result['pulled'])} from Tiled"
        + (f", and pushed {len(result['pushed'])} merged" if result["pushed"] else "")
        + "."
    )
    held_back = [shown(n) for n in yours if n not in pushed]
    if held_back:
        click.echo(f"Not pushed, changed on Tiled meanwhile: {', '.join(held_back)}.")
    if result["samples"]:
        from nr_workbench.commands.experiment_cmd import run_apply

        run_apply(
            samples=tuple(result["samples"]),
            write=True,
            root=str(project),
            fail_on_attention=False,
        )
    if result["push_error"]:
        click.secho(
            "What was merged could not be pushed back: "
            f"{result['push_error']} `nrw tiled sync` again pushes it.",
            fg="yellow",
        )
    _stop_on(
        [s for s in after.found if s.state == CONFLICT],
        unpushed=bool(result["push_error"]),
    )


#: How `nrw tiled sync` and `status` mark each record's state.
_MARKS = {
    "yours": ("↑", "changed here"),
    "theirs": ("↓", "changed on Tiled"),
    "both": ("⇅", "changed on both sides, in different fields: merged"),
    "conflict": ("!", "changed on both sides"),
    "deleted": ("-", "deleted here; Tiled keeps it"),
    "gone": ("-", "gone from Tiled; kept here"),
}

#: A fit starred before this checkout began to sync, not on Tiled yet.
_HELD = (
    "  ↑ {name}  (starred before this project synced, kept back: "
    "`nrw tiled push --only fits`, or Share fits on the page, shares it)"
)

#: A conflict that is not two changes: no base says which side changed, or
#: the record here went back (git, a restore) past what both last agreed.
_UNKNOWN = "differs; nothing says which side changed it"
_WENT_BACK = "went back here since both last agreed"


def _alone(state: Any) -> bool:
    """A fit only Tiled holds: rebuilt by ``nrw tiled pull --fits``, never by
    a sync."""
    from nr_workbench.tiled.fit_sync import PREFIX

    return state.here is None and state.name.startswith(PREFIX)


def _echo_states(
    found: list[Any],
    *,
    held: Collection[str] = (),
    shown: Callable[[str], str] = str,
) -> None:
    """Each record not the same on both sides, with what changed where, its
    name *shown* as Tiled names it; a fit in *held* said as kept back."""
    for state in found:
        if _alone(state):
            click.echo(
                f"  + {state.name}  (on Tiled alone: `nrw tiled pull --fits` "
                "rebuilds it)"
            )
        elif state.name in held:
            click.echo(_HELD.format(name=state.name))
        elif state.state in _MARKS:
            _echo_state(
                shown(state.name),
                state.state,
                [*state.conflicts]
                or list(dict.fromkeys((*state.changed_here, *state.changed_tiled))),
                _conflict_said(
                    state.state,
                    state.base is not None,
                    bool(state.changed_here or state.changed_tiled),
                ),
            )


def _conflict_said(state: str, agreed: bool, changed: bool) -> str | None:
    """How a conflict is said, when it is not one field changed on both sides."""
    if state != "conflict":
        return None
    if not agreed:
        return _UNKNOWN
    return None if changed else _WENT_BACK


def _echo_state(
    name: str, state: str, fields: list[str], said: str | None = None
) -> None:
    """One record's state, and the fields that make it so."""
    mark, usual = _MARKS[state]
    said = said or usual
    click.echo(
        f"  {mark} {name}  ({said}" + (f": {', '.join(fields)}" if fields else "") + ")"
    )


def _stop_on(conflicts: list[Any], *, unpushed: bool = False) -> None:
    """End with exit code 1 when a conflict is left, saying how to resolve
    it, or when what was merged is not on Tiled yet."""
    if conflicts:
        click.echo()
        for state in conflicts:
            click.echo(f"  {state.name}:")
            for field in state.conflicts:
                here = (state.here or {}).get(field)
                there = (state.tiled or {}).get(field)
                click.echo(f"    {field}: here {here!r}, on Tiled {there!r}")
        raise click.ClickException(
            f"{len(conflicts)} conflict(s) left as they are. Resolve each on the "
            "Experiment page of `nrw serve` (Tiled panel, Resolve…); or keep this "
            "project's with `nrw tiled push --only context --overwrite`, or "
            "Tiled's with "
            "`nrw tiled pull --context`, for every record at once."
        )
    if unpushed:
        raise click.ClickException(
            "What was merged here is not on Tiled yet: `nrw tiled sync` again "
            "pushes it."
        )


def _changes(planned: list[Any]) -> list[Any]:
    """What a push writes of *planned*: each record that is not the same."""
    return [item for item in planned if item.action != "same"]


def _tally(actions: list[str], held: int = 0) -> str:
    """``2 new, 1 changed, 85 the same``: what a push or a pull does, and how
    many records a push holds back, when it holds any."""
    return (
        f"{actions.count('create')} new, {actions.count('replace')} changed, "
        f"{actions.count('same')} the same"
    ) + (f", {held} held back" if held else "")


def _echo_context_push(
    place: str,
    planned: list[Any],
    context_plan: Any,
    shown: Callable[[str], str],
    held: list[Any] | None = None,
) -> None:
    """What a push writes in ``context/``, for a person, each record's path
    *shown* as Tiled names it; and each record it holds back, by its state
    (:func:`_held_back`)."""
    held = held or []
    click.echo(f"{place}: {_tally([item.action for item in planned], len(held))}")
    if context_plan.writes:
        mark = "+" if context_plan.action == "create" else "~"
        click.echo(
            f"  {mark} the experiment's context: {', '.join(context_plan.changed)}"
        )
    for item in _changes(planned):
        mark = "+" if item.action == "create" else "~"
        click.echo(f"  {mark} {shown(item.record.path)}")
    _echo_states(held, shown=shown)


def _echo_fits_push(
    place: str,
    planned: list[Any],
    left: list[Any],
    held: list[Any] | None = None,
) -> None:
    """What a push writes in ``analysis/``, for a person; and each fit it
    holds back, by its state (:func:`_held_back`)."""
    from nr_workbench.tiled.analysis import label_of

    held = held or []
    click.echo(f"{place}: {_tally([item.action for item in planned], len(held))}")
    for item in _changes(planned):
        label = label_of(dict(item.record.fields))
        if item.action == "create":
            click.echo(f"  + {item.record.path}  ({label})")
        else:
            click.echo(f"  ~ {item.record.path}  ({label}; {', '.join(item.changed)})")
    _echo_states(held)
    for fit in left:
        click.echo(f"  left: {fit.fit_id}, {fit.why}")


def _folder_of(project: Path) -> Path | None:
    """The data folder nrw.toml names, ``None`` when it cannot be worked out."""
    from nr_workbench.experiment.config import experiment_config_for

    return experiment_config_for(project).source.path


#: How a person reads each reduction: by its segment files' ending.
REDUCTION_SAID = {"partial": "_partial.txt", "autoreduction": "_autoreduction.dat"}


def _pull_settings(project: Path) -> Any:
    """``[tiled.pull]`` of the project's nrw.toml."""
    from nr_workbench.project.config import ProjectConfigError, load_config
    from nr_workbench.tiled.data import read_pull_settings

    try:
        return read_pull_settings(load_config(project).raw)
    except ProjectConfigError as exc:
        raise click.ClickException(str(exc)) from exc


def _planned(catalog: Any) -> dict[int, int]:
    """How many segments each measurement has, by its first run, as the
    catalog says."""
    from nr_workbench.experiment.model import SERIES

    return {
        key.run: entry.segments
        for key, entry in catalog.runs.items()
        if key.kind != SERIES and entry.segments
    }


def data_listing(
    project: Path,
    experiment: Any,
    place: str,
    *,
    reduction: str | None = None,
    combined: bool | None = None,
    folder: Path | None = None,
) -> dict[str, Any]:
    """What Tiled holds of the experiment's reduced files, measurement by
    measurement, against the data folder; the manifest refreshed on the way.

    Args:
        project: The project.
        experiment: The experiment's node on Tiled.
        place: Its address.
        reduction: The reduction to list, as a person names it; when ``None``,
            ``[tiled.pull]``'s, and a measurement's files here say which.
        combined: Whether its combined file counts; ``[tiled.pull]``'s when
            ``None``.
        folder: The data folder; the one nrw.toml names when ``None``.
    """
    from nr_workbench.tiled.manifest import refresh, summary

    settings = _pull_settings(project)
    insist = reduction is not None
    reduction = reduction or settings.reduction
    combined = settings.combined if combined is None else combined
    folder = folder if folder is not None else _folder_of(project)
    planned = _planned(_catalog(project))
    manifest = refresh(
        project,
        experiment,
        place,
        folder=folder,
        planned=planned,
        wanted=reduction,
        combined=combined,
    )
    return {
        "place": place,
        "tree": manifest.tree,
        "folder": str(folder) if folder is not None else None,
        "reduction": reduction,
        "combined": combined,
        "measurements": [
            summary(
                m,
                folder,
                planned=planned.get(m.run),
                wanted=reduction,
                insist=insist,
                combined=combined,
            )
            for m in manifest.measurements().values()
        ],
    }


def run_data(
    *,
    root: str | None = None,
    reduction: str | None = None,
    combined: bool | None = None,
    as_json: bool = False,
) -> None:
    """List what Tiled holds of the experiment's reduced files, measurement by
    measurement, and the state of each against the data folder."""
    from nr_workbench.tiled.server import connect, experiment_node

    project = _project(root)
    ipts = _ipts(project)
    with _asking(project) as (chosen, _):
        path = chosen.experiment_path(ipts)
        experiment = experiment_node(connect(project), path)
        if experiment is None:
            raise click.ClickException(
                f"{path} is not on {chosen.url}, or not shared with this login."
            )
        found = data_listing(
            project,
            experiment,
            chosen.address(ipts),
            reduction=reduction,
            combined=combined,
        )
    if as_json:
        click.echo(json.dumps(found, indent=2))
        return
    _echo_listing(found, path)


def _echo_listing(found: dict[str, Any], path: str) -> None:
    """:func:`data_listing`, for a person."""
    from nr_workbench.tiled.data import AUTOREDUCTION, REDUCED

    if found["tree"] is None:
        click.echo(
            f"Neither {path}/{REDUCED} nor {path}/{AUTOREDUCTION} is on Tiled, or "
            "shared with this login: no reduced file to list."
        )
        return
    measurements, folder = found["measurements"], found["folder"]
    against = (
        f"against {folder}"
        if folder is not None
        else "and the data folder cannot be worked out from nrw.toml"
    )
    click.echo(f"{path}/{found['tree']}: {len(measurements)} measurement(s), {against}")
    for m in measurements:
        click.echo("  " + _listed(m, combined=found["combined"]))
    if any(m["state"] != "here" for m in measurements):
        click.echo(
            "`nrw tiled pull --data --run RUN` pulls a measurement; `--json` lists "
            "each file."
        )


def _listed(m: dict[str, Any], *, combined: bool) -> str:
    """One measurement's line."""
    numbers = [int(n) for n in m["segments"]]
    count = len(numbers)
    if m["planned"]:
        segments = f"{count} of {m['planned']} segment(s)"
    else:
        segments = f"{count} segment(s)"
    said = [
        f"{m['run']:<8}",
        f"{REDUCTION_SAID[m['reduction']]:<18}",
        f"{segments:<18}",
    ]
    notes = [m["state"]]
    if m["incomplete"]:
        notes.append(
            "Tiled has segment(s) " + ", ".join(map(str, numbers)) + " so far"
            if numbers
            else "Tiled has no segment yet"
        )
    held = m["combined"]
    if combined and held is not None:
        notes.append(
            f"combined {held['state']}" + (", possibly stale" if held["stale"] else "")
        )
    for other in m["others"]:
        here = " (here too)" if other in m["others_here"] else ""
        notes.append(f"also {REDUCTION_SAID[other]}{here}")
    return " ".join(said) + "; ".join(notes)


def _pull_folder(project: Path, into: str | None) -> tuple[Path | None, str]:
    """The folder ``pull --data`` copies into, checked before anything is
    pulled: a pull of the catalog and the fits with it must not stop halfway.

    Returns:
        The folder and ``""``; or ``None`` and why there is none to copy
        into, with what to do about it.
    """
    from nr_workbench.experiment.config import experiment_config_for
    from nr_workbench.project.config import DEFAULT_EXPERIMENT_LOCATION
    from nr_workbench.tiled.data import writable

    if into:
        folder = Path(into).resolve()
        fix = "create it, or give --into another folder"
    else:
        source = experiment_config_for(project).source
        if source.path is None:
            return None, (
                "The data folder cannot be worked out from nrw.toml: give --into "
                "DIR, or set [experiment.source] location."
            )
        folder = source.path
        if source.location == DEFAULT_EXPERIMENT_LOCATION and not folder.exists():
            fix = "`nrw init` creates it"
        else:
            fix = (
                "point the data folder at one that is, with `nrw experiment "
                "settings --location DIR --write`, or pull into one with --into DIR"
            )
    if not writable(folder):
        return None, f"{folder} is not a folder nrw can write: {fix}."
    return folder, ""


def run_pull(
    *,
    root: str | None = None,
    ipts: str | None = None,
    context: bool = False,
    data: bool = False,
    fits: bool = False,
    runs: tuple[int, ...] = (),
    reduction: str | None = None,
    combined: bool | None = None,
    replace_rebuilt: bool = False,
    into: str | None = None,
    dry_run: bool = False,
    yes: bool = False,
) -> None:
    """Bring back from Tiled what a colleague needs: the catalog, the reduced
    files, and the fits, in that order.

    ``--context`` writes Tiled's records into the catalog, Tiled's copy
    winning, after one confirmation. ``--data`` copies each reduced file the
    data folder lacks, and replaces each it holds of an earlier reduction
    (:func:`_carry_out`); with ``--run``, those of each measurement a run
    named is of, of one reduction (:func:`_pull_measurements`); with
    ``--replace-rebuilt``, a file rebuilt from the monitor is moved to
    ``.rebuilt/`` and Tiled's copied in. ``--fits`` rebuilds each fit as it was recorded
    (:func:`nr_workbench.tiled.pull.pull_fits`). With none of the three, all
    three. After ``--context`` or ``--data``, the catalog is applied to
    ``samples/``, as ``nrw experiment apply --write`` applies it. Nothing is
    written on Tiled.

    Reduced files that cannot be copied, because Tiled has none or the data
    folder is not one nrw can write, stop a pull that names ``--data``; one
    that does not name it says so, and pulls the rest.

    ``--ipts`` names the experiment, and makes its project when there is none
    (:func:`_project_of`); without it, the experiment is the project's.
    """
    from nr_workbench.tiled.server import connect, experiment_node

    asked_for_data = data
    if replace_rebuilt and (context or fits) and not data:
        raise click.UsageError("--replace-rebuilt replaces reduced files: give --data.")
    if (reduction is not None or combined is not None) and not runs:
        raise click.UsageError(
            "--reduction and --combined choose what --run pulls of a measurement: "
            "give --run."
        )
    if not (context or data or fits):
        context = data = fits = True
    if ipts is None:
        project = _project(root, or_else=OR_GIVE_IPTS)
        elsewhere = False
    else:
        project = _project_of(root, ipts, dry_run=dry_run)
        elsewhere = not Path.cwd().resolve().is_relative_to(project)
    ipts = _ipts(project)
    folder, no_folder = _pull_folder(project, into) if data else (None, "")
    if no_folder and asked_for_data:
        raise click.ClickException(f"{no_folder} Nothing was pulled.")
    with _asking(project) as (chosen, _):
        path = chosen.experiment_path(ipts)
        experiment = experiment_node(connect(project, data_sources=data), path)
        place = chosen.address(ipts)
        if (context or fits) and experiment is None:
            raise click.ClickException(
                f"{path} is not on {chosen.url}, or "
                "not shared with this login: nothing was pulled."
            )
        if context:
            _pull_context(
                project, experiment, place, path=path, dry_run=dry_run, yes=yes
            )
        if no_folder:
            click.echo(f"No reduced file is copied. {no_folder}")
        elif data and runs:
            _pull_measurements(
                project,
                experiment,
                folder,
                path,
                place,
                runs=runs,
                reduction=reduction,
                combined=combined,
                replace_rebuilt=replace_rebuilt,
                dry_run=dry_run,
                yes=yes,
            )
        elif data:
            _pull_data(
                project,
                experiment,
                folder,
                path,
                place,
                replace_rebuilt=replace_rebuilt,
                dry_run=dry_run,
                required=asked_for_data,
            )
        if fits:
            _pull_fits(
                project, experiment, place, dry_run=dry_run, applying=context or data
            )
    if (context or data) and not dry_run:
        from nr_workbench.commands.experiment_cmd import run_apply

        click.echo("\nApplying the catalog to samples/:")
        run_apply(write=True, root=str(project), fail_on_attention=False)
    if elsewhere:
        where = _from_here(project)
        click.echo(
            f"\nThe project is in {where}: `cd {shlex.quote(where)}` to work in it."
        )


def _pull_context(
    project: Path,
    experiment: Any,
    place: str,
    *,
    path: str,
    dry_run: bool,
    yes: bool,
) -> None:
    """Tiled's runs, samples and experiment context, into the catalog."""
    from nr_workbench.experiment.changelog import HOW_PULL
    from nr_workbench.experiment.model import CatalogValidationError, RecordConflict
    from nr_workbench.experiment.store import ParquetCatalogStore
    from nr_workbench.tiled.context import CONTEXT, read_remote
    from nr_workbench.tiled.pull import plan_context_pull

    remote = read_remote(experiment, path=path)
    if remote.node is None:
        click.echo(f"{place}/{CONTEXT} is not made yet: no catalog to pull.")
        return
    plan = plan_context_pull(_catalog(project), remote)
    changes = _changes(plan.records)
    click.echo(
        f"{place}/{CONTEXT}, into this project's catalog: "
        f"{_tally([record.action for record in plan.records])}, "
        f"{len(plan.only_here)} here alone (left as they are)"
    )
    shown = _shown_in(path)
    for record in changes:
        if record.action == "create":
            click.echo(f"  + {shown(record.path)}")
        else:
            click.echo(f"  ~ {shown(record.path)}  ({', '.join(record.changed)})")
    if plan.refused:
        for refused, why in plan.refused:
            click.echo(f"  ! {shown(refused)}: {why}")
        raise click.ClickException(
            "Nothing was written: the catalog's rules refuse what Tiled holds "
            "for the records marked !."
        )
    if not plan.writes:
        click.echo("The catalog already holds what Tiled does.")
        if not dry_run:
            _agreed(project, f"{place}/{CONTEXT}", _catalog(project), remote)
        return
    if dry_run:
        click.echo("Nothing written (--dry-run).")
        return
    if not yes:
        click.confirm(
            "Write Tiled's copy over this project's catalog, and apply it to samples/?",
            abort=True,
        )
    try:
        stored = ParquetCatalogStore.for_project(project).update(
            runs=plan.runs,
            samples=plan.samples,
            experiment=plan.experiment,
            how=HOW_PULL,
            origins=plan.origins,
        )
    except RecordConflict as exc:
        raise click.ClickException(
            f"{exc} Nothing was written: pull again to see the catalog as it is now."
        ) from exc
    except CatalogValidationError as exc:
        raise click.ClickException(
            f"Nothing was written: the catalog's rules refuse what Tiled holds: {exc}"
        ) from exc
    # Each record Tiled holds is now here as the catalog stored it: alike,
    # unless the catalog's rules tidied what Tiled held.
    _agreed(project, f"{place}/{CONTEXT}", stored, remote)
    click.echo(f"Pulled {len(changes)} record(s) into the catalog.")


def _pull_data(
    project: Path,
    experiment: Any,
    folder: Path | None,
    path: str,
    place: str,
    *,
    replace_rebuilt: bool = False,
    dry_run: bool,
    required: bool,
) -> None:
    """Each reduced file on Tiled the data folder lacks, copied in from the
    experiment at *path*, and each it holds of an earlier reduction than
    Tiled's newest, replaced (:func:`_carry_out`). Tiled holding none stops
    the pull when the reduced files are *required*, and is said when they are
    not."""
    from nr_workbench.tiled.data import AUTOREDUCTION, REDUCED, run_of
    from nr_workbench.tiled.manifest import refresh
    from nr_workbench.tiled.server import TiledSyncError

    assert folder is not None
    settings = _pull_settings(project)
    manifest = refresh(
        project,
        experiment,
        place,
        folder=folder,
        planned=_planned(_catalog(project)),
        wanted=settings.reduction,
        combined=settings.combined,
    )
    if manifest.tree is None:
        absent = (
            f"Neither {path}/{REDUCED} nor {path}/{AUTOREDUCTION} is on Tiled, "
            "or shared with this login"
        )
        if required:
            raise TiledSyncError(f"{absent}: nothing was copied.")
        click.echo(f"{absent}: no reduced file to copy.")
        return
    files = [f for name, f in manifest.files().items() if run_of(name) is not None]
    sorted_out = _sorted_out(files, folder, replace_rebuilt=replace_rebuilt)
    _said(f"{path}/{manifest.tree} -> {folder}", files, sorted_out)
    _carry_out(project, experiment, folder, sorted_out, dry_run=dry_run)


def _pull_measurements(
    project: Path,
    experiment: Any,
    folder: Path | None,
    path: str,
    place: str,
    *,
    runs: tuple[int, ...],
    reduction: str | None,
    combined: bool | None,
    replace_rebuilt: bool = False,
    dry_run: bool,
    yes: bool,
    say: Callable[..., None] = click.secho,
    confirm: Callable[[list[str]], None] | None = None,
) -> None:
    """The files of each measurement one of *runs* is of, of one reduction:
    each the data folder lacks copied in, and each it holds of an earlier
    reduction than Tiled's newest replaced (:func:`_carry_out`).

    A run names the measurement it is the first run of, or one of whose
    segments it measured. The reduction is *reduction* when Tiled has it of
    the measurement, else the one whose files are here, else ``[tiled.pull]``'s
    when Tiled has it, else the one Tiled has; the combined file comes only
    with *combined* (``[tiled.pull]``'s when ``None``). A measurement's second
    reduction is copied only once the person says so (*yes* for a script):
    the folder then holds both, which the Experiment page asks a person to
    settle.

    What it does is said through *say* (``click.secho``'s arguments); the
    second reduction is asked of *confirm*, given what it warns of, which
    raises to copy nothing; a question in the terminal when ``None``.
    """
    from nr_workbench.tiled.data import AUTOREDUCTION, REDUCED
    from nr_workbench.tiled.manifest import chosen_reduction, held_reductions, refresh

    assert folder is not None
    settings = _pull_settings(project)
    insist = reduction is not None
    wanted = reduction or settings.reduction
    combined = settings.combined if combined is None else combined
    manifest = refresh(
        project,
        experiment,
        place,
        folder=folder,
        planned=_planned(_catalog(project)),
        wanted=wanted,
        combined=combined,
    )
    if manifest.tree is None:
        raise click.ClickException(
            f"Neither {path}/{REDUCED} nor {path}/{AUTOREDUCTION} is on Tiled, or "
            "shared with this login: nothing was copied."
        )
    measurements = manifest.measurements()
    chosen: dict[int, Any] = {}
    unknown = []
    for run in runs:
        found = measurements.get(run) or next(
            (m for m in measurements.values() if run in m.runs()), None
        )
        if found is None:
            unknown.append(run)
        else:
            chosen[found.run] = found
    if unknown:
        said = ", ".join(map(str, unknown))
        if not chosen:
            raise click.ClickException(
                f"Tiled holds no reduced file of run(s) {said}: nothing was copied."
            )
        say(f"Tiled holds no reduced file of run(s) {said}.")
    planned: dict[str, list[Any]] = {"copy": [], "replace": [], "rebuilt": []}
    second: list[str] = []
    for first, measurement in sorted(chosen.items()):
        name = chosen_reduction(measurement, folder, wanted, insist=insist)
        here = held_reductions(measurement, folder)
        files = measurement.reductions[name].files(combined=combined)
        sorted_out = _sorted_out(files, folder, replace_rebuilt=replace_rebuilt)
        _said(
            f"{path}/{manifest.tree} -> {folder}: measurement {first} "
            f"({REDUCTION_SAID[name]})",
            files,
            sorted_out,
            say=say,
        )
        for kind, kept in planned.items():
            kept += sorted_out[kind]
        if sorted_out["copy"] and here and name not in here:
            second.append(
                f"measurement {first}: its {REDUCTION_SAID[here[0]]} files are "
                f"here, and this copies its {REDUCTION_SAID[name]} files beside them"
            )
    if second:
        for line in second:
            say(f"  ! {line}", fg="yellow")
        say(
            "    The data folder then holds both reductions of it, and the "
            "Experiment page asks which to use."
        )
        if not (yes or dry_run):
            if confirm is None:
                click.confirm("Copy the second reduction too?", abort=True)
            else:
                confirm(second)
    _carry_out(project, experiment, folder, planned, dry_run=dry_run, say=say)


def _sorted_out(
    files: list[Any], folder: Path, *, replace_rebuilt: bool = False
) -> dict[str, list[Any]]:
    """*files* on Tiled by what a pull does with each: copies it (``copy``),
    replaces the folder's, of an earlier reduction (``replace``), or rebuilt
    from the monitor, with *replace_rebuilt* (``rebuilt``); leaves the
    folder's, rebuilt or like none on Tiled, with which (``left``); or does
    nothing, the folder holding it (``here``)."""
    from nr_workbench.tiled.manifest import DIFFERS, HERE, MISSING, REBUILT, state_of

    sorted_out: dict[str, list[Any]] = {
        "copy": [],
        "replace": [],
        "rebuilt": [],
        "left": [],
        "here": [],
    }
    for file in files:
        state = state_of(file, folder)
        if state == MISSING:
            sorted_out["copy"].append(file)
        elif state == REBUILT and replace_rebuilt:
            sorted_out["rebuilt"].append(file)
        elif state in (REBUILT, DIFFERS):
            sorted_out["left"].append((file, state))
        elif state == HERE:
            sorted_out["here"].append(file)
        else:
            sorted_out["replace"].append(file)
    return sorted_out


#: Why a file here is left, by its state.
_LEFT = {
    "rebuilt": (
        "rebuilt here from the monitor's report: left; --replace-rebuilt replaces it"
    ),
    "differs": "like no reduction on Tiled: left; delete it to copy Tiled's",
}

#: Where a pull moves a data folder's rebuilt files, in it, as it copies
#: Tiled's in their place.
REBUILT_ASIDE = ".rebuilt"


def _said(
    heading: str,
    files: list[Any],
    sorted_out: dict[str, list[Any]],
    *,
    say: Callable[..., None] = click.secho,
) -> None:
    """What a pull does with *files*, after *heading*, which says from where
    to where."""
    copy, stale, left = sorted_out["copy"], sorted_out["replace"], sorted_out["left"]
    rebuilt = sorted_out["rebuilt"]
    line = (
        f"{heading}: {len(copy)} file(s) to copy, {len(files) - len(copy)} held already"
    )
    if stale:
        line += f", {len(stale)} of them of an earlier reduction: replaced"
    if rebuilt:
        line += f", {len(rebuilt)} of them rebuilt from the monitor: replaced"
    say(line)
    for file in copy:
        say(f"  + {file.name}")
    for file in stale:
        say(f"  ~ {file.name}  (reduced again on Tiled)")
    for file in rebuilt:
        say(f"  ~ {file.name}  (rebuilt here: moved to {REBUILT_ASIDE}/)")
    for file, state in left:
        say(f"  = {file.name}  ({_LEFT[state]})")


def _node_at(experiment: Any, path: str) -> Any:
    """The node at *path* in the experiment's node.

    Raises:
        TiledSyncError: It is not there any more: reduced again meanwhile.
    """
    from nr_workbench.tiled.server import TiledSyncError

    try:
        return experiment[path]
    except KeyError:
        raise TiledSyncError(
            f"{path} is no longer on Tiled: reduced again meanwhile? Pull again."
        ) from None


def _read_again(experiment: Any, files: list[Any]) -> dict[str, Any]:
    """Each of *files* in a facility's ``reduced/``, as its run's reductions
    read now give it, by name; one its run's newest reduction no longer
    holds is left out. A file of a project's node is as listed: that node
    keeps no hashes, and its paths are read, never kept."""
    from nr_workbench.tiled.data import REDUCED
    from nr_workbench.tiled.manifest import read_run

    fresh: dict[str, Any] = {}
    runs: dict[int, Any] = {}
    for file in files:
        if not file.path.startswith(f"{REDUCED}/"):
            fresh[file.name] = file
            continue
        if file.run not in runs:
            runs[file.run] = read_run(experiment, file.run)
        read = runs[file.run]
        if read is not None and file.name in read.files:
            fresh[file.name] = read.files[file.name]
    return fresh


def _carry_out(
    project: Path,
    experiment: Any,
    folder: Path,
    sorted_out: dict[str, list[Any]],
    *,
    dry_run: bool,
    say: Callable[..., None] = click.secho,
) -> None:
    """Do what *sorted_out* says (:func:`_sorted_out`): copy each file on
    Tiled the data folder lacks; replace each it holds of an earlier reduction
    than Tiled's newest, only when its bytes are that reduction's still, so
    nothing edited here is lost; and move each rebuilt from the monitor to
    :data:`REBUILT_ASIDE`, Tiled's taking its place. Each sample's copy of a
    replaced file follows, when it is unchanged since nrw copied it
    (:func:`~nr_workbench.experiment.apply.refresh_copies`), and is named."""
    from nr_workbench.experiment.apply import ApplyBusy, ApplyRefused, refresh_copies
    from nr_workbench.tiled.data import Missing, Stale, pull, replace
    from nr_workbench.tiled.manifest import RE_REDUCED, sha256_of, state_of

    copy, stale, rebuilt = (
        sorted_out["copy"],
        sorted_out["replace"],
        sorted_out["rebuilt"],
    )
    if not (copy or stale or rebuilt):
        return
    if dry_run:
        say("Nothing copied (--dry-run).")
        return
    # What a file here is replaced by, and whether, is Tiled's to say now:
    # the manifest, which anything in the project may write, only listed it.
    fresh = _read_again(experiment, [*stale, *rebuilt])
    for file in stale:
        if file.name not in fresh or state_of(fresh[file.name], folder) != RE_REDUCED:
            say(
                f"  = {file.name}  (not replaced: Tiled, read again, does not "
                "have its bytes as an earlier reduction)"
            )
    stale = [
        fresh[f.name]
        for f in stale
        if f.name in fresh and state_of(fresh[f.name], folder) == RE_REDUCED
    ]
    rebuilt = [fresh.get(f.name, f) for f in rebuilt]
    if copy:
        written = pull(
            [Missing(f.name, _node_at(experiment, f.path)) for f in copy], folder
        )
        say(f"Copied {len(written)} file(s) into {folder}.")
    renewed: dict[str, frozenset[str]] = {}
    if stale:
        earlier = {f.name: frozenset(f.earlier) for f in stale}
        replaced = replace(
            [
                Stale(f.name, _node_at(experiment, f.path), f.sha256, earlier[f.name])
                for f in stale
            ],
            folder,
        )
        say(f"Replaced {len(replaced)} file(s) of an earlier reduction in {folder}.")
        renewed.update({name: earlier[name] for name in replaced})
    if rebuilt:
        held = {f.name: sha256_of(folder / f.name) for f in rebuilt}
        replaced = replace(
            [
                Stale(
                    f.name,
                    _node_at(experiment, f.path),
                    f.sha256,
                    frozenset({held[f.name]}),
                )
                for f in rebuilt
            ],
            folder,
            aside=folder / REBUILT_ASIDE,
        )
        say(
            f"Replaced {len(replaced)} rebuilt file(s) with Tiled's; they are in "
            f"{folder / REBUILT_ASIDE}."
        )
        renewed.update({name: frozenset({sha}) for name, sha in replaced.items()})
    if not renewed:
        return
    try:
        refreshed = refresh_copies(project, renewed, folder)
    except (ApplyBusy, ApplyRefused) as exc:
        say(f"The samples' copies were not refreshed: {exc}")
        return
    for sample, name in refreshed:
        say(f"  samples/{sample}: its copy of {name} refreshed")


def _pull_fits(
    project: Path, experiment: Any, place: str, *, dry_run: bool, applying: bool
) -> None:
    """Each fit, rebuilt here as Tiled records it; *applying* when the
    catalog is applied after it, which copies each sample's data in."""
    from nr_workbench.tiled.analysis import ANALYSIS, ANALYSIS_TREE
    from nr_workbench.tiled.context import read_remote
    from nr_workbench.tiled.pull import data_applied, fits_of, pull_fits

    found = fits_of(read_remote(experiment, ANALYSIS_TREE))
    click.echo(f"{place}/{ANALYSIS}: {len(found)} fit(s)")
    if not found:
        return
    pulled = pull_fits(project, found, write=not dry_run)
    for fit in pulled:
        said = f"{fit.label}, {fit.method or 'fitter unknown'}, chisq {fit.chisq}"
        path = f"{fit.sample}/{fit.fit_id}"
        if fit.why_not:
            click.echo(f"  - {path}  {said}: {fit.why_not}")
            continue
        if fit.here:
            click.echo(f"  = {path}  {said}: here already")
            for differing in fit.differs:
                by = differing.get("pushed_by") or "someone not recorded"
                as_ = differing.get("pushed_as")
                kept = differing.get("snapshot")
                click.echo(
                    f"      Tiled's {differing['name']} differs from yours: pushed "
                    f"{differing.get('pushed_at') or 'at a time not recorded'} by "
                    f"{by}{f' as {as_}' if as_ else ''}; "
                    + (f"its copy is {kept}" if kept else "yours is left as it is")
                )
        else:
            click.echo(f"  + {path}  {said}: {', '.join(fit.written)}")
        for held in fit.held:
            click.echo(
                f"      {held} holds another file here, left: the fit's own copy "
                "is in its data/"
            )
        for label, holder in fit.kept:
            click.echo(f"      {label}: {holder} holds it here, and keeps it")
        if fit.command:
            click.echo(f"      {fit.command}")
    if not dry_run:
        _keep_fits_agreed(project, place, experiment)
    for sample in sorted({fit.sample for fit in pulled if fit.script and not fit.here}):
        if not applying and not data_applied(project, sample):
            click.echo(
                f"  {sample}: its data is not applied yet, for its models to read: "
                "`nrw tiled pull --data` copies it in."
            )
    if dry_run:
        click.echo("Nothing written (--dry-run).")
        return
    click.echo(
        "Each fit is here as it was recorded, on the Fits page. Its command runs "
        "it again from its own problem file: the results are this project's "
        "own, to look at before going on, finalizing it or exporting it."
    )
