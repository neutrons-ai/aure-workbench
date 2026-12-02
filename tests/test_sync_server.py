"""The catalog kept in step with Tiled while `nrw serve` runs: a check pushes
what changed here only and offers what changed on Tiled; a pull takes it, and
each conflict as the person resolved it.

Tiled is the fake of `tests/test_tiled_sync.py`; the checks are run directly,
not by the background thread.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nr_workbench.experiment.model import RunChange, RunKey, SampleChange
from nr_workbench.experiment.store import ParquetCatalogStore
from nr_workbench.provenance import curation
from nr_workbench.tiled.catalog_sync import (
    CONFLICTS,
    IN_SYNC,
    LOGIN,
    OFF,
    OFFLINE,
    UNSHARED,
    UPDATES,
    CatalogSync,
    SyncRefused,
)

from .test_settings_page_browser import browser, page  # noqa: F401 - fixtures
from .test_tiled_analysis import experiment, pushed  # noqa: F401 - fixtures
from .test_tiled_sync import (  # noqa: F401 - fixtures
    FakeNode,
    FakeTiled,
    catalogued,
    tiled,
)

AS = "someone@ornl.gov (globus)"


@pytest.fixture(autouse=True)
def alice(monkeypatch) -> None:
    monkeypatch.setattr(curation, "current_user", lambda: "alice")


@pytest.fixture(autouse=True)
def every_check_fresh(monkeypatch) -> None:
    """A check here follows the last in the same second: it reads Tiled
    again, as one would a few seconds later."""
    from nr_workbench.tiled import catalog_sync as sync_module

    monkeypatch.setattr(sync_module, "FRESH_SECONDS", 0.0)


def syncing(root: Path) -> CatalogSync:
    return CatalogSync(root, enabled=True, autostart=False)


def store(root: Path) -> ParquetCatalogStore:
    return ParquetCatalogStore.for_project(root)


def retitle(root: Path, title: str, **more: Any) -> None:
    rev = store(root).load().samples["S1"].rev
    store(root).update(
        samples=[SampleChange("S1", rev, {"title": title, **more})], how="test"
    )


def on_tiled(experiment: FakeNode, **fields: Any) -> None:
    """A colleague's push, as it lands on Tiled."""
    sample = experiment["context/samples/S1"]
    sample.replace_metadata(
        metadata={**sample.metadata, **fields, "pushed_by": "bob", "pushed_at": "t2"}
    )


def logged(root: Path) -> list[dict[str, Any]]:
    path = root / "experiment" / "changes.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


# --------------------------------------------------------------------------
# A check
# --------------------------------------------------------------------------


def test_a_check_pushes_what_changed_here_signed_and_logged(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    unshared = syncing(project).check()

    status = syncing(project).share()

    assert unshared["state"] == UNSHARED, "nothing shared unasked"
    assert status["state"] == IN_SYNC, status
    sample = experiment["context/samples/S1"].metadata
    assert (sample["title"], sample["pushed_by"], sample["pushed_as"]) == (
        "Cu/Pt",
        "alice",
        AS,
    )
    pushes = [line for line in logged(project) if line["how"] == "nrw tiled push"]
    assert {line["record"] for line in pushes} >= {"samples/S1", "runs/234277-steady"}

    retitle(project, "Cu/Pt, annealed")
    assert syncing(project).check()["state"] == IN_SYNC
    assert experiment["context/samples/S1"].metadata["title"] == "Cu/Pt, annealed"


def test_a_check_offers_what_changed_on_tiled_and_takes_nothing(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    syncing(project).share()
    on_tiled(experiment, title="Bob's title")

    status = syncing(project).check()

    assert status["state"] == UPDATES
    (update,) = status["updates"]
    assert update["name"] == "samples/S1"
    assert update["fields"] == [
        {"name": "title", "here": "Cu/Pt", "tiled": "Bob's title"}
    ]
    assert store(project).load().samples["S1"].title == "Cu/Pt", "not taken"
    assert experiment["context/samples/S1"].metadata["title"] == "Bob's title"


@pytest.mark.parametrize(
    ("lapsed", "trouble", "state"),
    [
        (True, "Not logged in to https://tiled.example: run `nrw tiled login`.", LOGIN),
        (False, "https://tiled.example did not answer.", OFFLINE),
    ],
)
def test_a_check_says_when_tiled_cannot_be_reached_and_keeps_what_is_here(
    project: Path,
    tiled: FakeTiled,
    experiment: FakeNode,
    monkeypatch,
    lapsed,
    trouble,
    state,
) -> None:
    from nr_workbench.tiled import server as server_module
    from nr_workbench.tiled.server import LoginNeeded, TiledSyncError

    catalogued(project)

    def refuse(*args, **kwargs):
        raise (LoginNeeded if lapsed else TiledSyncError)(trouble)

    monkeypatch.setattr(server_module, "connect", refuse)

    status = syncing(project).check()

    assert (status["state"], status["message"]) == (state, trouble)
    assert store(project).load().samples["S1"].title == "Cu/Pt"


def test_a_project_with_no_tiled_server_is_off(project: Path) -> None:
    assert syncing(project).check()["state"] == OFF


def test_a_server_others_can_reach_does_not_sync(project: Path) -> None:
    sync = CatalogSync(project, enabled=False, autostart=False)

    assert sync.check()["state"] == OFF
    with pytest.raises(SyncRefused):
        sync.pull({})


# --------------------------------------------------------------------------
# A pull
# --------------------------------------------------------------------------


def test_a_pull_takes_tileds_change_and_logs_who_pushed_it(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    sync = syncing(project)
    sync.share()
    on_tiled(experiment, title="Bob's title")
    sync.check()

    result = sync.pull({})

    assert result["pulled"] == ["samples/S1"] and result["pushed"] == []
    assert result["samples"] == ["S1"]
    assert store(project).load().samples["S1"].title == "Bob's title"
    pulled = [line for line in logged(project) if line["how"] == "nrw tiled pull"]
    assert (pulled[-1]["record"], pulled[-1]["pushed_by"]) == ("samples/S1", "bob")
    assert result["status"]["state"] == IN_SYNC


def test_changes_to_different_fields_on_each_side_merge_on_both(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    sync = syncing(project)
    sync.share()
    retitle(project, "Mine")  # saved here, not pushed yet: no check ran
    on_tiled(experiment, description="Bob's description")

    assert sync.check()["state"] == UPDATES
    result = sync.pull({})

    here = store(project).load().samples["S1"]
    there = experiment["context/samples/S1"].metadata
    assert (here.title, here.description) == ("Mine", "Bob's description")
    assert (there["title"], there["description"]) == ("Mine", "Bob's description")
    assert result["pushed"] == ["samples/S1"]


@pytest.mark.parametrize(("side", "title"), [("here", "Mine"), ("tiled", "Bob's")])
def test_a_conflict_is_left_until_resolved_then_written_as_chosen(
    project: Path, tiled: FakeTiled, experiment: FakeNode, side: str, title: str
) -> None:
    catalogued(project)
    sync = syncing(project)
    sync.share()
    retitle(project, "Mine")  # saved here, not pushed yet: no check ran
    on_tiled(experiment, title="Bob's")

    status = sync.check()
    left = sync.pull({})
    resolved = sync.pull(
        {"samples/S1": {"title": side}}, seen={"samples/S1": {"title": "Bob's"}}
    )

    assert status["state"] == CONFLICTS
    (conflict,) = status["conflicts"]
    assert conflict["fields"] == [
        {"name": "title", "here": "Mine", "tiled": "Bob's", "base": "Cu/Pt"}
    ]
    assert left["left"] == ["samples/S1"] and left["pulled"] == []
    assert resolved["left"] == []
    assert store(project).load().samples["S1"].title == title
    assert experiment["context/samples/S1"].metadata["title"] == title
    assert resolved["status"]["state"] == IN_SYNC


def test_resolving_one_conflict_takes_that_record_alone_and_tileds_value_as_seen(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    sync = syncing(project)
    sync.share()
    retitle(project, "Mine")
    on_tiled(experiment, title="Bob's")
    run = experiment["context/runs/234280-steady"]
    run.replace_metadata(metadata={**run.metadata, "condition": "CA, theirs"})
    sync.check()

    moved = sync.pull(
        {"samples/S1": {"title": "tiled"}},
        seen={"samples/S1": {"title": "what Tiled said before"}},
        only=["samples/S1"],
    )

    assert moved["left"] == ["samples/S1"] and moved["pulled"] == []
    assert store(project).load().runs[RunKey(234280)].condition == "CA", "not taken"


def test_a_run_only_on_tiled_is_offered_and_taken(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    sync = syncing(project)
    sync.share()
    experiment["context/runs"].create_container(
        "234299-steady",
        metadata={
            "run": 234299,
            "kind": "steady",
            "sample_id": "S1",
            "measurement": "",
            "condition": "CA",
            "include": True,
            "note": "",
            "title": "S1 run",
            "start_time": "",
        },
        specs=[],
    )

    assert [u["name"] for u in sync.check()["updates"]] == ["runs/234299-steady"]
    sync.pull({})

    entry = store(project).load().runs[RunKey(234299)]
    assert (entry.sample_id, entry.condition) == ("S1", "CA")


# --------------------------------------------------------------------------
# Through the API
# --------------------------------------------------------------------------


def client(root: Path, *, writable: bool = True):
    from nr_workbench.web.app import create_app

    return create_app(root, writable=writable, autostart=False).test_client()


def test_a_save_on_the_page_asks_for_a_check(project: Path, monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(CatalogSync, "notify", lambda self: asked.append(True))

    page = client(project)
    page.put(
        "/api/experiment/context", json={"base_rev": 0, "fields": {"summary": "Why"}}
    )

    assert asked == [True]


def test_the_api_checks_pulls_and_writes_samples_as_a_save_does(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    store(project).update(
        runs=[RunChange(RunKey(234277), 1, {"note": "first"})], how="test"
    )
    page = client(project)
    assert page.post("/api/sync/share", json={}).get_json()["state"] == IN_SYNC
    on_tiled(experiment, description="Bob's description")

    checked = page.post("/api/sync/check", json={}).get_json()
    pulled = page.post("/api/sync/pull", json={"choices": {}})

    assert checked["state"] == UPDATES
    assert pulled.status_code == 200, pulled.get_json()
    body = pulled.get_json()
    assert body["applied"]["samples"] == ["S1"]
    assert "Bob's description" in (project / "samples/S1/sample.md").read_text()
    assert page.get("/api/sync").get_json()["state"] == IN_SYNC


def test_the_api_checks_and_pulls_only_from_this_machine(project: Path) -> None:
    page = client(project, writable=False)

    assert page.post("/api/sync/check").status_code == 403
    assert page.post("/api/sync/pull", json={}).status_code == 403
    assert page.get("/api/sync").get_json()["state"] == OFF


# --------------------------------------------------------------------------
# In a browser
# --------------------------------------------------------------------------


@pytest.mark.integration
def test_in_a_browser_an_update_is_shown_pulled_and_a_conflict_resolved(
    project: Path, tiled: FakeTiled, experiment: FakeNode, page: Any
) -> None:
    from nr_workbench.web.app import create_app

    from .test_fits_page_browser import serving

    catalogued(project)
    badge = "document.querySelector('#nrw-sync .badge').textContent"
    with serving(create_app(project, autostart=False)) as served:
        page.goto(f"{served.url}/experiment")
        page.wait_for(f"{badge} === 'Tiled: not shared yet'", what="the first check")
        page.click("expt-sync-share")
        page.wait_for(f"{badge} === 'Tiled ✓'", what="the catalog shared")
        assert experiment["context/samples/S1"].metadata["pushed_by"] == "alice"

        on_tiled(experiment, title="Bob's title")
        page.js("window.NRWSync.check()")
        page.wait_for(f"{badge} === 'Tiled: 1 update(s)'", what="Tiled's change")
        shown = page.text("expt-sync-body")
        assert "samples/S1 — title: Cu/Pt → Bob's title" in shown
        assert "↓ Tiled" in page.text("expt-samples")
        page.click("expt-sync-pull")
        page.wait_for(f"{badge} === 'Tiled ✓'", what="the pull")
        assert "Took 1 record(s) from Tiled" in page.text("expt-message")
        assert store(project).load().samples["S1"].title == "Bob's title"

        retitle(project, "Mine")
        on_tiled(experiment, title="Bob's again")
        page.js("window.NRWSync.check()")
        page.wait_for(f"{badge} === 'Tiled: 1 conflict(s)'", what="the conflict")
        page.js(
            "[...document.querySelectorAll('#expt-sync-body button')]"
            ".find(b => b.textContent === 'Resolve…').click()"
        )
        page.wait_for(
            "document.getElementById('expt-conflict-dialog').open", what="the dialog"
        )
        page.js("document.getElementById('expt-conflict-0-here').checked = true")
        page.click("expt-conflict-use")
        page.wait_for(f"{badge} === 'Tiled ✓'", what="the resolution")

    assert store(project).load().samples["S1"].title == "Mine"
    assert experiment["context/samples/S1"].metadata["title"] == "Mine"
    assert page.errors == []


# --------------------------------------------------------------------------
# What a check or a pull must not do
# --------------------------------------------------------------------------


def test_a_push_leaves_a_record_changed_on_tiled_since_the_check_read_it(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    from nr_workbench.tiled import data as data_module

    catalogued(project)
    sync = syncing(project)
    sync.share()
    retitle(project, "Mine")
    real = data_module.reduced_by_run

    def meanwhile(node):
        on_tiled(experiment, title="Bob's, just now")  # lands mid-check
        return real(node)

    monkeypatch.setattr(data_module, "reduced_by_run", meanwhile)
    sync.check()
    monkeypatch.setattr(data_module, "reduced_by_run", real)

    assert experiment["context/samples/S1"].metadata["title"] == "Bob's, just now"
    assert sync.check()["state"] == CONFLICTS


def test_a_catalog_that_went_back_is_not_pushed_over_tiled(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    import shutil

    catalogued(project)
    sync = syncing(project)
    sync.share()
    tables = project / "experiment"
    kept = project.parent / "kept"
    shutil.copytree(tables, kept)
    retitle(project, "Newer")
    sync.check()
    assert experiment["context/samples/S1"].metadata["title"] == "Newer"
    for path in kept.glob("*.parquet"):
        shutil.copy(path, tables / path.name)  # git checkout of the older tables

    status = sync.check()

    assert experiment["context/samples/S1"].metadata["title"] == "Newer"
    assert status["state"] == CONFLICTS
    (conflict,) = status["conflicts"]
    assert conflict["fields"][0]["here"] == "Cu/Pt"


def test_a_pull_whose_push_fails_says_what_it_took_and_still_writes_samples(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    from nr_workbench.tiled import sync as tiled_sync
    from nr_workbench.tiled.server import TiledSyncError

    catalogued(project)
    store(project).update(
        runs=[RunChange(RunKey(234277), 1, {"note": "first"})], how="test"
    )
    page = client(project)
    page.post("/api/sync/share", json={})
    retitle(project, "Mine")
    on_tiled(experiment, description="Bob's description")

    def down(*args, **kwargs):
        raise TiledSyncError("https://tiled.example did not answer.")

    monkeypatch.setattr(tiled_sync, "push_catalog", down)
    answer = page.post("/api/sync/pull", json={"choices": {}})

    assert answer.status_code == 200, answer.get_json()
    body = answer.get_json()
    assert body["pulled"] == ["samples/S1"] and "did not answer" in body["push_error"]
    assert store(project).load().samples["S1"].description == "Bob's description"
    assert body["applied"]["samples"] == ["S1"]
    assert "Bob's description" in (project / "samples/S1/sample.md").read_text()


def test_a_check_or_a_pull_is_sent_as_json_or_refused(project: Path) -> None:
    page = client(project)

    for path in ("/api/sync/check", "/api/sync/share", "/api/sync/pull"):
        answer = page.post(path, data="x", content_type="text/plain")
        assert answer.status_code == 415, path


def test_an_outage_reads_as_offline_without_a_traceback(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch, caplog
) -> None:
    import httpx

    from nr_workbench.tiled import context as context_module

    catalogued(project)

    def down(node, tree=None):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(context_module, "read_remote", down)

    status = syncing(project).check()

    assert status["state"] == OFFLINE
    assert "did not answer" in status["message"]
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_a_check_asked_while_one_runs_is_answered_by_it_at_once(
    project: Path,
) -> None:
    sync = syncing(project)
    sync._lock.acquire()
    try:
        status = sync.check(force=True)
    finally:
        sync._lock.release()

    assert status["message"] == "Not checked yet."
