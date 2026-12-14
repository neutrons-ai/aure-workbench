"""What to do next in an experiment: ``nrw experiment tasks``.

A program that runs sessions (agent-launcher) asks for this list, runs the
first task it can, and asks again after every session. The list is made from
what the project holds; which sessions ran, failed or wait for a usage limit
is the program's to keep.

**An assessment, when one is due**, and nothing else: there is no assessment
yet, or since the session that wrote the last answer was briefed there are new
measurements or new data for one, a session's work (a fit, a written report,
``ESCALATIONS.md``), or a change in ``context/``. An assessment session plans
from all of these, so the samples wait for it.

**Otherwise each sample in the fitting plan, in its order.** Its session works
on the task in its ``sample.md``, which is the assessment's unless a person
wrote it, or is given the assessment's task when ``sample.md`` declares none. A
sample with no data copied into it yet, or no task at all, waits, and is listed
with why.

Each task carries the command lines that brief its session and, for an
assessment, the one that takes its answer; they are run in the project.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nr_workbench.agent.answer import Assessment, load_current, task_path
from nr_workbench.agent.assessment import SESSION_NAME, context_paths, measurements


def nrw_command() -> str:
    """The ``nrw`` beside the Python running this one, or ``nrw`` on the PATH."""
    script = Path(sys.executable).with_name("nrw")
    return str(script) if script.is_file() else "nrw"


def _epoch(stamp: str) -> float:
    return (
        datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    )


def _newer(path: Path, since: float) -> bool:
    """Whether *path* changed after the second *since* names (``_after``)."""
    try:
        return _after(path.stat().st_mtime, since)
    except OSError:
        return False


def _after(mtime: float, since: float) -> bool:
    # Stamps are whole seconds: what changed within the second the session was
    # briefed is taken as seen, rather than asking for an assessment of it.
    return int(mtime) > since


def due(
    root: Path,
    current: Assessment | None,
    rows: list[dict[str, Any]],
    runs: dict[Any, Any],
) -> list[str]:
    """Why an assessment is due; empty when none is.

    Args:
        root: The project.
        current: The assessment as last taken, or ``None``.
        rows: The experiment's steady measurements (``measurements``).
        runs: The source's runs, by key, as ``Workspace.observe`` lists them.
    """
    from nr_workbench.agent.session import ESCALATIONS, written_reports
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.provenance.index import FitIndex

    if current is None:
        return ["there is no assessment yet"]
    asked = current.asked_at or current.taken_at
    since = _epoch(asked)
    why = []

    new = sorted({row["run"] for row in rows} - set(current.measurements))
    if new:
        why.append(f"new measurement(s): {', '.join(map(str, new))}")
    fresh = sorted(
        key.run
        for key, view in runs.items()
        if view.source is not None
        and key.run not in new
        and any(_after(f.mtime, since) for f in view.source.files)
    )
    if fresh:
        why.append(f"new data for {', '.join(map(str, fresh))}")

    fits: dict[str, int] = {}
    for entry in FitIndex(ProjectLayout(Path(root)).index_file).fits():
        if str(entry.get("started_at") or "") > asked and entry.get("sample"):
            fits[entry["sample"]] = fits.get(entry["sample"], 0) + 1
    if fits:
        why.append(
            "fits since: " + ", ".join(f"{s} ({n})" for s, n in sorted(fits.items()))
        )
    samples = Path(root) / "samples"
    reported = sorted(
        folder.name
        for folder in (samples.iterdir() if samples.is_dir() else ())
        if folder.is_dir()
        and any(_newer(path, since) for path in written_reports(root, folder.name))
    )
    if reported:
        why.append(f"a report written for {', '.join(reported)}")
    if _newer(Path(root) / ESCALATIONS, since):
        why.append(f"{ESCALATIONS} changed")

    paths = context_paths(root)
    names = [path.relative_to(root).as_posix() for path in paths]
    if names != current.context or any(_newer(path, since) for path in paths):
        why.append("context/ changed")
    return why


def _has_data(root: Path, sample_id: str) -> bool:
    from nr_workbench.experiment.apply import STEADY_DIR

    steady = Path(root) / "samples" / sample_id / "data" / STEADY_DIR
    return steady.is_dir() and any(
        path.is_file() and not path.name.startswith(".") for path in steady.iterdir()
    )


def _fit(
    root: Path, nrw: str, current: Assessment, n: int, step: dict[str, str]
) -> tuple[dict[str, Any] | None, str]:
    """The task of the plan's *n*-th step, or why it waits."""
    from nr_workbench.agent.session import declared_task, written_reports

    sample_id = step["sample_id"]
    sample_md = Path(root) / "samples" / sample_id / "sample.md"
    if not sample_md.is_file() or not _has_data(root, sample_id):
        return None, "no data has been copied into it yet"
    try:
        there = declared_task(sample_md.read_text(encoding="utf-8")).strip()
    except OSError as exc:
        return None, f"its sample.md cannot be read: {exc}"
    argv = [nrw, "agent", "brief", sample_id]
    if not there:
        own = current.sample(sample_id)
        if own is None or not own.fits_to_perform.strip():
            return (
                None,
                "it has no task: its sample.md declares none, nor does the plan",
            )
        argv += ["--task-file", str(task_path(root, sample_id))]
    if written_reports(root, sample_id):
        argv.append("--again")
    argv.append("--json")
    why = f"planned #{n}: {step.get('why', '')}".rstrip(": ")
    return {"kind": "fit", "name": sample_id, "why": why, "brief": argv}, ""


def tasks(root: Path) -> dict[str, Any]:
    """What to do next in the experiment in *root*, in order.

    Returns:
        ``{"root", "tasks", "waiting"}``. Each task has ``kind``
        (``assessment`` or ``fit``), ``name`` (the session's), ``why``, and
        ``brief``, the command line that prints its brief; an assessment's
        also ``take``, the one that takes its answer, ``{result}`` standing
        for the answer file. Each of ``waiting`` has ``name`` and ``why``.
    """
    from nr_workbench.agent.answer import AnswerError
    from nr_workbench.experiment.store import CatalogError
    from nr_workbench.experiment.workspace import Workspace

    root = Path(root).resolve()
    nrw = nrw_command()
    out: dict[str, Any] = {"root": str(root), "tasks": [], "waiting": []}

    def wait(name: str, why: str) -> dict[str, Any]:
        out["waiting"].append({"name": name, "why": why})
        return out

    workspace = Workspace(root)
    try:
        current = load_current(root)
    except AnswerError as exc:
        return wait(SESSION_NAME, str(exc))
    snapshot = workspace.observe()
    try:
        rows, reachable = measurements(workspace, snapshot)
    except CatalogError as exc:
        return wait(SESSION_NAME, f"the catalog cannot be read: {exc}")
    if not reachable:
        return wait(
            SESSION_NAME,
            "the data source cannot be listed (`nrw experiment status` says why)",
        )
    if not rows:
        return wait(SESSION_NAME, "there are no measurements yet")

    reasons = due(root, current, rows, snapshot.runs)
    if current is None or reasons:
        out["tasks"].append(
            {
                "kind": "assessment",
                "name": SESSION_NAME,
                "why": "; ".join(reasons),
                "brief": [nrw, "experiment", "brief", "--root", str(root), "--json"],
                "take": [
                    nrw,
                    "experiment",
                    "answer",
                    "{result}",
                    "--root",
                    str(root),
                    "--write",
                ],
            }
        )
        return out
    for n, step in enumerate(current.plan, 1):
        task, why = _fit(root, nrw, current, n, step)
        if task is not None:
            out["tasks"].append(task)
        else:
            wait(step["sample_id"], why)
    return out
