"""The fit page's History panel: one timeline of what happened to a fit after
it ran, each kept version of its notes with what changed, and Tiled's own
versions on request.

Fits are made as `tests/test_tiled_analysis.py` makes them; Tiled is the fake
of `tests/test_tiled_sync.py`.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from nr_workbench.provenance import changes, curation
from nr_workbench.provenance.index import FitIndex
from nr_workbench.web.history import fit_history

from .test_settings_page_browser import browser, page  # noqa: F401 - fixtures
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


def index(root: Path) -> FitIndex:
    return FitIndex(root / ".nrw" / "index.jsonl")


def timeline(root: Path, fit_id: str = A) -> list[dict[str, Any]]:
    run = index(root).find(fit_id) or {}
    return fit_history(root, index(root).entries(), fit_id, run)


def note(root: Path, directory: Path, text: str) -> None:
    """Append to the notes as `nrw note` does, logged."""
    entry = index(root).find(A) or {}
    with (
        changes.changing(layout(root), entry, directory, changes.HOW_NOTE),
        (directory / "NOTES.md").open("a") as handle,
    ):
        handle.write(text)


def client(root: Path, *, writable: bool = True):
    from nr_workbench.web.app import create_app

    return create_app(root, writable=writable, autostart=False).test_client()


# --------------------------------------------------------------------------
# The push event
# --------------------------------------------------------------------------


def test_a_push_logs_each_fit_it_writes_whole_or_its_curation_alone(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    monkeypatch.setattr(curation, "current_user", lambda: "alice")
    fitted(project)
    starred(project)
    pushed(project)
    curation.star(layout(project), A, starred=False)
    pushed(project)

    pushes = [e for e in index(project).entries() if e["event"] == "tiled-push"]

    assert [(p["who"], p["whole"]) for p in pushes] == [
        ("alice", True),
        ("alice", False),
    ]
    assert pushes[0]["as"] == "someone@ornl.gov (globus)"
    assert pushes[0]["where"].endswith(f"/analysis/S1/{A}")
    assert (
        pushes[0]["at"]
        == experiment[f"analysis/S1/{A}"].revisions[0]["attributes"]["metadata"][
            "pushed_at"
        ]
    )


# --------------------------------------------------------------------------
# The timeline
# --------------------------------------------------------------------------


def test_the_timeline_holds_each_kind_of_event_oldest_first(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    monkeypatch.setattr(curation, "current_user", lambda: "alice")
    directory = fitted(project)
    changes.notice(
        layout(project), index(project), {"fit_id": A, "sample": "S1"}, directory
    )
    with (directory / "NOTES.md").open("a") as handle:
        handle.write("By hand.\n")
    note(project, directory, "Through nrw.\n")
    starred(project)
    curation.promote(layout(project), A, label="final", reason="the answer")
    pushed(project)

    items = timeline(project)

    titles = [item["title"] for item in items]
    assert titles == [
        "fit run",
        "first seen",
        "edited outside nrw",
        "nrw note",
        "starred",
        "promoted to final",
        "pushed to Tiled",
    ]
    outside = items[2]
    assert outside["outside"] and outside["detail"] == "found by alice"
    assert items[5]["detail"] == "the answer"
    assert items[6]["detail"].startswith("the whole record, as someone@ornl.gov")


def test_each_kept_version_shows_what_changed_from_the_one_before(
    project: Path,
) -> None:
    directory = fitted(project)
    (directory / "NOTES.md").write_text("# Notes\n\nFirst words.\n")
    changes.notice(
        layout(project), index(project), {"fit_id": A, "sample": "S1"}, directory
    )
    note(project, directory, "The oxide is gone.\n")

    first, changed = timeline(project)[1:]

    notes = next(f for f in first["files"] if f["name"] == "NOTES.md")
    assert notes["text"] == ["# Notes", "", "First words."] and notes["diff"] is None
    (notes,) = changed["files"]
    added = [d["line"] for d in notes["diff"] if d["kind"] == "add"]
    assert added == ["+The oxide is gone."]


def test_tileds_copy_is_shown_against_yours(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    fitted(project)
    starred(project)
    pushed(project)
    pulled(colleague, "--fits")
    record = experiment[f"analysis/S1/{A}"].metadata
    record["files"]["NOTES.md"] = {"text": "# Notes\n\nBob's reading.\n"}
    record["pushed_by"], record["pushed_at"] = "bob", "2026-12-02T08:00:00Z"
    pulled(colleague, "--fits")

    copy = timeline(colleague)[-1]

    assert copy["tiled"] and copy["title"] == "Tiled's copy differs from yours"
    assert "pushed 2026-12-02T08:00:00Z by bob" in copy["detail"]
    (notes,) = copy["files"]
    assert "+Bob's reading." in [d["line"] for d in notes["diff"]]
    assert notes["diff"][0]["line"].startswith("--- NOTES.md, yours")


def test_a_snapshot_path_outside_a_history_folder_is_not_read(project: Path) -> None:
    """The index is merged from other people's work in git: a path in it is
    read only when it is a kept version in this project."""
    fitted(project)
    secret = project / "secret.md"
    secret.write_text("not for the page")
    for path in ("secret.md", "../outside.md", "/etc/hosts"):
        index(project).append(
            {
                "id": path,
                "fit_id": A,
                "sample": "S1",
                "how": "nrw note",
                "at": "2026-12-01T00:00:00Z",
                "copy": "here",
                "files": {"NOTES.md": {"was": None, "now": "x", "snapshot": path}},
            },
            event="change",
        )

    items = timeline(project)

    assert all(
        f["text"] is None and f["diff"] is None
        for i in items
        for f in i.get("files", [])
    )


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------


def test_the_fit_page_shows_the_history_after_provenance_with_its_diffs(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    directory = fitted(project)
    changes.notice(
        layout(project), index(project), {"fit_id": A, "sample": "S1"}, directory
    )
    note(project, directory, "The oxide is gone.\n")

    page = client(project).get(f"/f/{A}").get_data(as_text=True)
    read_only = client(project, writable=False).get(f"/f/{A}").get_data(as_text=True)

    rail = page[page.index('<aside class="rail">') : page.index("</aside>")]
    assert rail.index("<span>Provenance</span>") < rail.index('id="fit-history"')
    assert rail.index('id="fit-history"') < rail.index("<span>Reproduce</span>")
    assert "<strong>nrw note</strong>" in page
    assert '<span class="diff-line diff-add">+The oxide is gone.</span>' in page
    assert 'id="tiled-history-load"' in page and "static/history.js" in page
    assert 'id="tiled-history-load"' not in read_only, "Tiled is read only for a writer"


# --------------------------------------------------------------------------
# Tiled's versions, on request
# --------------------------------------------------------------------------


def test_tileds_versions_say_whose_notes_each_one_holds(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    fitted(project)
    starred(project)
    pushed(project)
    record = experiment[f"analysis/S1/{A}"]
    record.replace_metadata(
        metadata={**record.metadata, "files": {"NOTES.md": {"text": "# Elsewhere\n"}}}
    )

    answer = client(project).get(f"/api/fits/{A}/tiled-history")

    assert answer.status_code == 200, answer.get_json()
    body = answer.get_json()
    assert body["where"].endswith(f"/analysis/S1/{A}")
    newest, oldest = body["versions"]
    assert newest["current"] and newest["notes"] == {"NOTES.md": "not seen here"}
    assert oldest["notes"] == {"NOTES.md": "yours"}
    assert oldest["changed"] is None and "NOTES.md" in newest["changed"]


def test_tileds_versions_are_refused_by_a_server_others_can_reach(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    fitted(project)

    answer = client(project, writable=False).get(f"/api/fits/{A}/tiled-history")

    assert answer.status_code == 403
    assert "read only from this machine" in answer.get_json()["error"]


@pytest.mark.parametrize(("case", "status"), [("no server", 409), ("not pushed", 404)])
def test_tileds_versions_say_why_there_are_none(
    project: Path, tiled: FakeTiled, experiment: FakeNode, case: str, status: int
) -> None:
    from nr_workbench import env as env_module

    fitted(project)
    if case == "no server":
        env_module.USER_ENV_PATH.write_text("", encoding="utf-8")

    answer = client(project).get(f"/api/fits/{A}/tiled-history")

    assert answer.status_code == status, answer.get_json()
    assert answer.get_json()["error"]


# --------------------------------------------------------------------------
# In a browser
# --------------------------------------------------------------------------


@pytest.mark.integration
def test_in_a_browser_a_diff_opens_and_tileds_versions_load_on_request(
    project: Path, tiled: FakeTiled, experiment: FakeNode, page: Any
) -> None:
    from nr_workbench.web.app import create_app

    from .test_fits_page_browser import serving

    directory = fitted(project)
    starred(project)
    pushed(project)
    note(project, directory, "The oxide is gone.\n")
    pushed(project)

    with serving(create_app(project, autostart=False)) as served:
        page.send("Page.navigate", url=f"{served.url}/f/{A}")
        page.wait_for("document.readyState === 'complete'", what="the fit page")
        diff = "[...document.querySelectorAll('#fit-history details.history-version')].at(-1)"
        assert page.js(f"{diff}.open") is False
        page.js(f"{diff}.querySelector('summary').click()")
        assert page.js(f"{diff}.open") is True
        assert "+The oxide is gone." in page.js(f"{diff}.textContent")

        page.js("document.getElementById('tiled-history-load').click()")
        page.wait_for(
            "document.querySelectorAll('#tiled-history li').length === 2",
            what="Tiled's two versions",
        )
        shown = page.js("document.getElementById('tiled-history').textContent")
        assert "version 2 (now)" in shown and "NOTES.md: yours" in shown
        assert page.errors == []


def test_an_unfilled_template_is_not_shown_as_a_version(project: Path) -> None:
    """Its prompts would read as something someone wrote."""
    directory = fitted(project)
    changes.notice(
        layout(project), index(project), {"fit_id": A, "sample": "S1"}, directory
    )

    (first,) = timeline(project)[1:]

    notes = next(f for f in first["files"] if f["name"] == "NOTES.md")
    assert notes["text"] is None and notes["snapshot"]
