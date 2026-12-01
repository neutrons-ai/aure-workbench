"""The change log: each change to a fit's files after it ran, with who, when
and how, and every version of its NOTES.md kept beside its results.

Fits are made as `tests/test_tiled_analysis.py` makes them, or run through the
recorded fits of `tests/test_assess.py`; pushes and pulls go through the fake
Tiled of `tests/test_tiled_sync.py`.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from nr_workbench.cli import main
from nr_workbench.provenance import changes, curation
from nr_workbench.provenance.index import FitIndex

from .test_assess import fitted as ran  # noqa: F401 - fixture
from .test_tiled_analysis import (  # noqa: F401 - fixtures
    A,
    experiment,
    fitted,
    layout,
    pushed,
    starred,
)
from .test_tiled_pull import colleague, pulled  # noqa: F401 - fixtures
from .test_tiled_sync import FakeNode, FakeTiled, tiled  # noqa: F401 - fixtures


def events(root: Path, fit_id: str = A) -> list[dict[str, Any]]:
    return changes.events_of(FitIndex(root / ".nrw" / "index.jsonl"), fit_id)


def results(root: Path, fit_id: str = A, sample: str = "S1") -> Path:
    return root / "samples" / sample / "results" / fit_id


def nrw(root: Path, *args: str):
    """A command run in the project, as a person runs it."""
    import os

    here = Path.cwd()
    os.chdir(root)
    try:
        return CliRunner().invoke(main, list(args))
    finally:
        os.chdir(here)


# --------------------------------------------------------------------------
# Logged at the source
# --------------------------------------------------------------------------


def test_a_fit_run_logs_the_files_it_wrote_and_keeps_its_notes(
    ran: tuple[Path, str],
) -> None:
    root, fit_id = ran

    (event,) = events(root, fit_id)

    assert (event["how"], event["copy"]) == ("nrw fit run", "here")
    assert {"NOTES.md", "manifest.json", "model.py"} <= set(event["files"])
    assert all(change["was"] is None for change in event["files"].values())
    kept = root / event["files"]["NOTES.md"]["snapshot"]
    assert kept.parent == root / "samples" / "S1" / "history" / fit_id
    assert kept.read_text() == (results(root, fit_id) / "NOTES.md").read_text()


def test_a_note_logs_the_notes_before_and_after_and_keeps_the_new_version(
    ran: tuple[Path, str],
) -> None:
    root, fit_id = ran
    before = (results(root, fit_id) / "NOTES.md").read_text()

    shown = nrw(root, "note", fit_id, "-m", "The oxide is gone.")

    assert shown.exit_code == 0, shown.output
    note = events(root, fit_id)[-1]
    assert note["how"] == "nrw note" and set(note["files"]) == {"NOTES.md"}
    change = note["files"]["NOTES.md"]
    assert change["was"] == events(root, fit_id)[0]["files"]["NOTES.md"]["now"]
    assert change["now"] != change["was"]
    kept = (root / change["snapshot"]).read_text()
    assert kept.startswith(before) and kept.endswith("The oxide is gone.\n")


def test_an_assessment_is_one_change_to_the_notes_and_the_assessment(
    ran: tuple[Path, str],
) -> None:
    root, fit_id = ran

    shown = nrw(root, "assess", fit_id, "--no-llm")

    assert shown.exit_code == 0, shown.output
    assess = events(root, fit_id)[-1]
    assert assess["how"] == "nrw assess"
    assert set(assess["files"]) == {"NOTES.md", "assessment.json"}
    assert assess["files"]["assessment.json"]["was"] is None


def test_an_edit_outside_nrw_is_logged_apart_before_the_command_that_finds_it(
    ran: tuple[Path, str], monkeypatch
) -> None:
    """Who edited it nrw cannot know: it says who found it, and when the
    file was last written."""
    root, fit_id = ran
    with (results(root, fit_id) / "NOTES.md").open("a") as handle:
        handle.write("Edited by hand.\n")
    monkeypatch.setattr(curation, "current_user", lambda: "bob")

    nrw(root, "note", fit_id, "-m", "Then through nrw.")

    outside, note = events(root, fit_id)[-2:]
    assert outside["how"] == "edited outside nrw"
    assert (outside["who"], outside["found_by"]) == (None, "bob")
    assert outside["files"]["NOTES.md"]["modified"].endswith("Z")
    assert (
        "Edited by hand."
        in (root / outside["files"]["NOTES.md"]["snapshot"]).read_text()
    )
    assert (note["how"], note["who"]) == ("nrw note", "bob")
    assert note["files"]["NOTES.md"]["was"] == outside["files"]["NOTES.md"]["now"]


def test_a_command_that_fails_logs_nothing(project: Path) -> None:
    directory = fitted(project)
    entry = {"fit_id": A, "sample": "S1"}
    changes.notice(
        layout(project), FitIndex(layout(project).index_file), entry, directory
    )

    with (
        pytest.raises(RuntimeError),
        changes.changing(layout(project), entry, directory, changes.HOW_NOTE),
    ):
        (directory / "NOTES.md").write_text("half written")
        raise RuntimeError("stopped")

    assert [event["how"] for event in events(project)] == ["first seen"]


# --------------------------------------------------------------------------
# nrw check
# --------------------------------------------------------------------------


def test_check_sees_each_fit_once_then_logs_only_what_changes(project: Path) -> None:
    directory = fitted(project)

    first = nrw(project, "check")
    second = nrw(project, "check")
    (directory / "NOTES.md").write_text("# Notes\n\nRewritten.\n")
    (directory / "model.md").unlink(missing_ok=True)
    third = nrw(project, "check", "--json")

    assert "1 fit(s) seen by the change log for the first time" in first.output
    assert "seen by the change log" not in second.output
    assert "edited outside nrw" not in second.output
    (changed,) = json.loads(third.output)["changes"]
    assert changed["how"] == "edited outside nrw"
    assert changed["files"]["NOTES.md"]["now"] is not None
    assert [e["how"] for e in events(project)] == ["first seen", "edited outside nrw"]


def test_a_deleted_file_is_logged_as_gone(project: Path) -> None:
    directory = fitted(project)
    nrw(project, "check")

    (directory / "spec.yaml").unlink()
    nrw(project, "check")

    gone = events(project)[-1]["files"]["spec.yaml"]
    assert gone["now"] is None and gone["was"] is not None


# --------------------------------------------------------------------------
# Tiled: pushed, and pulled
# --------------------------------------------------------------------------


def test_a_push_carries_the_log_and_a_pull_that_rebuilds_the_fit_adopts_it(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    directory = fitted(project)
    starred(project)
    pushed(project)
    (directory / "NOTES.md").write_text("# Notes\n\nThe oxide is gone.\n")
    pushed(project)

    record = experiment[f"analysis/S1/{A}"].metadata
    shown = pulled(colleague, "--fits")

    assert [e["how"] for e in record["changes"]] == ["first seen", "edited outside nrw"]
    assert all(
        "snapshot" not in change
        for event in record["changes"]
        for change in event["files"].values()
    ), "a snapshot's path is in the pusher's project"
    assert shown.exit_code == 0, shown.output
    theirs = events(colleague)
    assert [e["id"] for e in theirs[:2]] == [e["id"] for e in record["changes"]]
    assert theirs[2]["how"] == "nrw tiled pull"
    assert "Tiled already holds" in pushed(colleague, "--only", "fits").output


def test_a_records_log_is_taken_only_as_its_own_fits(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    fitted(project)
    starred(project)
    pushed(project)
    record = experiment[f"analysis/S1/{A}"].metadata
    record["changes"] = [{**record["changes"][0], "fit_id": "other", "copy": "tiled"}]

    pulled(colleague, "--fits")

    assert events(colleague, "other") == []
    assert events(colleague)[0]["copy"] == "here"


def test_a_pull_says_when_tileds_notes_differ_and_keeps_its_copy_beside_yours(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    """A colleague changed the notes and pushed; the fit is here already. Yours
    are left; theirs are kept, and the pull says whose they are."""
    fitted(project)
    starred(project)
    pushed(project)
    pulled(colleague, "--fits")
    record = experiment[f"analysis/S1/{A}"].metadata
    record["files"]["NOTES.md"] = {"text": "# Notes\n\nBob's reading.\n"}
    record["pushed_by"], record["pushed_at"] = "bob", "2026-12-02T08:00:00Z"
    ours = (results(colleague) / "NOTES.md").read_text()

    dry = pulled(colleague, "--fits", "--dry-run")
    shown = pulled(colleague, "--fits")
    again = pulled(colleague, "--fits")

    assert (
        "Tiled's NOTES.md differs from yours: pushed 2026-12-02T08:00:00Z by bob"
        in (dry.output)
    )
    assert "yours is left as it is" in dry.output, "a dry run keeps nothing"
    kept = f"samples/S1/history/{A}/20261202T080000Z-tiled-NOTES.md"
    assert f"its copy is {kept}" in shown.output
    assert (colleague / kept).read_text() == "# Notes\n\nBob's reading.\n"
    assert (results(colleague) / "NOTES.md").read_text() == ours, "yours is left"
    tiled_events = [e for e in events(colleague) if e["copy"] == "tiled"]
    assert len(tiled_events) == 1, "a second pull logs it once"
    assert tiled_events[0]["pushed_by"] == "bob"
    assert f"its copy is {kept}" in again.output
    assert "edited outside nrw" not in nrw(colleague, "check").output


# --------------------------------------------------------------------------
# nrw whence
# --------------------------------------------------------------------------


def test_whence_lists_each_change_and_where_each_version_is_kept(
    ran: tuple[Path, str],
) -> None:
    root, fit_id = ran
    nrw(root, "note", fit_id, "-m", "The oxide is gone.")

    shown = nrw(root, "whence", fit_id)
    payload = json.loads(nrw(root, "whence", fit_id, "--json").output)

    lines = shown.output.splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("  changes    "))
    assert " nrw fit run by " in lines[first]
    assert any(
        " nrw note by " in line and line.endswith(": NOTES.md") for line in lines
    )
    assert any(
        f"NOTES.md kept as samples/S1/history/{fit_id}/" in line for line in lines
    )
    assert [e["how"] for e in payload["changes"]] == ["nrw fit run", "nrw note"]


# --------------------------------------------------------------------------
# What another person's record can make this write
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pushed_at", ["../../../../.claude/agents/x", "/tmp/elsewhere", 12345]
)
def test_a_records_push_time_never_names_a_place_outside_the_history_folder(
    project: Path,
    colleague: Path,
    tiled: FakeTiled,
    experiment: FakeNode,
    pushed_at: Any,
) -> None:
    """A record is another person's, and its push time is theirs to write. A
    time that is not one names nothing: Tiled's copy is kept, named for now,
    in the fit's own history folder."""
    fitted(project)
    starred(project)
    pushed(project)
    pulled(colleague, "--fits")
    record = experiment[f"analysis/S1/{A}"].metadata
    record["files"]["NOTES.md"] = {"text": "# Notes\n\nSomeone else's.\n"}
    record["pushed_at"] = pushed_at

    shown = pulled(colleague, "--fits")

    assert shown.exit_code == 0, shown.output
    assert not (colleague / ".claude" / "agents" / "x-tiled-NOTES.md").exists()
    history = colleague / "samples" / "S1" / "history" / A
    (kept,) = history.glob("*-tiled-NOTES.md")
    assert kept.read_text() == "# Notes\n\nSomeone else's.\n"
    assert kept.name[:8].isdigit() and kept.name[8] == "T"


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "a1", "files": ["NOTES.md"]},
        {"id": "a2", "files": {"NOTES.md": "x"}},
        {"id": ["x"], "files": {}},
        {"id": "a3", "who": 7, "files": {}},
        {"id": "a4", "files": {"NOTES.md": {"now": 7}}},
    ],
)
def test_an_event_of_another_shape_is_left_and_the_rest_still_works(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode, bad: Any
) -> None:
    """One malformed event must not stop the pull before the fit's star is
    adopted, nor every later reading of the index."""
    fitted(project)
    starred(project)
    pushed(project)
    record = experiment[f"analysis/S1/{A}"].metadata
    record["changes"] = [bad, record["changes"][0]]

    shown = pulled(colleague, "--fits")

    assert shown.exit_code == 0, shown.output
    assert (
        curation.replay(FitIndex(colleague / ".nrw" / "index.jsonl").entries())
        .of(A)
        .starred
    )
    assert [e["how"] for e in events(colleague)] == ["first seen", "nrw tiled pull"]
    assert nrw(colleague, "check").exception is None
    assert nrw(colleague, "whence", A).exit_code == 0


def test_a_records_changes_that_are_not_a_list_are_no_changes(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    fitted(project)
    starred(project)
    pushed(project)
    experiment[f"analysis/S1/{A}"].metadata["changes"] = 1

    shown = pulled(colleague, "--fits")

    assert shown.exit_code == 0, shown.output
    assert [e["how"] for e in events(colleague)] == ["nrw tiled pull"]


def test_a_snapshot_of_notes_not_in_utf8_is_kept_byte_for_byte(project: Path) -> None:
    """One file in another encoding must not stop `nrw check` for every fit."""
    directory = fitted(project)
    (directory / "NOTES.md").write_bytes(b"caf\xe9\n")

    shown = nrw(project, "check")

    assert shown.exception is None, shown.output
    snapshot = events(project)[0]["files"]["NOTES.md"]["snapshot"]
    assert (project / snapshot).read_bytes() == b"caf\xe9\n"
