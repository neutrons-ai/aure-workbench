"""`nrw experiment tasks`: what a program that runs sessions does next.

An assessment when one is due, and only then; otherwise the plan's samples in
order, each with the command line that briefs its session -- and that command
line works.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from nr_workbench.agent import answer as answer_module
from nr_workbench.agent.assessment import SESSION_NAME
from nr_workbench.agent.tasks import tasks
from nr_workbench.cli import main

from .experiment_fixtures import write_autoreduced


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "facility" / "new_reduction"


@pytest.fixture
def expt(project: Path, folder: Path) -> Path:
    """The scaffolded project, watching a folder of two runs reduced an hour ago."""
    for run in (234277, 234280):
        write_autoreduced(folder, run, [1, 2, 3], planned=3, mtime=time.time() - 3600)
    with (project / "nrw.toml").open("a", encoding="utf-8") as handle:
        handle.write(f'\n[experiment.source]\nlocation = "{folder}"\n')
    return project


def _sample(sid: str, *seqs: int, task: str = "") -> dict:
    return {
        "sample_id": sid,
        "title": sid.upper(),
        "description": f"The {sid} film.",
        "mounting": "once",
        "measurement_conditions": "",
        "fits_to_perform": task or f"Fit {sid}.",
        "rationale": "",
        "measurements": [
            {"sequence_id": s, "type": "full Q", "condition": "air", "note": ""}
            for s in seqs
        ],
    }


def _taken(root: Path, *samples: dict, plan: list[str], name: str = "") -> None:
    answer = {
        "experiment": {
            "title": "Films",
            "summary": "s",
            "science_goal": "g",
            "techniques_and_environment": "t",
        },
        "samples": list(samples),
        "unassigned": [],
        "open_questions": [],
        "confidence": "medium",
        "fit_plan": {
            "approach": "a",
            "next": [{"sample_id": s, "why": f"{s} next"} for s in plan],
        },
        "moves": [],
    }
    path = root / ".nrw" / "assessment" / (name or "answer-test.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(answer), encoding="utf-8")
    args = ["experiment", "answer", str(path), "--root", str(root), "--write"]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output


def _written(path: Path, text: str, mtime: float) -> None:
    path.write_text(text, encoding="utf-8")
    os.utime(path, (mtime, mtime))


def _planned(root: Path) -> None:
    _taken(root, _sample("a", 234277), _sample("b", 234280), plan=["b", "a"])


def test_without_an_assessment_one_is_the_task(expt: Path) -> None:
    listed = tasks(expt)

    (task,) = listed["tasks"]
    assert (task["kind"], task["name"]) == ("assessment", SESSION_NAME)
    assert task["why"] == "there is no assessment yet"
    assert task["brief"][1:] == ["experiment", "brief", "--root", str(expt), "--json"]
    assert task["take"][1:] == [
        "experiment",
        "answer",
        "{result}",
        "--root",
        str(expt),
        "--write",
    ]


def test_with_nothing_new_the_plan_is_fitted_in_its_order(expt: Path) -> None:
    _planned(expt)

    listed = tasks(expt)

    assert [(t["kind"], t["name"]) for t in listed["tasks"]] == [
        ("fit", "b"),
        ("fit", "a"),
    ]
    assert listed["tasks"][0]["why"] == "planned #1: b next"
    assert listed["tasks"][0]["brief"][1:] == ["agent", "brief", "b", "--json"]
    assert listed["waiting"] == []


def test_the_brief_a_fit_task_gives_is_one_nrw_gives(
    expt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _planned(expt)
    task = tasks(expt)["tasks"][0]
    monkeypatch.chdir(expt)

    result = CliRunner().invoke(main, task["brief"][1:])

    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["name"] == "b"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ("segment", "new data for 234280"),
        ("run", "new measurement(s): 234290"),
        ("context", "context/ changed"),
        ("escalation", "ESCALATIONS.md changed"),
        ("report", "a report written for a"),
        ("fit", "fits since: a (1)"),
    ],
)
def test_an_assessment_is_due_after_anything_new(
    expt: Path, folder: Path, change: str, why: str
) -> None:
    _planned(expt)
    # A second on: what is written in the second the answer was asked for
    # counts as seen.
    later = time.time() + 2
    if change == "segment":
        write_autoreduced(folder, 234280, [3], planned=3, mtime=later)
    elif change == "run":
        write_autoreduced(folder, 234290, [1], planned=3, mtime=later)
    elif change == "context":
        (expt / "context").mkdir()
        _written(expt / "context" / "notes.md", "Fit b first.\n", later)
    elif change == "escalation":
        _written(expt / "ESCALATIONS.md", "A promotion to decide.\n", later)
    elif change == "report":
        (expt / "samples" / "a" / "reports").mkdir(exist_ok=True)
        _written(expt / "samples" / "a" / "reports" / "fit.md", "80 nm.\n", later)
    elif change == "fit":
        index = expt / ".nrw" / "index.jsonl"
        line = {
            "event": "fit",
            "fit_id": "f1",
            "sample": "a",
            "started_at": "2999-01-01T00:00:00Z",
        }
        with index.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")

    (task,) = tasks(expt)["tasks"]

    assert task["kind"] == "assessment"
    assert why in task["why"]


def test_a_context_file_removed_is_a_change(expt: Path) -> None:
    (expt / "context").mkdir()
    notes = expt / "context" / "notes.md"
    notes.write_text("Fit b first.\n")
    _planned(expt)
    assert tasks(expt)["tasks"][0]["kind"] == "fit"

    notes.unlink()

    assert "context/ changed" in tasks(expt)["tasks"][0]["why"]


def test_what_happened_before_the_session_was_briefed_is_new(expt: Path) -> None:
    """The session read the project when it was briefed: a fit made after
    that, while it ran, was not in what it saw."""
    _taken(
        expt,
        _sample("a", 234277),
        _sample("b", 234280),
        plan=["a"],
        name="answer-20260101-000000Z.json",
    )
    kept = json.loads(answer_module.current_path(expt).read_text())
    assert kept["asked_at"] == "2026-01-01T00:00:00Z"

    (task,) = tasks(expt)["tasks"]

    assert task["kind"] == "assessment"  # its data is newer than the brief
    assert "new data for 234277, 234280" in task["why"]


def test_a_sample_md_without_a_task_is_given_the_assessments(expt: Path) -> None:
    _taken(expt, _sample("a", 234277, task="Fit the oxide."), plan=["a"])
    (expt / "samples" / "a" / "sample.md").write_text("# a\n", encoding="utf-8")

    (task,) = tasks(expt)["tasks"]

    given = answer_module.task_path(expt, "a")
    assert task["brief"][1:] == [
        "agent",
        "brief",
        "a",
        "--task-file",
        str(given),
        "--json",
    ]
    assert given.read_text(encoding="utf-8") == "Fit the oxide.\n"


def test_a_sample_with_a_report_is_briefed_again(expt: Path) -> None:
    _planned(expt)
    reports = expt / "samples" / "a" / "reports"
    reports.mkdir(exist_ok=True)
    report = reports / "fit.md"
    report.write_text("The film is 80 nm.\n")
    _taken(expt, _sample("a", 234277), plan=["a"])  # an assessment that saw it

    (task,) = tasks(expt)["tasks"]

    assert task["brief"][-2:] == ["--again", "--json"]


def test_a_planned_sample_without_data_waits_and_says_why(
    expt: Path, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Announced before its files may be copied: not assigned, so never copied.
    write_autoreduced(folder, 234290, [1], mtime=time.time() - 3600)
    real = answer_module.measurements

    def rows(workspace, *args, **kwargs):
        found, reachable = real(workspace, *args, **kwargs)
        return [
            {**row, "state": "awaiting", "complete": False}
            if row["run"] == 234290
            else row
            for row in found
        ], reachable

    monkeypatch.setattr(answer_module, "measurements", rows)
    _taken(expt, _sample("a", 234277), _sample("q", 234290), plan=["q", "a"])

    listed = tasks(expt)

    assert [t["name"] for t in listed["tasks"]] == ["a"]
    assert listed["waiting"] == [
        {"name": "q", "why": "no data has been copied into it yet"}
    ]


def test_without_measurements_or_a_source_there_is_nothing_to_do(
    project: Path, tmp_path: Path
) -> None:
    assert tasks(project)["waiting"] == [
        {"name": SESSION_NAME, "why": "there are no measurements yet"}
    ]
    with (project / "nrw.toml").open("a", encoding="utf-8") as handle:
        handle.write(f'\n[experiment.source]\nlocation = "{tmp_path / "gone"}"\n')
    listed = tasks(project)
    assert listed["tasks"] == []
    assert "cannot be listed" in listed["waiting"][0]["why"]


def test_the_command_prints_them(expt: Path) -> None:
    root = ["--root", str(expt)]
    as_json = CliRunner().invoke(main, ["experiment", "tasks", *root, "--json"])
    text = CliRunner().invoke(main, ["experiment", "tasks", *root])

    assert as_json.exit_code == 0 and text.exit_code == 0
    assert json.loads(as_json.output)["tasks"][0]["kind"] == "assessment"
    assert text.output.startswith(f"1. assessment {SESSION_NAME}: ")
    assert "   take:  " in text.output


def test_a_plan_naming_a_sample_nrw_would_not_write_waits(expt: Path) -> None:
    # The session can write current.json; a step's id goes on a command line.
    _planned(expt)
    current = answer_module.current_path(expt)
    kept = json.loads(current.read_text())
    kept["plan"][0]["sample_id"] = "--task-file=/elsewhere"
    current.write_text(json.dumps(kept), encoding="utf-8")

    listed = tasks(expt)

    assert listed["tasks"] == []
    (waiting,) = listed["waiting"]
    assert waiting["name"] == SESSION_NAME
    assert "was not written by nrw: '--task-file=/elsewhere'" in waiting["why"]
