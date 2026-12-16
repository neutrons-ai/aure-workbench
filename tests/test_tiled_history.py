"""`nrw tiled history`: a fit's record on Tiled, version by version.

Tiled keeps the metadata each push replaces. These tests push on the fake
client of `tests/test_tiled_sync.py`, which keeps revisions as Tiled does, and
read them back.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path

import pytest

from nr_workbench.provenance import curation
from nr_workbench.tiled.history import changed_parts

from .test_tiled_analysis import (  # noqa: F401 - fixtures
    A,
    B,
    experiment,
    fitted,
    layout,
    pushed,
    starred,
)
from .test_tiled_pull import colleague, pulled  # noqa: F401 - fixtures
from .test_tiled_sync import (  # noqa: F401 - fixtures
    FakeNode,
    FakeTiled,
    catalogued,
    described,
    facility,
    nrw,
    on_the_facilitys_node,
    tiled,
)

#: Who the fake server takes the login to be.
AS = "someone@ornl.gov (globus)"


def history(project: Path, *args: str):
    return nrw("history", "--root", str(project), *args)


def push_as(monkeypatch: pytest.MonkeyPatch, project: Path, login: str):
    """Push as *login*, the computer login a push records."""
    monkeypatch.setattr(curation, "current_user", lambda: login)
    shown = pushed(project)
    assert shown.exit_code == 0, shown.output
    return shown


def test_each_version_says_who_pushed_it_when_and_what_changed_newest_first(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    """The case it is for: notes changed after a push, and pushed again."""
    directory = fitted(project)
    starred(project)
    push_as(monkeypatch, project, "alice")
    (directory / "NOTES.md").write_text("# Notes\n\nThe oxide is gone.\n")
    push_as(monkeypatch, project, "bob")

    shown = history(project, A[-8:])

    assert shown.exit_code == 0, shown.output
    lines = [line.strip() for line in shown.output.splitlines()]
    assert lines[0].endswith(f"/analysis/S1/{A}: 2 version(s), newest first")
    newest = lines.index("version 2 (now)")
    oldest = lines.index("version 1")
    assert newest < oldest
    assert lines[newest + 1].startswith("pushed ") and lines[newest + 1].endswith(
        f" by bob as {AS}"
    )
    assert lines[newest + 2] == "changed: NOTES.md"
    assert lines[oldest + 1].endswith(f" by alice as {AS}")
    assert lines[oldest + 2] == "replaced 2026-12-01T19:16:50Z"
    assert lines[oldest + 3] == "the first version on Tiled"


def test_diff_prints_what_changed_in_a_file_and_says_when_nothing_did(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    directory = fitted(project)
    starred(project)
    push_as(monkeypatch, project, "alice")
    (directory / "NOTES.md").write_text("# Notes\n\nThe oxide is gone.\n")
    push_as(monkeypatch, project, "alice")

    notes = history(project, A, "--diff", "NOTES.md")
    script = history(project, A, "--diff", "model.py")

    assert notes.exit_code == 0, notes.output
    assert "--- NOTES.md, version 1\n+++ NOTES.md, version 2\n" in notes.output
    assert "+The oxide is gone.\n" in notes.output
    assert script.exit_code == 0, script.output
    assert script.output.rstrip().endswith("model.py is the same in every version.")


def test_diff_takes_only_a_file_a_record_carries(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    shown = history(project, A, "--diff", "manifest.json")

    assert shown.exit_code != 0
    assert "NOTES.md" in shown.output and "model.py" in shown.output


def test_a_push_of_curation_alone_names_its_own_pusher(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    """Unstarred here and pushed by someone else: that version is theirs,
    not the first pusher's."""
    fitted(project)
    starred(project)
    push_as(monkeypatch, project, "alice")
    curation.star(layout(project), A, starred=False)
    push_as(monkeypatch, project, "bob")

    record = experiment[f"analysis/S1/{A}"].metadata
    shown = history(project, A)

    assert (record["pushed_by"], record["pushed_as"]) == ("bob", AS)
    lines = [line.strip() for line in shown.output.splitlines()]
    newest = lines.index("version 2 (now)")
    assert lines[newest + 1].endswith(f" by bob as {AS}")
    assert lines[newest + 2] == "changed: curation, starred"


def test_a_push_records_the_login_and_the_tiled_identity(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    fitted(project)
    starred(project)

    push_as(monkeypatch, project, "alice")

    record = experiment[f"analysis/S1/{A}"].metadata
    assert (record["pushed_by"], record["pushed_as"]) == ("alice", AS)


def test_a_server_that_names_no_one_leaves_the_identity_empty(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    """A server that takes keys alone has no identity to give."""
    tiled.context.server_info.authentication.links = None
    fitted(project)
    starred(project)

    push_as(monkeypatch, project, "alice")
    shown = history(project, A)

    assert experiment[f"analysis/S1/{A}"].metadata["pushed_as"] is None
    assert any(line.strip().endswith(" by alice") for line in shown.output.splitlines())


def test_a_record_pushed_before_identities_were_recorded_still_reads_and_pulls(
    project: Path,
    colleague: Path,
    tiled: FakeTiled,
    experiment: FakeNode,
    monkeypatch,
) -> None:
    fitted(project)
    starred(project)
    push_as(monkeypatch, project, "alice")
    del experiment[f"analysis/S1/{A}"].metadata["pushed_as"]

    shown = history(project, A)
    taken = pulled(colleague, "--fits")

    assert shown.exit_code == 0, shown.output
    assert any(line.strip().endswith(" by alice") for line in shown.output.splitlines())
    assert taken.exit_code == 0, taken.output
    assert (colleague / "samples" / "S1" / "results" / A / "NOTES.md").is_file()


def test_a_fit_not_on_tiled_is_said_so(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    shown = history(project, "cafecafe")

    assert shown.exit_code != 0
    assert "No fit cafecafe" in shown.output and "has not been pushed" in shown.output


def test_a_start_two_fits_share_names_both(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    for fit_id in (A, B):
        fitted(project, fit_id)
        starred(project, fit_id)
    push_as(monkeypatch, project, "alice")

    shown = history(project, "20260930-")

    assert shown.exit_code != 0
    assert f"S1/{A}" in shown.output and f"S1/{B}" in shown.output


def test_changed_parts_names_files_first_and_leaves_out_who_pushed() -> None:
    older = {
        "files": {"NOTES.md": {"text": "a"}, "model.py": {"text": "x"}},
        "curation": {"starred": True},
        "chisq": 1.2,
        "pushed_by": "alice",
        "pushed_as": None,
        "pushed_at": "t1",
    }
    newer = {
        **older,
        "files": {"NOTES.md": {"text": "b"}, "model.py": {"text": "x"}},
        "curation": {"starred": False},
        "assessment": {"bic": 1.0},
        "pushed_by": "bob",
        "pushed_as": AS,
        "pushed_at": "t2",
    }

    assert changed_parts(older, newer) == ["NOTES.md", "assessment", "curation"]
    assert changed_parts(older, {**older, "pushed_by": "carol"}) == []


# --------------------------------------------------------------------------
# A catalog record
# --------------------------------------------------------------------------


def retitled(project: Path, title: str, rev: int = 1) -> None:
    from nr_workbench.experiment.model import SampleChange
    from nr_workbench.experiment.store import ParquetCatalogStore

    ParquetCatalogStore.for_project(project).update(
        samples=[SampleChange("S1", rev, {"title": title})], how="test"
    )


def test_a_samples_versions_say_who_pushed_each_and_which_fields_changed(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    catalogued(project)
    push_as(monkeypatch, project, "alice")
    retitled(project, "Cu/Pt, annealed")
    push_as(monkeypatch, project, "bob")

    shown = history(project, "samples/S1")

    assert shown.exit_code == 0, shown.output
    lines = [line.strip() for line in shown.output.splitlines()]
    assert lines[0].endswith("/context/samples/S1: 2 version(s), newest first")
    newest = lines.index("version 2 (now)")
    assert lines[newest + 1].endswith(f" by bob as {AS}")
    assert lines[newest + 2] == "changed: title", "not its revision, nor who"
    oldest = lines.index("version 1")
    assert lines[oldest + 1].endswith(f" by alice as {AS}")


def test_a_samples_versions_on_the_facilitys_node_name_the_fields_as_nrw_does(
    project: Path, tiled: FakeTiled, monkeypatch
) -> None:
    tiled.context.kept = True
    on_the_facilitys_node(project)
    facility(tiled)
    catalogued(project, fits_to_perform="Fit the SEI.")
    push_as(monkeypatch, project, "alice")
    retitled(project, "Cu/Pt, annealed")
    replanned(project, "Fit the SEI and the Cu.", rev=2)
    push_as(monkeypatch, project, "bob")

    shown = history(project, "samples/S1")

    assert shown.exit_code == 0, shown.output
    lines = [line.strip() for line in shown.output.splitlines()]
    assert lines[0].endswith(
        "neutrons/REF_L/IPTS-00001/context/samples/S1: 2 version(s), newest first"
    )
    newest = lines.index("version 2 (now)")
    assert lines[newest + 2] == "changed: fits_to_perform, title", (
        "not analysis_plan, nor nrw's revision kept apart"
    )


@pytest.mark.parametrize("name", ["measurements/234277-steady", "runs/234277-steady"])
def test_a_measurements_versions_on_the_facilitys_node_are_found_by_either_name(
    project: Path, tiled: FakeTiled, monkeypatch, name: str
) -> None:
    """``measurements/`` as Tiled names it there; ``runs/`` as nrw does, which
    the web page sends."""
    tiled.context.kept = True
    on_the_facilitys_node(project)
    facility(tiled)
    catalogued(project)
    push_as(monkeypatch, project, "alice")

    shown = history(project, name)

    assert shown.exit_code == 0, shown.output
    assert shown.output.splitlines()[0].endswith(
        "/context/measurements/234277-steady: 1 version(s), newest first"
    )


def replanned(project: Path, plan: str, rev: int) -> None:
    from nr_workbench.experiment.model import SampleChange
    from nr_workbench.experiment.store import ParquetCatalogStore

    ParquetCatalogStore.for_project(project).update(
        samples=[SampleChange("S1", rev, {"fits_to_perform": plan})], how="test"
    )


def test_the_experiments_versions_leave_out_those_only_the_header_changed(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    described(project, summary="First.")
    push_as(monkeypatch, project, "alice")
    context = experiment["context"]
    context.replace_metadata(metadata={**context.metadata, "beamline": "BL-4B"})
    described(project, rev=1, summary="Second.")
    push_as(monkeypatch, project, "bob")

    shown = history(project, "experiment", "--diff", "summary")

    assert shown.exit_code == 0, shown.output
    lines = [line.strip() for line in shown.output.splitlines()]
    assert lines[0].endswith("/context, its experiment: 2 version(s), newest first")
    newest = lines.index("version 3 (now)")
    assert lines[newest + 1].endswith(f" by bob as {AS}")
    assert lines[newest + 2] == "changed: summary"
    oldest = lines.index("version 1")
    assert lines[oldest + 1].endswith(f" by alice as {AS}")
    assert lines[oldest + 2].startswith("replaced "), "when the header change did"
    assert [line for line in lines if line in ("-First.", "+Second.")] == [
        "-First.",
        "+Second.",
    ]


def test_a_record_tiled_does_not_hold_or_a_name_that_is_none_is_said_so(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    catalogued(project)
    push_as(monkeypatch, project, "alice")

    missing = history(project, "samples/S9")
    misnamed = history(project, "runs/")

    assert missing.exit_code != 0
    assert "No samples/S9 in " in missing.output
    assert "has not been pushed from this experiment" in missing.output
    assert misnamed.exit_code != 0
    assert "names no catalog record" in misnamed.output
