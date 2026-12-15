"""`nrw experiment brief`: the session that assesses the experiment.

The prompt's wording is not tested, as for a fitting session's. What is: the
brief is one agent-launcher runs (its name, its one result file), the facts a
sandboxed session cannot get for itself are in the prompt (every measurement,
what was fitted where, what people decided), and an answer that follows the
schema it is given is one the schema accepts.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import jsonschema
import pytest
from click.testing import CliRunner

from nr_workbench.agent import assessment
from nr_workbench.cli import main

from .experiment_fixtures import write_autoreduced


@pytest.fixture
def expt(project: Path, tmp_path: Path) -> Path:
    """The scaffolded project, watching a folder of three runs; 234283 has one
    of its three planned segments so far."""
    folder = tmp_path / "facility" / "new_reduction"
    for run in (234277, 234280):
        write_autoreduced(folder, run, [1, 2, 3], planned=3, mtime=time.time() - 3600)
    write_autoreduced(folder, 234283, [1], planned=3, mtime=time.time() - 3600)
    with (project / "nrw.toml").open("a", encoding="utf-8") as handle:
        handle.write(f'\n[experiment.source]\nlocation = "{folder}"\n')
    return project


def described(root: Path, *extra: str) -> dict:
    result = CliRunner().invoke(
        main, ["experiment", "brief", "--root", str(root), "--json", *extra]
    )
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_the_brief_is_a_session_that_writes_one_answer(expt: Path) -> None:
    brief = described(expt)

    assert brief["name"] == assessment.SESSION_NAME
    assert brief["turns"] == assessment.DEFAULT_TURNS
    (answer,) = brief["result"]["written"]
    assert answer.startswith(".nrw/assessment/answer-") and answer.endswith(".json")
    assert answer in brief["prompt"] and answer in brief["task"]
    assert brief["guard"]["claude"] == {"hook": "nrw agent guard"}
    assert brief["records"] == str(expt / ".nrw" / "agent")


def test_the_launcher_takes_the_answer_itself(expt: Path) -> None:
    """Contract 2: the brief says how its answer is taken, so the program that
    runs the session need not know."""
    brief = described(expt)

    assert brief["brief"] == 2
    take = brief["result"]["take"]
    assert Path(take[0]).name == "nrw"
    assert take[1:] == [
        "experiment",
        "answer",
        "{result}",
        "--root",
        str(expt.resolve()),
        "--write",
    ]


def test_no_sample_can_share_the_sessions_name() -> None:
    """One session of a name runs at a time; a sample's session is named after
    the sample, and a catalog sample id holds no dot."""
    pattern = assessment.SCHEMA["properties"]["samples"]["items"]["properties"]
    assert "." in assessment.SESSION_NAME
    assert "." not in pattern["sample_id"]["pattern"].replace(r"\.", "")


def test_every_measurement_is_in_the_prompt(expt: Path) -> None:
    prompt = described(expt)["prompt"]

    for run in (234277, 234280, 234283):
        assert f"| {run} |" in prompt
    assert "| 234283 | 1/3 |" in prompt
    assert "being measured now" in prompt
    assert "all of its data is in" in described(expt, "--finished")["prompt"]


def test_without_json_it_prints_the_prompt(expt: Path) -> None:
    result = CliRunner().invoke(main, ["experiment", "brief", "--root", str(expt)])

    assert result.exit_code == 0, result.output
    assert result.output.startswith("# Assessing experiment")
    assert "## What to return" in result.output


def test_no_brief_when_the_data_source_cannot_be_listed(
    project: Path, tmp_path: Path
) -> None:
    """The measurements to place are the session's whole scope; without them
    it would plan from nothing and remove samples for want of their runs."""
    with (project / "nrw.toml").open("a", encoding="utf-8") as handle:
        handle.write(f'\n[experiment.source]\nlocation = "{tmp_path / "gone"}"\n')

    result = CliRunner().invoke(main, ["experiment", "brief", "--root", str(project)])

    assert result.exit_code != 0
    assert "cannot be listed" in result.output


def test_the_previous_assessment_is_what_it_revises(expt: Path) -> None:
    first = described(expt)["prompt"]
    current = expt / assessment.ASSESSMENT_DIR / assessment.CURRENT_FILE
    current.parent.mkdir(parents=True)
    current.write_text("{}", encoding="utf-8")
    again = described(expt)["prompt"]

    assert "There is none" in first
    assert ".nrw/assessment/current.json" in again
    assert assessment.PARTIAL in again


def test_the_scientists_documents_are_listed(expt: Path) -> None:
    (expt / "context").mkdir()
    (expt / "context" / "notes.md").write_text("Fit the air run first.\n")
    (expt / "context" / "proposal.pdf").write_bytes(b"%PDF-1.4")

    prompt = described(expt)["prompt"]

    assert "- context/notes.md (" in prompt
    assert "- context/proposal.pdf (" in prompt


def test_only_what_people_decided_is_listed_as_theirs(expt: Path) -> None:
    from nr_workbench.experiment.model import SampleChange
    from nr_workbench.experiment.store import ParquetCatalogStore

    store = ParquetCatalogStore.for_project(expt)
    store.update(
        samples=[SampleChange("cu-1", 0, {"title": "Cu film", "description": "x"})],
        how="nr-watcher assessment",
    )
    store.update(
        samples=[SampleChange("cu-1", 1, {"title": "Cu film on Ti"})],
        how="Experiment page",
    )

    made = assessment.decisions(store.directory)

    assert made == {"samples/cu-1": {"title": "Cu film on Ti"}}
    assert '"title": "Cu film on Ti"' in described(expt)["prompt"]


def _fit(root: Path, sample: str, fit_id: str, inputs: list[str]) -> None:
    from nr_workbench.provenance.index import FitIndex

    directory = root / "samples" / sample / "results" / fit_id
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text("{}")
    (directory / "inputs.json").write_text(
        json.dumps({"inputs": [{"path": path} for path in inputs]})
    )
    FitIndex(root / ".nrw" / "index.jsonl").append(
        {"fit_id": fit_id, "sample": sample, "started_at": "2026-12-14T00:00:00Z"}
    )


def test_a_measurement_counts_as_fitted_only_in_its_own_sample(expt: Path) -> None:
    _fit(
        expt,
        "cu-1",
        "F1",
        [
            "samples/cu-1/data/steady/REFL_234277_1_234277_partial.txt",
            "samples/cu-2/data/steady/REFL_234280_1_234280_partial.txt",
        ],
    )

    assert assessment.fitted(expt) == {"cu-1": [234277]}
    assert "- cu-1: 234277" in described(expt)["prompt"]


def test_an_answer_that_follows_the_schema_is_accepted() -> None:
    answer = {
        "experiment": {
            "title": "Cu films in THF",
            "summary": "Two films.",
            "science_goal": "Interphase growth.",
            "techniques_and_environment": "Steady state in dTHF.",
        },
        "samples": [
            {
                "sample_id": "cu-1",
                "title": "Cu film",
                "description": "50 nm Cu on Ti on Si, in dTHF.",
                "mounting": "once",
                "measurement_conditions": "",
                "fits_to_perform": "A first look at 234277.",
                "rationale": "One film.",
                "measurements": [
                    {
                        "sequence_id": 234277,
                        "type": "full Q",
                        "condition": "OCV",
                        "note": "",
                    }
                ],
            }
        ],
        "unassigned": [{"sequence_id": 234283, "reason": "alignment"}],
        "open_questions": [],
        "confidence": "medium",
        "fit_plan": {
            "approach": "Air first.",
            "next": [{"sample_id": "cu-1", "why": "first"}],
        },
        "moves": [],
    }

    jsonschema.validate(answer, assessment.SCHEMA)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {**answer, "fit_plan": {"approach": "", "next": "cu-1"}}, assessment.SCHEMA
        )


def test_a_measurement_that_is_not_complete_says_why(
    expt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = assessment.measurements

    def needs_a_look(workspace):
        rows, reachable = real(workspace)
        rows[0] = {**rows[0], "state": "needs a look", "reason": "segment 2 is missing"}
        return rows, reachable

    monkeypatch.setattr(assessment, "measurements", needs_a_look)

    prompt = described(expt)["prompt"]

    assert "- 234277: needs a look: segment 2 is missing" in prompt
    assert "- 234280:" not in prompt
