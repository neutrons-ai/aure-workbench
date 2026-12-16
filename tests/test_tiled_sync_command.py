"""`nrw tiled sync`, and each record's state in `nrw tiled status`.

The project pushes first, so that both sides have agreed; then each side
changes, on the fake client of `tests/test_tiled_sync.py`.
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
from nr_workbench.experiment.model import RunKey, SampleChange
from nr_workbench.experiment.store import ParquetCatalogStore
from nr_workbench.provenance import curation

from .test_tiled_analysis import experiment, pushed  # noqa: F401 - fixtures
from .test_tiled_sync import (  # noqa: F401 - fixtures
    FACILITYS_RUN,
    REDUCTIONS,
    FakeNode,
    FakeTiled,
    catalogued,
    described,
    facility,
    nrw,
    on_the_facilitys_node,
    tiled,
    titled,
    with_both_runs,
    with_the_facilitys_runs,
)


@pytest.fixture(autouse=True)
def alice(monkeypatch) -> None:
    monkeypatch.setattr(curation, "current_user", lambda: "alice")


def synced(project: Path, *args: str):
    return nrw("sync", "--root", str(project), *args)


def store(root: Path) -> ParquetCatalogStore:
    return ParquetCatalogStore.for_project(root)


def retitle(root: Path, title: str) -> None:
    rev = store(root).load().samples["S1"].rev
    store(root).update(samples=[SampleChange("S1", rev, {"title": title})], how="test")


def changed_on_tiled(experiment: FakeNode, path: str, **fields: Any) -> None:
    node = experiment[f"context/{path}"]
    node.replace_metadata(
        metadata={**node.metadata, **fields, "pushed_by": "bob", "pushed_at": "t2"}
    )


@pytest.fixture
def agreed(project: Path, tiled: FakeTiled, experiment: FakeNode) -> Path:
    """The catalog pushed: both sides agree on every record."""
    catalogued(project)
    assert pushed(project).exit_code == 0
    return project


# --------------------------------------------------------------------------
# nrw tiled sync
# --------------------------------------------------------------------------


def test_sync_of_a_catalog_tiled_does_not_hold_yet_says_push_shares_it(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)

    shown = synced(project, "--yes")

    assert shown.exit_code == 0, shown.output
    assert "`nrw tiled push` shares it" in shown.output
    assert "context" not in experiment.children


def test_sync_of_records_alike_on_both_sides_says_so(agreed: Path) -> None:
    shown = synced(agreed, "--yes")

    assert shown.exit_code == 0, shown.output
    assert "The catalog and Tiled say the same." in shown.output


def test_sync_pushes_what_changed_here_and_takes_what_changed_on_tiled(
    agreed: Path, experiment: FakeNode
) -> None:
    retitle(agreed, "Mine")
    changed_on_tiled(experiment, "runs/234280-steady", condition="CA, theirs")

    shown = synced(agreed, "--yes")

    assert shown.exit_code == 0, shown.output
    assert "↑ samples/S1  (changed here: title)" in shown.output
    assert "↓ runs/234280-steady  (changed on Tiled: condition)" in shown.output
    assert "Pushed 1 record(s); took 1 from Tiled." in shown.output
    assert experiment["context/samples/S1"].metadata["title"] == "Mine"
    assert store(agreed).load().runs[RunKey(234280)].condition == "CA, theirs"
    assert "CA, theirs" in (agreed / "samples/S1/sample.md").read_text()
    again = synced(agreed, "--yes")
    assert "The catalog and Tiled say the same." in again.output


def test_sync_on_the_facilitys_node_pushes_and_takes_as_on_a_projects(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    on_the_facilitys_node(project)
    experiment = facility(tiled, REDUCTIONS)
    catalogued(project)
    assert pushed(project).exit_code == 0
    retitle(project, "Mine")
    changed_on_tiled(experiment, "measurements/234280-steady", condition="CA, theirs")

    shown = synced(project, "--yes")

    assert shown.exit_code == 0, shown.output
    assert "↓ measurements/234280-steady" in shown.output, "named as on Tiled"
    assert "Pushed 1 record(s); took 1 from Tiled." in shown.output
    assert experiment["context/samples/S1"].metadata["title"] == "Mine"
    assert store(project).load().runs[RunKey(234280)].condition == "CA, theirs"


def test_sync_on_the_facilitys_node_takes_a_runs_title_from_the_facility(
    project: Path, tiled: FakeTiled
) -> None:
    """A title given here is the facility's to write: taken over, never
    pushed, never a conflict."""
    tiled.context.kept = True
    on_the_facilitys_node(project)
    experiment = with_the_facilitys_runs(facility(tiled, REDUCTIONS))
    catalogued(project)
    assert pushed(project).exit_code == 0
    titled(project, 234277, title="Mine")

    shown = synced(project, "--yes")

    assert shown.exit_code == 0, shown.output
    assert "↓ measurements/234277-steady  (changed on Tiled: title)" in shown.output
    assert "Pushed 0 record(s); took 1 from Tiled." in shown.output
    assert store(project).load().runs[RunKey(234277)].title == FACILITYS_RUN["title"]
    assert "title" not in experiment["context/measurements/234277-steady"].metadata
    again = synced(project, "--yes")
    assert "The catalog and Tiled say the same." in again.output


def test_a_sync_that_pushes_writes_the_segment_count_into_the_facilitys_records(
    project: Path, tiled: FakeTiled
) -> None:
    """It pushes as `nrw tiled push` does: the count goes with the records."""
    tiled.context.kept = True
    on_the_facilitys_node(project)
    experiment = with_both_runs(tiled)
    catalogued(project)
    assert pushed(project).exit_code == 0
    retitle(project, "Mine")
    titled(project, 234277, segments=2)

    shown = synced(project, "--yes")

    assert shown.exit_code == 0, shown.output
    runs = experiment["context/runs"]
    assert runs["234277"].metadata["measurement"]["segments"] == 2
    assert runs["234278"].metadata["measurement"]["segments"] == 2


# --------------------------------------------------------------------------
# nrw tiled push, over a change on Tiled
# --------------------------------------------------------------------------


@pytest.mark.parametrize("node", ["isaac", "facility"])
def test_a_push_holds_back_a_record_changed_on_tiled_and_says_to_sync(
    project: Path, tiled: FakeTiled, experiment: FakeNode, node: str
) -> None:
    """Written over, a colleague's change would be lost: the rest is pushed."""
    if node == "facility":
        on_the_facilitys_node(project)
        experiment = facility(tiled, REDUCTIONS)
    runs = "measurements" if node == "facility" else "runs"
    catalogued(project)
    assert pushed(project).exit_code == 0
    retitle(project, "Mine")
    changed_on_tiled(experiment, f"{runs}/234280-steady", condition="CA, theirs")

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "0 new, 1 changed, 1 the same, 1 held back" in shown.output
    assert f"↓ {runs}/234280-steady  (changed on Tiled: condition)" in shown.output
    assert "Held back 1 record(s) changed on Tiled" in shown.output
    assert "`nrw tiled sync`" in shown.output
    there = experiment[f"context/{runs}/234280-steady"].metadata
    assert there["condition"] == "CA, theirs"
    assert experiment["context/samples/S1"].metadata["title"] == "Mine"
    assert synced(project, "--yes").exit_code == 0
    assert "Tiled already holds this catalog." in pushed(project).output


def test_a_push_holds_back_a_record_changed_on_both_sides(
    agreed: Path, experiment: FakeNode
) -> None:
    retitle(agreed, "Mine")
    changed_on_tiled(experiment, "samples/S1", title="Bob's")

    shown = pushed(agreed)

    assert shown.exit_code == 0, shown.output
    assert "! samples/S1  (changed on both sides: title)" in shown.output
    assert experiment["context/samples/S1"].metadata["title"] == "Bob's"


def test_with_no_base_a_push_holds_back_each_record_that_differs(
    agreed: Path, experiment: FakeNode
) -> None:
    """Nothing says Tiled's copy did not change."""
    (agreed / ".nrw" / "cache" / "tiled-base.json").unlink()
    retitle(agreed, "Mine")

    shown = pushed(agreed)

    assert "! samples/S1  (differs; nothing says which side changed it: title)" in (
        shown.output
    )
    assert experiment["context/samples/S1"].metadata["title"] == "Cu/Pt"


def test_a_push_holds_back_the_experiments_context_changed_on_tiled(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    described(project, summary="Mine")
    assert pushed(project).exit_code == 0
    head = experiment["context"]
    there = dict(head.metadata)
    head.replace_metadata(
        metadata={**there, "experiment": {**there["experiment"], "summary": "Bob's"}}
    )
    described(project, rev=1, notes="My notes")

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "Held back 1 record(s)" in shown.output
    assert head.metadata["experiment"]["summary"] == "Bob's"


def test_an_overwrite_writes_over_a_change_on_tiled(
    agreed: Path, experiment: FakeNode
) -> None:
    retitle(agreed, "Mine")
    changed_on_tiled(experiment, "samples/S1", title="Bob's")

    shown = pushed(agreed, "--overwrite")

    assert shown.exit_code == 0, shown.output
    assert "held back" not in shown.output.lower()
    assert experiment["context/samples/S1"].metadata["title"] == "Mine"


def test_changes_to_different_fields_on_each_side_are_merged(
    agreed: Path, experiment: FakeNode
) -> None:
    retitle(agreed, "Mine")
    changed_on_tiled(experiment, "samples/S1", description="Bob's description")

    shown = synced(agreed, "--yes")

    assert shown.exit_code == 0, shown.output
    assert "⇅ samples/S1  (changed on both sides, in different fields: merged" in (
        shown.output
    )
    here = store(agreed).load().samples["S1"]
    there = experiment["context/samples/S1"].metadata
    assert (here.title, here.description) == ("Mine", "Bob's description")
    assert (there["title"], there["description"]) == ("Mine", "Bob's description")


def test_a_conflict_is_left_said_and_ends_with_exit_code_1(
    agreed: Path, experiment: FakeNode
) -> None:
    retitle(agreed, "Mine")
    changed_on_tiled(experiment, "samples/S1", title="Bob's")
    changed_on_tiled(experiment, "runs/234280-steady", condition="CA, theirs")

    shown = synced(agreed, "--yes")

    assert shown.exit_code == 1
    assert "! samples/S1  (changed on both sides: title)" in shown.output
    assert "title: here 'Mine', on Tiled \"Bob's\"" in shown.output
    assert "Resolve each on the Experiment page" in shown.output
    assert store(agreed).load().samples["S1"].title == "Mine"
    assert experiment["context/samples/S1"].metadata["title"] == "Bob's"
    assert store(agreed).load().runs[RunKey(234280)].condition == "CA, theirs"


@pytest.mark.parametrize("how", [("--dry-run",), ()])
def test_a_dry_run_or_a_no_writes_nothing(
    agreed: Path, experiment: FakeNode, how: tuple[str, ...]
) -> None:
    retitle(agreed, "Mine")
    changed_on_tiled(experiment, "runs/234280-steady", condition="CA, theirs")

    shown = (
        synced(agreed, *how)
        if how
        else CliRunner().invoke(
            main, ["tiled", "sync", "--root", str(agreed)], input="n\n"
        )
    )

    assert "↑ samples/S1" in shown.output
    assert experiment["context/samples/S1"].metadata["title"] == "Cu/Pt"
    assert store(agreed).load().runs[RunKey(234280)].condition == "CA"


# --------------------------------------------------------------------------
# nrw tiled status
# --------------------------------------------------------------------------


def test_status_says_which_side_changed_each_record(
    agreed: Path, experiment: FakeNode
) -> None:
    retitle(agreed, "Mine")
    changed_on_tiled(experiment, "runs/234280-steady", condition="CA, theirs")

    shown = nrw("status", "--root", str(agreed))
    data = json.loads(nrw("status", "--root", str(agreed), "--json").output)

    assert "↑ samples/S1  (changed here: title)" in shown.output
    assert "↓ runs/234280-steady  (changed on Tiled: condition)" in shown.output
    assert {(s["name"], s["state"]) for s in data["sync"]} == {
        ("samples/S1", "yours"),
        ("runs/234280-steady", "theirs"),
    }


# --------------------------------------------------------------------------
# What is said is what was done
# --------------------------------------------------------------------------


def test_a_record_changed_on_tiled_while_asked_is_not_pushed_and_said_so(
    agreed: Path, experiment: FakeNode, monkeypatch
) -> None:
    import click

    retitle(agreed, "Mine")

    def meanwhile(*args, **kwargs):
        changed_on_tiled(experiment, "samples/S1", title="Bob's")
        return True

    monkeypatch.setattr(click, "confirm", meanwhile)

    shown = nrw("sync", "--root", str(agreed))

    assert shown.exit_code == 1, shown.output
    assert "Pushed 0 record(s)" in shown.output
    assert "Not pushed, changed on Tiled meanwhile: samples/S1." in shown.output
    assert "title: here 'Mine', on Tiled \"Bob's\"" in shown.output
    assert experiment["context/samples/S1"].metadata["title"] == "Bob's"


def test_a_push_leaves_a_record_changed_on_tiled_while_asked_and_says_so(
    agreed: Path, experiment: FakeNode, monkeypatch
) -> None:
    """Checked before the question, a record could change before the write."""
    import click

    retitle(agreed, "Mine")

    def meanwhile(*args, **kwargs):
        changed_on_tiled(experiment, "samples/S1", title="Bob's")
        return True

    monkeypatch.setattr(click, "confirm", meanwhile)

    shown = nrw("push", "--root", str(agreed))

    assert shown.exit_code == 0, shown.output
    assert "Pushed 0 record(s)." in shown.output
    assert (
        "! samples/S1  (changed on Tiled while you were asked: left as Tiled has it)"
    ) in shown.output
    assert "Held back 1 record(s) changed on Tiled" in shown.output
    assert experiment["context/samples/S1"].metadata["title"] == "Bob's"
    again = pushed(agreed)
    assert "! samples/S1  (changed on both sides: title)" in again.output


def test_a_push_leaves_the_experiments_context_changed_on_tiled_while_asked(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    import click

    catalogued(project)
    described(project, summary="Mine")
    assert pushed(project).exit_code == 0
    described(project, rev=1, notes="My notes")
    head = experiment["context"]

    def meanwhile(*args, **kwargs):
        there = dict(head.metadata)
        head.replace_metadata(
            metadata={
                **there,
                "experiment": {**there["experiment"], "summary": "Bob's"},
            }
        )
        return True

    monkeypatch.setattr(click, "confirm", meanwhile)

    shown = nrw("push", "--root", str(project))

    assert shown.exit_code == 0, shown.output
    assert "Pushed 0 record(s)." in shown.output
    assert "! the experiment's context  (changed on Tiled while you were asked" in (
        shown.output
    )
    assert head.metadata["experiment"]["summary"] == "Bob's"
    assert head.metadata["experiment"].get("notes") != "My notes"


def test_an_overwrite_writes_over_a_change_made_while_asked(
    agreed: Path, experiment: FakeNode, monkeypatch
) -> None:
    import click

    retitle(agreed, "Mine")

    def meanwhile(*args, **kwargs):
        changed_on_tiled(experiment, "samples/S1", title="Bob's")
        return True

    monkeypatch.setattr(click, "confirm", meanwhile)

    shown = nrw("push", "--root", str(agreed), "--overwrite")

    assert shown.exit_code == 0, shown.output
    assert "Pushed 1 record(s)." in shown.output
    assert experiment["context/samples/S1"].metadata["title"] == "Mine"


def test_a_difference_with_no_base_is_not_called_a_change_on_both_sides(
    agreed: Path, experiment: FakeNode
) -> None:
    (agreed / ".nrw" / "cache" / "tiled-base.json").unlink()
    changed_on_tiled(experiment, "samples/S1", title="Bob's")

    shown = synced(agreed, "--yes")

    assert shown.exit_code == 1
    assert "! samples/S1  (differs; nothing says which side changed it: title)" in (
        shown.output
    )
    assert "`nrw tiled push --only context --overwrite`" in shown.output


def test_a_record_that_went_back_here_is_said_so(
    agreed: Path, experiment: FakeNode
) -> None:
    import shutil

    tables = agreed / "experiment"
    kept = agreed.parent / "kept"
    shutil.copytree(tables, kept)
    retitle(agreed, "Newer")
    assert synced(agreed, "--yes").exit_code == 0
    for path in kept.glob("*.parquet"):
        shutil.copy(path, tables / path.name)

    shown = nrw("status", "--root", str(agreed))

    assert "! samples/S1  (went back here since both last agreed: title)" in (
        shown.output
    )


def test_a_record_gone_from_tiled_is_listed_and_not_called_the_same(
    agreed: Path, experiment: FakeNode
) -> None:
    del experiment["context/runs"].children["234280-steady"]

    shown = synced(agreed, "--yes")

    assert shown.exit_code == 0, shown.output
    assert "- runs/234280-steady  (gone from Tiled; kept here)" in shown.output
    assert "Nothing to push or take." in shown.output
    assert "say the same" not in shown.output


def test_a_sync_whose_merge_could_not_be_pushed_back_ends_with_exit_code_1(
    agreed: Path, experiment: FakeNode, monkeypatch
) -> None:
    from nr_workbench.tiled import sync as tiled_sync
    from nr_workbench.tiled.server import TiledSyncError

    retitle(agreed, "Mine")
    changed_on_tiled(experiment, "samples/S1", description="Bob's description")

    def down(*args, **kwargs):
        raise TiledSyncError("https://tiled.example did not answer.")

    monkeypatch.setattr(tiled_sync, "push_catalog", down)

    shown = synced(agreed, "--yes")

    assert shown.exit_code == 1
    assert "could not be pushed back" in shown.output
    assert "not on Tiled yet" in shown.output
    assert store(agreed).load().samples["S1"].description == "Bob's description"
