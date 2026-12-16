"""Starred and final fits kept in step with Tiled, part by part: curation,
notes and assessment pushed when changed here, offered when changed there,
merged, or resolved; a fit only on Tiled rebuilt only when asked.

Fits are made as `tests/test_tiled_analysis.py` makes them; Tiled is the
fake of `tests/test_tiled_sync.py`; the checks run directly.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nr_workbench.provenance import curation
from nr_workbench.provenance.curation import replay
from nr_workbench.provenance.index import FitIndex
from nr_workbench.tiled.catalog_sync import CONFLICTS, IN_SYNC, UPDATES, CatalogSync

from .test_settings_page_browser import browser, page  # noqa: F401 - fixtures
from .test_tiled_analysis import (  # noqa: F401 - fixtures
    A,
    B,
    experiment,
    fitted,
    layout,
    pushed,
    starred,
)
from .test_tiled_sync import FakeNode, FakeTiled, catalogued, nrw, tiled  # noqa: F401

AS = "someone@ornl.gov (globus)"


@pytest.fixture(autouse=True)
def alice(monkeypatch) -> None:
    monkeypatch.setattr(curation, "current_user", lambda: "alice")


@pytest.fixture(autouse=True)
def every_check_fresh(monkeypatch) -> None:
    from nr_workbench.tiled import catalog_sync

    monkeypatch.setattr(catalog_sync, "FRESH_SECONDS", 0.0)


def syncing(root: Path) -> CatalogSync:
    return CatalogSync(root, enabled=True, autostart=False)


@pytest.fixture
def shared(project: Path, tiled: FakeTiled, experiment: FakeNode) -> CatalogSync:
    """The catalog shared, a fit made and starred, and both pushed."""
    catalogued(project)
    fitted(project)
    starred(project)
    sync = syncing(project)
    assert sync.share()["share_fits"] == [A], "starred before syncing: held back"
    assert sync.share_fits()["state"] == IN_SYNC
    return sync


def record(experiment: FakeNode, fit_id: str = A) -> dict[str, Any]:
    return experiment[f"analysis/S1/{fit_id}"].metadata


def on_tiled(experiment: FakeNode, fit_id: str = A, **fields: Any) -> None:
    """A colleague's push of the fit, as it lands on Tiled."""
    node = experiment[f"analysis/S1/{fit_id}"]
    node.replace_metadata(
        metadata={**node.metadata, **fields, "pushed_by": "bob", "pushed_at": "t2"}
    )


def notes_on_tiled(experiment: FakeNode, text: str, fit_id: str = A) -> None:
    files = dict(record(experiment, fit_id)["files"])
    files["NOTES.md"] = {**files.get("NOTES.md", {}), "text": text}
    on_tiled(experiment, fit_id, files=files)


def notes(project: Path, fit_id: str = A) -> Path:
    return project / "samples" / "S1" / "results" / fit_id / "NOTES.md"


def events(project: Path, kind: str) -> list[dict[str, Any]]:
    index = FitIndex(layout(project).index_file)
    return [e for e in index.entries() if e.get("event") == kind]


# --------------------------------------------------------------------------
# Pushed when changed here
# --------------------------------------------------------------------------


def test_a_starred_fit_is_pushed_whole_by_a_check_signed_and_logged(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    there = record(experiment)

    assert (there["pushed_by"], there["pushed_as"]) == ("alice", AS)
    assert there["curation"]["starred"] is True and there["parameters"]
    assert [e["whole"] for e in events(project, "tiled-push")] == [True]


def test_notes_edited_here_are_pushed_by_the_next_check(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    notes(project).write_text("# Notes\n\nThe oxide is gone.\n")

    status = shared.check()

    assert status["state"] == IN_SYNC, status
    assert "The oxide is gone." in record(experiment)["files"]["NOTES.md"]["text"]


def test_a_fit_unstarred_here_has_its_curation_pushed(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    curation.star(layout(project), A, starred=False)

    shared.check()

    assert record(experiment)["curation"]["starred"] is False
    assert record(experiment)["starred"] is False


# --------------------------------------------------------------------------
# Offered when changed on Tiled, and taken on a pull
# --------------------------------------------------------------------------


def test_notes_changed_on_tiled_are_offered_then_taken_with_yours_kept(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    before = notes(project).read_text()
    notes_on_tiled(experiment, "# Notes\n\nBob's reading.\n")

    status = shared.check()
    result = shared.pull({})

    assert status["state"] == UPDATES
    (update,) = status["updates"]
    assert (update["name"], [f["name"] for f in update["fields"]]) == (
        f"fits/{A}",
        ["NOTES.md"],
    )
    assert result["pulled"] == [f"fits/{A}"]
    assert notes(project).read_text() == "# Notes\n\nBob's reading.\n"
    (change,) = [e for e in events(project, "change") if e["how"] == "nrw tiled pull"]
    kept = project / change["files"]["NOTES.md"]["snapshot"]
    assert "history" in kept.parts and kept.read_text().endswith("Bob's reading.\n")
    assert before != notes(project).read_text()
    assert result["status"]["state"] == IN_SYNC


def test_a_promotion_on_tiled_is_taken_with_its_reason(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    there = record(experiment)["curation"]
    on_tiled(
        experiment,
        curation={
            **there,
            "labels": ["final"],
            "promotions": {"final": {"reason": "Bob: the answer", "who": "bob"}},
        },
        labels=["final"],
    )

    shared.check()
    shared.pull({})

    held = replay(FitIndex(layout(project).index_file).entries()).of(A)
    assert held.labels == ("final",)
    assert held.promotions["final"]["reason"] == "Bob: the answer"


def test_changes_to_different_parts_on_each_side_merge(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    notes(project).write_text("# Notes\n\nMine.\n")
    on_tiled(experiment, assessment={"verdict": "Bob's verdict"})

    status = shared.check()
    result = shared.pull({})

    assert status["state"] == UPDATES
    directory = notes(project).parent
    assert json.loads((directory / "assessment.json").read_text()) == {
        "verdict": "Bob's verdict"
    }
    assert "Mine." in record(experiment)["files"]["NOTES.md"]["text"]
    assert result["pushed"] == [f"fits/{A}"]


@pytest.mark.parametrize(("side", "kept"), [("here", "Mine."), ("tiled", "Bob's.")])
def test_notes_changed_on_both_sides_are_a_conflict_resolved_as_chosen(
    shared: CatalogSync, project: Path, experiment: FakeNode, side: str, kept: str
) -> None:
    notes(project).write_text("Mine.")
    notes_on_tiled(experiment, "Bob's.")

    status = shared.check()
    result = shared.pull(
        {f"fits/{A}": {"NOTES.md": side}},
        seen={f"fits/{A}": {"NOTES.md": "Bob's."}},
        only=[f"fits/{A}"],
    )

    assert status["state"] == CONFLICTS
    assert result["left"] == []
    assert notes(project).read_text() == kept
    assert record(experiment)["files"]["NOTES.md"]["text"] == kept


def test_a_label_tiled_no_longer_gives_a_fit_is_not_taken_from_it_here(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    curation.promote(layout(project), A, reason="mine")
    shared.check()
    there = record(experiment)["curation"]
    on_tiled(experiment, curation={**there, "labels": [], "promotions": {}}, labels=[])

    shared.check()
    result = shared.pull({})

    assert result["left"] == [f"fits/{A}"]
    held = replay(FitIndex(layout(project).index_file).entries()).of(A)
    assert held.labels == ("final",)


# --------------------------------------------------------------------------
# A fit only on Tiled: listed, rebuilt when asked
# --------------------------------------------------------------------------


def test_a_fit_only_on_tiled_is_listed_not_pulled_and_rebuilt_when_asked(
    shared: CatalogSync, project: Path, colleague_fit: str
) -> None:
    status = shared.check()
    pulled = shared.pull({})

    assert status["rebuild"] == [colleague_fit]
    assert f"fits/{colleague_fit}" not in [u["name"] for u in status["updates"]]
    assert pulled["pulled"] == []
    assert not (project / "samples/S1/results" / colleague_fit).exists()

    built = shared.rebuild(colleague_fit)

    assert built["rebuilt"] == [colleague_fit]
    assert (project / "samples/S1/results" / colleague_fit).is_dir()
    assert built["status"]["rebuild"] == []


@pytest.fixture
def colleague_fit(
    project: Path, tmp_path_factory, tiled: FakeTiled, experiment: FakeNode, context
) -> str:
    """Fit B, made and pushed from a colleague's own project of the same
    experiment."""
    from nr_workbench.commands.init_cmd import plan_project_files
    from nr_workbench.project.scaffold import apply_scaffold

    theirs = tmp_path_factory.mktemp("theirs")
    apply_scaffold(theirs, plan_project_files(context))
    (theirs / "nrw.toml").write_text((project / "nrw.toml").read_text())
    fitted(theirs, B)
    starred(theirs, B)
    assert pushed(theirs, "--only", "fits").exit_code == 0
    return B


def test_the_api_rebuilds_a_fit_on_request_and_refuses_one_tiled_lacks(
    shared: CatalogSync, project: Path, colleague_fit: str
) -> None:
    from nr_workbench.web.app import create_app

    page = create_app(project, autostart=False).test_client()

    built = page.post("/api/sync/rebuild", json={"fit": colleague_fit})
    missing = page.post("/api/sync/rebuild", json={"fit": "20260101-000000Z-nope"})

    assert built.status_code == 200, built.get_json()
    assert built.get_json()["rebuilt"] == [colleague_fit]
    assert missing.status_code == 409


# --------------------------------------------------------------------------
# On the command line
# --------------------------------------------------------------------------


def test_sync_and_status_name_each_fit_and_leave_one_only_on_tiled(
    shared: CatalogSync, project: Path, experiment: FakeNode, colleague_fit: str
) -> None:
    notes(project).write_text("Mine.")

    status = nrw("status", "--root", str(project))
    shown = nrw("sync", "--root", str(project), "--yes")

    assert f"↑ fits/{A}  (changed here: NOTES.md)" in status.output
    assert f"+ fits/{colleague_fit}  (on Tiled alone: `nrw tiled pull --fits`" in (
        shown.output
    )
    assert shown.exit_code == 0, shown.output
    assert record(experiment)["files"]["NOTES.md"]["text"] == "Mine."
    assert not (project / "samples/S1/results" / colleague_fit).exists()


@pytest.mark.integration
def test_in_a_browser_a_fit_only_on_tiled_is_rebuilt_from_the_tiled_panel(
    shared: CatalogSync, project: Path, colleague_fit: str, page: Any
) -> None:
    from nr_workbench.web.app import create_app

    from .test_fits_page_browser import serving

    with serving(create_app(project, autostart=False)) as served:
        page.goto(f"{served.url}/experiment")
        page.wait_for(
            "document.getElementById('expt-sync-body').textContent"
            f".includes('{colleague_fit}')",
            what="the fit only on Tiled",
        )
        page.js(
            "[...document.querySelectorAll('#expt-sync-body button')]"
            ".find(b => b.textContent === 'Rebuild here').click()"
        )
        page.wait_for(
            "document.getElementById('expt-message').textContent.includes('Rebuilt')",
            what="the rebuild",
        )

    assert (project / "samples/S1/results" / colleague_fit).is_dir()
    assert page.errors == []


# --------------------------------------------------------------------------
# What the sync must not do
# --------------------------------------------------------------------------


def test_an_unstarred_fit_is_compared_by_its_curation_and_its_notes_are_kept(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    curation.star(layout(project), A, starred=False)
    notes(project).write_text("Mine, after unstarring.")
    assessment = notes(project).parent / "assessment.json"
    assessment.write_text('{"verdict": "mine"}')

    status = shared.check()
    result = shared.pull({})
    shown = nrw("sync", "--root", str(project), "--yes")

    assert status["updates"] == [] and result["pulled"] == []
    assert notes(project).read_text() == "Mine, after unstarring."
    assert json.loads(assessment.read_text()) == {"verdict": "mine"}
    assert record(experiment)["curation"]["starred"] is False
    assert "The catalog and Tiled say the same." in shown.output


def test_a_file_tileds_copy_lacks_is_kept_and_a_replaced_assessment_is_kept_too(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    assessment = notes(project).parent / "assessment.json"
    assessment.write_text('{"verdict": "mine"}')
    shared.check()
    on_tiled(experiment, assessment={"verdict": "Bob's"})
    shared.check()

    shared.pull({})
    on_tiled(experiment, assessment=None, files={})
    shared.check()
    shared.pull({})

    assert json.loads(assessment.read_text()) == {"verdict": "Bob's"}
    assert notes(project).exists(), "not removed for Tiled's copy lacking it"
    kept = [
        e["files"]["assessment.json"]
        for e in events(project, "change")
        if "assessment.json" in e.get("files", {})
    ]
    assert any(
        f.get("snapshot") and "mine" in (project / f["snapshot"]).read_text()
        for f in kept
    )


def test_a_promotion_taken_from_tiled_is_recorded_as_whose_it_was(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    there = record(experiment)["curation"]
    promotion = {"reason": "the answer", "who": "bob", "at": "2026-12-02T08:00:00Z"}
    on_tiled(
        experiment,
        curation={**there, "labels": ["final"], "promotions": {"final": promotion}},
        labels=["final"],
    )
    shared.check()

    shared.pull({})

    held = replay(FitIndex(layout(project).index_file).entries()).of(A)
    taken = held.promotions["final"]
    assert (taken["who"], taken["at"]) == ("bob", "2026-12-02T08:00:00Z")


def test_notes_with_windows_line_ends_settle_after_a_push(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    fitted(project)
    notes(project).write_bytes(b"# Notes\r\n\r\nWritten on Windows.\r\n")
    sync = syncing(project)
    sync.share()
    starred(project)  # after syncing began: pushed by the next check

    sync.check()

    assert sync.check()["updates"] == []
    assert record(experiment)["files"]["NOTES.md"]["text"].endswith("Windows.\r\n")


def test_a_fit_set_aside_here_has_its_curation_pushed(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    curation.discard(layout(project), A, reason="bad alignment")

    shared.check()

    assert record(experiment)["curation"]["discarded"]


def test_a_fit_whose_notes_are_not_text_is_left_out_and_the_rest_still_syncs(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    from nr_workbench.experiment.model import SampleChange
    from nr_workbench.experiment.store import ParquetCatalogStore

    notes(project).write_bytes(b"\xff\xfe not utf-8")
    store = ParquetCatalogStore.for_project(project)
    rev = store.load().samples["S1"].rev
    store.update(samples=[SampleChange("S1", rev, {"title": "Cu, again"})], how="t")

    status = shared.check()

    assert status["state"] == IN_SYNC, status
    assert experiment["context/samples/S1"].metadata["title"] == "Cu, again"


def test_a_push_holds_back_a_fit_changed_on_tiled(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    notes_on_tiled(experiment, "Bob's notes")

    shown = pushed(project, "--only", "fits")

    assert shown.exit_code == 0, shown.output
    assert f"↓ fits/{A}  (changed on Tiled: NOTES.md)" in shown.output
    assert "Held back 1 record(s)" in shown.output
    assert record(experiment)["files"]["NOTES.md"]["text"] == "Bob's notes"


def test_a_push_leaves_a_fit_changed_on_tiled_while_asked(
    shared: CatalogSync, project: Path, experiment: FakeNode, monkeypatch
) -> None:
    import click

    notes(project).write_text("My notes")

    def meanwhile(*args, **kwargs):
        notes_on_tiled(experiment, "Bob's notes")
        return True

    monkeypatch.setattr(click, "confirm", meanwhile)

    shown = nrw("push", "--root", str(project), "--only", "fits")

    assert shown.exit_code == 0, shown.output
    assert "Pushed 0 fit(s)" in shown.output
    assert f"{A}  (changed on Tiled while you were asked" in shown.output
    assert "Held back 1 record(s)" in shown.output
    assert record(experiment)["files"]["NOTES.md"]["text"] == "Bob's notes"


def test_a_record_of_the_fit_under_another_sample_is_not_this_fits(
    shared: CatalogSync, project: Path, experiment: FakeNode
) -> None:
    there = dict(record(experiment))
    there["curation"] = {
        **there["curation"],
        "labels": ["final"],
        "promotions": {"final": {"reason": "elsewhere", "who": "bob"}},
    }
    experiment["analysis"].create_container("S2", metadata={"sample_id": "S2"})
    experiment["analysis/S2"].create_container(A, metadata=there, specs=[])

    shared.check()
    shared.pull({})

    held = replay(FitIndex(layout(project).index_file).entries()).of(A)
    assert held.labels == ()


def test_a_fit_starred_after_syncing_began_is_pushed_without_being_shared(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    fitted(project, B)
    sync = syncing(project)
    sync.share()
    starred(project, B)

    status = sync.check()

    assert status["share_fits"] == []
    assert record(experiment, B)["curation"]["starred"] is True


def test_sync_lists_a_fit_kept_back_with_how_to_share_it(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    fitted(project)
    starred(project)
    syncing(project).share()

    shown = nrw("sync", "--root", str(project), "--yes")

    assert f"↑ fits/{A}  (starred before this project synced, kept back" in (
        shown.output
    )
    assert "analysis" not in experiment.children or not experiment["analysis"].children


def test_a_fits_pull_says_each_fits_own_lines(
    project: Path, tmp_path_factory, tiled: FakeTiled, experiment: FakeNode, context
) -> None:
    """Each new fit's rerun command, not only the last fit's."""
    from nr_workbench.commands.init_cmd import plan_project_files
    from nr_workbench.project.scaffold import apply_scaffold

    from .test_tiled_pull import pulled

    theirs = tmp_path_factory.mktemp("two")
    apply_scaffold(theirs, plan_project_files(context))
    (theirs / "nrw.toml").write_text((project / "nrw.toml").read_text())
    for fit_id in (A, B):
        fitted(theirs, fit_id)
        starred(theirs, fit_id)
    assert pushed(theirs, "--only", "fits").exit_code == 0

    shown = pulled(project, "--fits")

    assert shown.exit_code == 0, shown.output
    assert shown.output.count("nrw fit run --from") == 2, shown.output


# --------------------------------------------------------------------------
# A note's HTML runs no script
# --------------------------------------------------------------------------


def test_every_page_says_which_scripts_may_run(project: Path) -> None:
    from nr_workbench.web.app import create_app

    page = create_app(project, autostart=False).test_client().get("/experiment")

    policy = page.headers["Content-Security-Policy"]
    nonce = policy.split("'nonce-")[1].split("'")[0]
    assert "script-src 'self'" in policy and "object-src 'none'" in policy
    assert f'<script nonce="{nonce}">' in page.get_data(as_text=True)


@pytest.mark.integration
def test_in_a_browser_a_script_in_a_fits_notes_does_not_run(
    shared: CatalogSync, project: Path, page: Any
) -> None:
    from nr_workbench.web.app import create_app

    from .test_fits_page_browser import serving

    notes(project).write_text(
        '# Notes\n\n<img src="x" onerror="document.title = \'ran\'">\n'
    )
    with serving(create_app(project, autostart=False)) as served:
        page.goto(f"{served.url}/f/{A}")
        page.wait_for("document.readyState === 'complete'", what="the fit page")
        assert page.js("document.title") != "ran"
        assert page.js("document.querySelector('img[src=\"x\"]')") is None
        assert "onerror=" in page.js("document.body.textContent"), "shown as text"
    assert page.errors == []
