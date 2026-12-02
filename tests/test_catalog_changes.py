"""The catalog's change log: each save of the catalog appends one line per
record it changed to ``experiment/changes.jsonl``, saying who, when, how, and
each field's value before and after.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nr_workbench.experiment import changelog
from nr_workbench.experiment.adopt import adopt, plan_adopt
from nr_workbench.experiment.model import (
    ExperimentChange,
    RecordConflict,
    RunChange,
    RunKey,
    SampleChange,
)
from nr_workbench.experiment.store import ParquetCatalogStore
from nr_workbench.provenance import curation

from .test_experiment_adopt import HAND_WRITTEN, write_sample
from .test_experiment_cli import nrw as cli
from .test_experiment_web import app, assign, expt, put_sample, writer  # noqa: F401
from .test_tiled_analysis import experiment, pushed  # noqa: F401 - fixtures
from .test_tiled_pull import colleague, pulled  # noqa: F401 - fixtures
from .test_tiled_sync import (  # noqa: F401 - fixtures
    FakeNode,
    FakeTiled,
    catalogued,
    described,
    project_env,
    tiled,
)

NOW = "2026-12-01T10:00:00Z"
LATER = "2026-12-01T11:00:00Z"


@pytest.fixture(autouse=True)
def alice(monkeypatch) -> None:
    monkeypatch.setattr(curation, "current_user", lambda: "alice")


@pytest.fixture
def store(tmp_path: Path) -> ParquetCatalogStore:
    return ParquetCatalogStore(tmp_path / "experiment", tmp_path / "cache")


def logged(directory: Path) -> list[dict[str, Any]]:
    path = directory / changelog.CHANGES_FILE
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def save(store: ParquetCatalogStore, now: str = NOW, **changes: Any):
    return store.update(now=now, how="test", **changes)


# --------------------------------------------------------------------------
# What a line says
# --------------------------------------------------------------------------


def test_a_change_to_a_run_logs_who_when_how_and_each_fields_values(store) -> None:
    save(store, runs=[RunChange(RunKey(234277), 0, {"condition": "OCV"})])
    save(store, LATER, runs=[RunChange(RunKey(234277), 1, {"condition": "CA"})])

    first, second = logged(store.directory)

    assert second == {
        "at": LATER,
        "who": "alice",
        "how": "test",
        "record": "runs/234277-steady",
        "rev": {"was": 1, "now": 2},
        "fields": {"condition": {"was": "OCV", "now": "CA"}},
    }
    assert first["rev"] == {"was": 0, "now": 1}


def test_a_record_made_logs_each_field_it_holds_and_not_the_empty_ones(
    store,
) -> None:
    save(store, samples=[SampleChange("S1", 0, {"title": "Cu/Pt"})])

    (line,) = logged(store.directory)

    assert line["record"] == "samples/S1"
    assert line["rev"] == {"was": 0, "now": 1}
    assert line["fields"] == {
        "sample_id": {"was": None, "now": "S1"},
        "title": {"was": None, "now": "Cu/Pt"},
        "mounting": {"was": None, "now": "unknown"},
    }


def test_a_sample_deleted_logs_what_it_held(store) -> None:
    save(store, samples=[SampleChange("S1", 0, {"title": "Cu/Pt"})])
    save(store, LATER, samples=[SampleChange("S1", 1, {}, delete=True)])

    deleted = logged(store.directory)[-1]

    assert deleted["rev"] == {"was": 1, "now": 0}
    assert deleted["fields"]["title"] == {"was": "Cu/Pt", "now": None}


def test_the_experiments_context_is_logged_and_a_cleared_field_says_so(
    store,
) -> None:
    save(store, experiment=ExperimentChange(0, {"summary": "Does Li plate?"}))
    save(store, LATER, experiment=ExperimentChange(1, {"summary": ""}))

    made, cleared = logged(store.directory)

    assert made["record"] == "experiment"
    assert made["fields"] == {"summary": {"was": None, "now": "Does Li plate?"}}
    assert cleared["fields"] == {"summary": {"was": "Does Li plate?", "now": ""}}


def test_one_save_logs_one_line_per_record_it_changed_and_none_for_the_rest(
    store,
) -> None:
    save(
        store,
        runs=[
            RunChange(RunKey(234277), 0, {"sample_id": "S1"}),
            RunChange(RunKey(234280), 0, {"sample_id": "S1"}),
        ],
        samples=[SampleChange("S1", 0, {"title": "Cu/Pt"})],
    )
    save(store, LATER, runs=[RunChange(RunKey(234280), 1, {"note": "drifted"})])

    lines = logged(store.directory)

    assert [line["record"] for line in lines] == [
        "samples/S1",
        "runs/234277-steady",
        "runs/234280-steady",
        "runs/234280-steady",
    ]
    assert lines[-1]["fields"] == {"note": {"was": "", "now": "drifted"}}


# --------------------------------------------------------------------------
# What logs nothing
# --------------------------------------------------------------------------


def test_a_save_that_changes_nothing_logs_nothing(store) -> None:
    save(store, samples=[SampleChange("S1", 0, {"title": "Cu/Pt"})])
    save(store, LATER, samples=[SampleChange("S1", 1, {"title": "Cu/Pt"})])

    assert len(logged(store.directory)) == 1


def test_a_refused_edit_logs_nothing(store) -> None:
    save(store, samples=[SampleChange("S1", 0, {"title": "Cu/Pt"})])

    with pytest.raises(RecordConflict):
        save(store, LATER, samples=[SampleChange("S1", 0, {"title": "Other"})])

    assert len(logged(store.directory)) == 1


# --------------------------------------------------------------------------
# Each way the catalog is saved says how
# --------------------------------------------------------------------------


def test_the_experiment_page_logs_its_saves_as_the_page(
    app, writer, expt: Path
) -> None:
    assert assign(writer, app).status_code == 200
    assert put_sample(writer, app, base_rev=0, fields={"title": "Cu"}).status_code == (
        200
    )
    answer = writer.put(
        "/api/experiment/context", json={"base_rev": 0, "fields": {"summary": "Why"}}
    )
    assert answer.status_code == 200, answer.get_json()

    lines = logged(expt / "experiment")

    assert {line["record"] for line in lines} >= {
        "runs/234277-steady",
        "samples/Sample6",
        "experiment",
    }
    assert {line["how"] for line in lines} == {changelog.HOW_PAGE}
    assert {line["who"] for line in lines} == {"alice"}


def test_nrw_experiment_assign_logs_as_itself(expt: Path) -> None:
    shown = cli("experiment", "assign", "234277", "--sample", "S1", "--root", str(expt))
    assert shown.exit_code == 0, shown.output

    (line,) = logged(expt / "experiment")

    assert (line["record"], line["how"]) == (
        "runs/234277-steady",
        "nrw experiment assign",
    )


def test_adopting_sample_md_logs_as_an_adoption(project: Path, context) -> None:
    write_sample(project, HAND_WRITTEN)
    store = ParquetCatalogStore.for_project(project)

    adopt(
        project,
        store,
        plan_adopt(project, store.load(), "Sample6", context),
        context,
        rewrite=False,
    )

    lines = logged(project / "experiment")
    assert lines and {line["how"] for line in lines} == {changelog.HOW_ADOPT}
    assert "samples/Sample6" in {line["record"] for line in lines}


def test_a_pull_logs_tileds_records_as_the_pull(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    pushed(project)

    shown = pulled(colleague, "--context")
    assert shown.exit_code == 0, shown.output

    lines = logged(colleague / "experiment")
    assert [line["record"] for line in lines] == [
        "samples/S1",
        "runs/234277-steady",
        "runs/234280-steady",
    ]
    assert {line["how"] for line in lines} == {"nrw tiled pull"}
    assert lines[1]["fields"]["condition"] == {"was": None, "now": "OCV"}


# --------------------------------------------------------------------------
# Pushes and pulls
# --------------------------------------------------------------------------

#: Who the fake server takes the login to be.
AS = "someone@ornl.gov (globus)"


def pushes(directory: Path) -> list[dict[str, Any]]:
    return [line for line in logged(directory) if line["how"] == changelog.HOW_PUSH]


def test_a_push_signs_each_record_it_writes_and_leaves_the_rest_as_signed(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    catalogued(project)
    described(project, summary="Does Li plate on Cu?")
    assert pushed(project).exit_code == 0
    monkeypatch.setattr(curation, "current_user", lambda: "bob")
    save(
        ParquetCatalogStore.for_project(project),
        runs=[RunChange(RunKey(234280), 1, {"note": "drifted"})],
    )
    assert pushed(project).exit_code == 0

    sample = experiment["context/samples/S1"].metadata
    run = experiment["context/runs/234280-steady"].metadata
    context = experiment["context"].metadata["experiment"]

    assert (sample["pushed_by"], sample["pushed_as"]) == ("alice", AS)
    assert (run["pushed_by"], run["pushed_as"]) == ("bob", AS)
    assert context["pushed_by"] == "alice"
    assert run["pushed_at"] >= sample["pushed_at"]


def test_a_push_logs_each_record_it_wrote_and_none_it_left(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    described(project, summary="Does Li plate on Cu?")
    pushed(project)
    pushed(project)
    save(
        ParquetCatalogStore.for_project(project),
        runs=[RunChange(RunKey(234280), 1, {"note": "drifted"})],
    )
    pushed(project)

    lines = pushes(project / "experiment")

    assert [line["record"] for line in lines] == [
        "samples/S1",
        "runs/234277-steady",
        "runs/234280-steady",
        "experiment",
        "runs/234280-steady",
    ]
    first, last = lines[0], lines[-1]
    assert (first["who"], first["pushed_as"], first["fields"]) == ("alice", AS, {})
    assert first["where"].endswith("/context/samples/S1")
    assert lines[3]["where"].endswith("/context")
    assert first["rev"] == {"was": 1, "now": 1} and last["rev"] == {"was": 2, "now": 2}
    assert last["at"] == experiment["context/runs/234280-steady"].metadata["pushed_at"]


def test_a_pull_says_who_pushed_the_values_it_took(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    described(project, summary="Does Li plate on Cu?")
    pushed(project)

    pulled(colleague, "--context")

    lines = [
        line
        for line in logged(colleague / "experiment")
        if line["how"] == changelog.HOW_PULL
    ]
    signed = experiment["context/samples/S1"].metadata
    assert [line["record"] for line in lines] == [
        "samples/S1",
        "runs/234277-steady",
        "runs/234280-steady",
        "experiment",
    ]
    assert {
        (line["pushed_by"], line["pushed_at"], line["pushed_as"]) for line in lines
    } == {("alice", signed["pushed_at"], AS)}
