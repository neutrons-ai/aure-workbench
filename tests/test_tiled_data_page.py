"""The Experiment page's "On Tiled" panel: what `nrw serve`'s check counts of
the reduced files Tiled holds, the listing and the pull the page asks for, and
the panel in a browser.

Tiled is the fake of `tests/test_tiled_sync.py`, holding the facility's
reduced files of `tests/test_tiled_data.py`; the checks are run directly, not
by the background thread.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from nr_workbench.experiment.model import RunChange, RunKey
from nr_workbench.experiment.store import ParquetCatalogStore
from nr_workbench.tiled.catalog_sync import IN_SYNC, UNSHARED, CatalogSync
from nr_workbench.tiled.manifest import manifest_path

from .test_settings_page_browser import browser, page  # noqa: F401 - fixtures
from .test_tiled_data import A1, S1, S2, S3, held, rebuilt_file  # noqa: F401
from .test_tiled_sync import FakeTiled, catalogued, tiled  # noqa: F401 - fixtures

B1 = "REFL_234280_1_234280_autoreduction.dat"


@pytest.fixture(autouse=True)
def every_check_fresh(monkeypatch) -> None:
    """A check here follows the last in the same second: it reads Tiled
    again, as one would a few seconds later."""
    from nr_workbench.tiled import catalog_sync as sync_module

    monkeypatch.setattr(sync_module, "FRESH_SECONDS", 0.0)


def syncing(root: Path) -> CatalogSync:
    return CatalogSync(root, enabled=True, autostart=False)


def client(root: Path, *, writable: bool = True):
    from nr_workbench.web.app import create_app

    return create_app(root, writable=writable, autostart=False).test_client()


def excluded(project: Path, run: int) -> None:
    ParquetCatalogStore.for_project(project).update(
        runs=[RunChange(RunKey(run), 0, {"include": False})], how="test"
    )


def by_run(found: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {m["run"]: m for m in found["measurements"]}


def names(folder: Path) -> list[str]:
    """The data folder's files, its own hidden ones aside."""
    return sorted(p.name for p in folder.iterdir() if not p.name.startswith("."))


# --------------------------------------------------------------------------
# The check counts them
# --------------------------------------------------------------------------


def test_a_check_counts_the_measurements_new_here_and_keeps_the_manifest(
    project: Path, held: Path
) -> None:
    status = syncing(project).check()

    assert status["state"] == UNSHARED, "the catalog's state, apart"
    assert status["data"] == {"new": 2, "rebuilt": 0, "re_reduced": 0}
    kept = json.loads(manifest_path(project).read_text())
    assert [m["run"] for m in kept["measurements"]] == [234277, 234280]


def test_a_check_counts_rebuilt_and_re_reduced_measurements(
    project: Path, held: Path
) -> None:
    (held / S1).write_bytes(b"s1")
    (held / S2).write_bytes(b"s2 first")
    (held / S3).write_bytes(rebuilt_file())
    (held / B1).write_bytes(b"b1")

    assert syncing(project).check()["data"] == {"new": 0, "rebuilt": 1, "re_reduced": 0}

    (held / S3).write_bytes(b"s3")
    assert syncing(project).check()["data"] == {"new": 0, "rebuilt": 0, "re_reduced": 1}


def test_an_excluded_measurement_is_not_counted(project: Path, held: Path) -> None:
    excluded(project, 234280)

    assert syncing(project).check()["data"]["new"] == 1


def test_reduced_files_that_cannot_be_read_leave_the_catalogs_check(
    project: Path, held: Path, monkeypatch
) -> None:
    from nr_workbench.tiled import manifest

    def broken(*_args: Any, **_kwargs: Any):
        raise RuntimeError("the node answered nonsense")

    monkeypatch.setattr(manifest, "read_runs", broken)

    status = syncing(project).check()

    assert status["state"] == UNSHARED
    assert "the node answered nonsense" in status["data"]["error"]


def test_a_share_asked_while_the_list_is_read_is_done(
    project: Path, held: Path, monkeypatch
) -> None:
    from nr_workbench.tiled import manifest

    catalogued(project)
    reading, go_on = threading.Event(), threading.Event()
    read_runs = manifest.read_runs

    def slow(*args: Any, **kwargs: Any):
        if threading.current_thread().name == "listing":
            reading.set()
            go_on.wait(10)
        return read_runs(*args, **kwargs)

    monkeypatch.setattr(manifest, "read_runs", slow)
    sync = syncing(project)
    listing = threading.Thread(target=sync.data, name="listing")
    listing.start()
    try:
        assert reading.wait(10)
        status = sync.share()
    finally:
        go_on.set()
        listing.join(10)

    assert status["state"] == IN_SYNC, status["message"]


# --------------------------------------------------------------------------
# The listing and the pull, through the API
# --------------------------------------------------------------------------


def test_the_listing_gives_each_measurement_with_its_catalog_record(
    project: Path, held: Path
) -> None:
    excluded(project, 234280)

    answer = client(project).get("/api/tiled/data")

    assert answer.status_code == 200, answer.get_json()
    found = by_run(answer.get_json())
    assert (found[234277]["state"], found[234277]["include"], found[234277]["rev"]) == (
        "new",
        True,
        0,
    )
    assert (found[234280]["include"], found[234280]["rev"]) == (False, 1)


def test_the_listing_takes_the_commands_filters(project: Path, held: Path) -> None:
    page = client(project)

    named = by_run(page.get("/api/tiled/data?reduction=autoreduction").get_json())
    combined = page.get("/api/tiled/data?combined=1").get_json()

    assert named[234277]["reduction"] == "autoreduction"
    assert combined["combined"] is True
    assert page.get("/api/tiled/data?reduction=other").status_code == 400
    assert page.get("/api/tiled/data?combined=yes").status_code == 400


def test_a_pull_copies_the_measurement_a_run_is_of_and_says_what_it_did(
    project: Path, held: Path
) -> None:
    answer = client(project).post("/api/tiled/data/pull", json={"runs": [234278]})

    assert answer.status_code == 200, answer.get_json()
    body = answer.get_json()
    assert names(held) == [S1, S2, S3]
    assert (held / S2).read_bytes() == b"s2 again", "the newest reduction"
    assert f"  + {S2}" in body["said"]
    assert body["status"]["data"]["new"] == 1


def test_a_second_reduction_waits_for_the_persons_word(
    project: Path, held: Path
) -> None:
    page = client(project)
    for name, data in ((S1, b"s1"), (S2, b"s2 again"), (S3, b"s3")):
        (held / name).write_bytes(data)
    asked = {"runs": [234277], "reduction": "autoreduction"}

    refused = page.post("/api/tiled/data/pull", json=asked)

    assert refused.status_code == 409
    (warned,) = refused.get_json()["second"]
    assert "_partial.txt files are here" in warned
    assert not (held / A1).exists(), "nothing copied"

    taken = page.post("/api/tiled/data/pull", json={**asked, "yes": True})

    assert taken.status_code == 200, taken.get_json()
    assert (held / A1).read_bytes() == b"a1"


def test_replace_moves_a_rebuilt_file_aside_and_copies_tileds(
    project: Path, held: Path
) -> None:
    (held / S3).write_bytes(rebuilt_file())

    answer = client(project).post(
        "/api/tiled/data/pull", json={"runs": [234279], "replace_rebuilt": True}
    )

    assert answer.status_code == 200, answer.get_json()
    assert (held / S3).read_bytes() == b"s3"
    assert (held / ".rebuilt" / S3).read_bytes() == rebuilt_file()


def test_a_run_tiled_holds_nothing_of_is_refused(project: Path, held: Path) -> None:
    answer = client(project).post("/api/tiled/data/pull", json={"runs": [999999]})

    assert answer.status_code == 409
    assert "Tiled holds no reduced file of run(s) 999999" in answer.get_json()["error"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"runs": []},
        {"runs": ["234277"]},
        {"runs": [True]},
        {"runs": [234277], "reduction": "other"},
        {"runs": [234277], "combined": "yes"},
        {"runs": [234277], "replace_rebuilt": 1},
        {"runs": [234277], "yes": "yes"},
    ],
)
def test_a_pull_asked_wrongly_is_refused(project: Path, held: Path, body: dict) -> None:
    assert client(project).post("/api/tiled/data/pull", json=body).status_code == 400
    assert names(held) == []


def test_the_listing_and_the_pull_are_only_for_this_machine(
    project: Path, held: Path
) -> None:
    page = client(project, writable=False)

    assert page.get("/api/tiled/data").status_code == 403
    assert page.post("/api/tiled/data/pull", json={"runs": [234277]}).status_code == 403
    assert (
        client(project).post("/api/tiled/data/pull", data="runs=234277").status_code
        == 415
    )


def test_a_measurement_not_here_is_excluded_in_the_catalog(
    project: Path, held: Path
) -> None:
    page = client(project)

    saved = page.put(
        "/api/experiment/runs",
        json={
            "changes": [{"run": "234280", "base_rev": 0, "fields": {"include": False}}]
        },
    )

    assert saved.status_code == 200, saved.get_json()
    entry = ParquetCatalogStore.for_project(project).load().runs[RunKey(234280)]
    assert entry.include is False
    assert by_run(page.get("/api/tiled/data").get_json())[234280]["include"] is False


# --------------------------------------------------------------------------
# In a browser
# --------------------------------------------------------------------------

BADGE = "document.querySelector('#nrw-sync .badge').textContent"


def tick(page: Any, run: int) -> None:
    page.js(f"document.getElementById('expt-tiled-tick-{run}').click()")


def row_shown(run: int) -> str:
    return f"document.getElementById('expt-tiled-row-{run}') !== null"


@pytest.mark.integration
def test_in_a_browser_a_measurement_is_pulled_and_another_excluded(
    project: Path, held: Path, page: Any
) -> None:
    from nr_workbench.web.app import create_app

    from .test_fits_page_browser import serving

    with serving(create_app(project, autostart=False)) as served:
        page.goto(f"{served.url}/experiment")
        page.wait_for(
            f"{BADGE} === 'Tiled: not shared yet · 2 new measurement(s)'",
            what="the new measurements counted",
        )
        page.wait_for(row_shown(234277) + " && " + row_shown(234280), what="the list")
        assert "2 measurement(s) on Tiled: 2 new" in page.text("expt-tiled-state")

        tick(page, 234280)
        page.click("expt-tiled-pull")
        page.wait_for(f"!({row_shown(234280)})", what="the pull")
        assert (held / B1).read_bytes() == b"b1"
        assert f"+ {B1}" in page.text("expt-tiled-said")
        page.wait_for(
            f"{BADGE} === 'Tiled: not shared yet · 1 new measurement(s)'",
            what="the count after the pull",
        )

        tick(page, 234277)
        page.click("expt-tiled-exclude")
        page.wait_for(
            "document.getElementById('expt-tiled-row-234277').textContent"
            ".includes('excluded')",
            what="the exclusion",
        )
        page.js("window.NRWSync.check()")
        page.wait_for(f"{BADGE} === 'Tiled: not shared yet'", what="none counted")

    entry = ParquetCatalogStore.for_project(project).load().runs[RunKey(234277)]
    assert entry.include is False
    assert not (held / S1).exists(), "an excluded measurement is not pulled"
    assert page.errors == []


@pytest.mark.integration
def test_in_a_browser_a_second_reduction_is_copied_only_once_confirmed(
    project: Path, held: Path, page: Any
) -> None:
    from nr_workbench.web.app import create_app

    from .test_fits_page_browser import serving

    (held / S3).write_bytes(rebuilt_file())
    with serving(create_app(project, autostart=False)) as served:
        page.goto(f"{served.url}/experiment")
        page.wait_for(row_shown(234277), what="the list")
        assert "rebuilt here" in page.text("expt-tiled-row-234277")

        tick(page, 234277)
        page.click("expt-tiled-replace")
        page.wait_for(f"!({row_shown(234277)})", what="the replace")
        assert (held / S3).read_bytes() == b"s3"
        assert (held / ".rebuilt" / S3).read_bytes() == rebuilt_file()

        page.js(
            "const pick = document.getElementById('expt-tiled-reduction');"
            "pick.value = 'autoreduction'; pick.dispatchEvent(new Event('change'))"
        )
        page.wait_for(row_shown(234277), what="the other reduction listed")
        tick(page, 234277)
        page.click("expt-tiled-pull")
        page.wait_for(
            "!document.getElementById('expt-tiled-second').classList.contains('d-none')",
            what="the question",
        )
        assert "_partial.txt files are here" in page.text("expt-tiled-second")
        assert not (held / A1).exists()
        page.click("expt-tiled-second-yes")
        page.wait_for(f"!({row_shown(234277)})", what="the second reduction copied")

    assert (held / A1).read_bytes() == b"a1"
    assert page.errors == []
