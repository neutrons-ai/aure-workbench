"""The history page: each change to the catalog's records, newest first, from
``experiment/changes.jsonl``; one record's alone with ``?record=``; Tiled's
versions of that record on request; and the clocks that open it.

Tiled is the fake of `tests/test_tiled_sync.py`.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from nr_workbench.experiment import changelog
from nr_workbench.experiment.model import (
    ExperimentChange,
    RunChange,
    RunKey,
    SampleChange,
)
from nr_workbench.experiment.store import ParquetCatalogStore
from nr_workbench.provenance import curation

from .test_settings_page_browser import browser, page  # noqa: F401 - fixtures
from .test_tiled_analysis import experiment, pushed  # noqa: F401 - fixtures
from .test_tiled_sync import (  # noqa: F401 - fixtures
    FakeNode,
    FakeTiled,
    catalogued,
    tiled,
)


@pytest.fixture(autouse=True)
def alice(monkeypatch) -> None:
    monkeypatch.setattr(curation, "current_user", lambda: "alice")


def client(root: Path, *, writable: bool = True):
    from nr_workbench.web.app import create_app

    return create_app(root, writable=writable, autostart=False).test_client()


def rendered(root: Path, query: str = "", **kwargs: Any) -> str:
    answer = client(root, **kwargs).get(f"/history{query}")
    assert answer.status_code == 200
    return answer.get_data(as_text=True)


def save(root: Path, now: str, **changes: Any) -> None:
    ParquetCatalogStore.for_project(root).update(now=now, how="test", **changes)


def entries(html: str) -> list[str]:
    """Each entry's first line, as the page writes it, newest first."""
    body = html[html.index('id="catalog-history"') :]
    return [
        part.split("</div>", 1)[0] for part in body.split('<li class="history-')[1:]
    ]


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------


def test_the_page_lists_each_change_newest_first_with_its_values(
    project: Path,
) -> None:
    save(
        project,
        "2026-12-02T09:00:00Z",
        samples=[SampleChange("S1", 0, {"title": "Cu"})],
    )
    save(
        project,
        "2026-12-02T10:00:00Z",
        samples=[SampleChange("S1", 1, {"title": "Cu/Pt, annealed"})],
    )
    save(
        project,
        "2026-12-02T11:00:00Z",
        runs=[RunChange(RunKey(234277), 0, {"condition": "OCV"})],
    )

    html = rendered(project)

    first, second, third = entries(html)
    assert "2026-12-02T11:00:00Z" in first and "runs/234277-steady" in first
    assert "revision 1 → 2" in second and "samples/S1" in second
    assert "made" in third
    assert '<span class="mono">title</span>: Cu → Cu/Pt, annealed' in html
    assert 'href="/history?record=samples/S1"' in html
    assert "<strong>test</strong> by alice" in html


def test_of_two_saves_in_one_second_the_later_comes_first(project: Path) -> None:
    save(
        project,
        "2026-12-02T09:00:00Z",
        samples=[SampleChange("S1", 0, {"title": "Cu"})],
    )
    save(
        project,
        "2026-12-02T09:00:00Z",
        samples=[SampleChange("S1", 1, {"title": "Pt"})],
    )

    newer, older = entries(rendered(project))

    assert "revision 1 → 2" in newer and "made" in older


def test_a_record_chosen_shows_its_lines_alone_and_links_its_page(
    project: Path,
) -> None:
    save(
        project,
        "2026-12-02T09:00:00Z",
        samples=[SampleChange("S1", 0, {"title": "Cu"})],
    )
    save(
        project,
        "2026-12-02T10:00:00Z",
        runs=[RunChange(RunKey(234277), 0, {"condition": "OCV"})],
    )
    (project / "samples" / "S1").mkdir(parents=True, exist_ok=True)

    sample = rendered(project, "?record=samples/S1")
    run = rendered(project, "?record=runs/234277-steady")

    assert len(entries(sample)) == 1 and "samples/S1" in entries(sample)[0]
    assert '<a class="small" href="/s/S1">its page</a>' in sample
    assert '<option value="samples/S1" selected>' in sample
    assert ">Show</button>" not in sample, "choosing a record is enough"
    assert '<a class="small" href="/experiment">its page</a>' in run


def options(html: str) -> list[tuple[str, list[str]]]:
    """The record picker's groups, each with its records, in order."""
    picker = html[html.index('id="history-record"') : html.index("</select>")]
    return [
        (
            group.split('"', 1)[0],
            [part.split('"', 1)[0] for part in group.split('<option value="')[1:]],
        )
        for group in picker.split('<optgroup label="')[1:]
    ]


def test_every_record_the_catalog_holds_is_offered_grouped(project: Path) -> None:
    save(
        project,
        "2026-12-02T09:00:00Z",
        samples=[SampleChange("S2", 0, {}), SampleChange("S1", 0, {})],
        runs=[
            RunChange(RunKey(234277), 0, {"sample_id": "S1"}),
            RunChange(RunKey(99999), 0, {"sample_id": "S2"}),
        ],
    )
    (project / "experiment" / changelog.CHANGES_FILE).unlink()

    html = rendered(project)

    assert options(html) == [
        ("The experiment", ["experiment"]),
        ("Samples", ["samples/S1", "samples/S2"]),
        ("Runs", ["runs/99999-steady", "runs/234277-steady"]),
    ]


def test_a_record_opened_with_no_lines_yet_is_the_one_chosen(project: Path) -> None:
    html = rendered(project, "?record=runs/234277-steady")

    assert '<option value="runs/234277-steady" selected>' in html
    assert "Nothing recorded yet for runs/234277-steady" in html


def test_a_catalog_that_cannot_be_read_still_shows_the_log(project: Path) -> None:
    save(
        project,
        "2026-12-02T09:00:00Z",
        samples=[SampleChange("S1", 0, {"title": "Cu"})],
    )
    (project / "experiment" / "runs.parquet").write_bytes(b"not parquet")

    html = rendered(project)

    assert len(entries(html)) == 1
    assert ("Samples", ["samples/S1"]) in options(html)


def test_text_on_several_lines_is_shown_as_what_changed(project: Path) -> None:
    save(
        project,
        "2026-12-02T09:00:00Z",
        experiment=ExperimentChange(0, {"notes": "The cell.\nThe electrolyte."}),
    )
    save(
        project,
        "2026-12-02T10:00:00Z",
        experiment=ExperimentChange(1, {"notes": "The cell.\nLiPF6 in EC:DMC."}),
    )

    html = rendered(project, "?record=experiment")

    assert '<summary><span class="mono">notes</span>: what changed</summary>' in html
    assert '<span class="diff-line diff-add">+LiPF6 in EC:DMC.</span>' in html
    assert '<span class="diff-line diff-del">-The electrolyte.</span>' in html


def test_a_pull_says_who_pushed_on_tiled_and_a_push_where_it_wrote(
    project: Path,
) -> None:
    directory = project / "experiment"
    directory.mkdir(exist_ok=True)
    changelog.append(
        directory,
        [
            {
                "at": "2026-12-02T09:00:00Z",
                "who": "alice",
                "how": changelog.HOW_PULL,
                "record": "samples/S1",
                "rev": {"was": 1, "now": 2},
                "fields": {"title": {"was": "Cu", "now": "Cu/Pt"}},
                "pushed_by": "bob",
                "pushed_at": "2026-12-01T18:00:00Z",
                "pushed_as": "bob@ornl.gov (globus)",
            },
            {
                "at": "2026-12-02T10:00:00Z",
                "who": "alice",
                "how": changelog.HOW_PUSH,
                "record": "samples/S1",
                "rev": {"was": 2, "now": 2},
                "fields": {},
                "pushed_as": "alice@ornl.gov (globus)",
                "where": "https://tiled.example/IPTS-1/context/samples/S1",
            },
        ],
    )

    pushed_line, pulled_line = entries(rendered(project))
    html = rendered(project)

    assert "nrw tiled push" in pushed_line and "(revision 2)" in pushed_line
    assert (
        "to https://tiled.example/IPTS-1/context/samples/S1, as alice@ornl.gov (globus)"
        in html
    )
    assert "nrw tiled pull" in pulled_line
    assert (
        "Tiled&#39;s copy, pushed 2026-12-01T18:00:00Z by bob as bob@ornl.gov (globus)"
        in html
    )


def test_lines_that_cannot_be_read_are_counted_and_the_rest_shown(
    project: Path,
) -> None:
    save(
        project,
        "2026-12-02T09:00:00Z",
        samples=[SampleChange("S1", 0, {"title": "Cu"})],
    )
    with (project / "experiment" / changelog.CHANGES_FILE).open("a") as handle:
        handle.write("<<<<<<< HEAD\n")

    html = rendered(project)

    assert "1 line(s) of <code>experiment/changes.jsonl</code>" in html
    assert len(entries(html)) == 1


def test_a_project_with_no_log_says_nothing_is_recorded(project: Path) -> None:
    html = rendered(project)

    assert "Nothing recorded yet" in html
    assert 'id="tiled-history-load"' not in html


def test_the_page_has_no_plots_and_so_no_warning_that_plotly_did_not_load(
    project: Path,
) -> None:
    html = rendered(project)

    assert "cdn.plot.ly" not in html
    assert "typeof Plotly" not in html, "the check that shows the warning"


# --------------------------------------------------------------------------
# Tiled's versions, on request
# --------------------------------------------------------------------------


def test_tileds_versions_of_a_record_say_who_pushed_each_and_what_changed(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    pushed(project)
    save(
        project,
        "2026-12-02T10:00:00Z",
        samples=[SampleChange("S1", 1, {"title": "Cu/Pt, annealed"})],
    )
    pushed(project)

    html = rendered(project, "?record=samples/S1")
    answer = client(project).get("/api/history/tiled?record=samples/S1")

    assert 'data-url="/api/history/tiled?record=samples/S1"' in html
    assert answer.status_code == 200, answer.get_json()
    body = answer.get_json()
    assert body["where"].endswith("/context/samples/S1")
    newest, oldest = body["versions"]
    assert newest["current"] and newest["changed"] == ["title"]
    assert "by alice" in newest["signature"] and oldest["changed"] is None
    assert newest["fields"] == [
        {"name": "title", "was": "Cu/Pt", "now": "Cu/Pt, annealed", "diff": None}
    ]
    made = {field["name"]: field["now"] for field in oldest["fields"]}
    assert made["title"] == "Cu/Pt" and made["sample_id"] == "S1"
    assert "rev" not in made and "pushed_by" not in made


def test_a_versions_text_on_several_lines_is_given_as_what_changed(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    save(
        project,
        "2026-12-02T09:00:00Z",
        experiment=ExperimentChange(0, {"notes": "The cell.\nThe electrolyte."}),
    )
    pushed(project)
    save(
        project,
        "2026-12-02T10:00:00Z",
        experiment=ExperimentChange(1, {"notes": "The cell.\nLiPF6 in EC:DMC."}),
    )
    pushed(project)

    body = client(project).get("/api/history/tiled?record=experiment").get_json()

    (notes,) = body["versions"][0]["fields"]
    lines = [(d["kind"], d["line"]) for d in notes["diff"]]
    assert ("del", "-The electrolyte.") in lines
    assert ("add", "+LiPF6 in EC:DMC.") in lines


def test_tileds_versions_are_offered_and_read_only_from_this_machine(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)

    html = rendered(project, "?record=samples/S1", writable=False)
    answer = client(project, writable=False).get("/api/history/tiled?record=samples/S1")

    assert 'id="tiled-history-load"' not in html
    assert answer.status_code == 403
    assert "read only from this machine" in answer.get_json()["error"]


@pytest.mark.parametrize(
    ("case", "query", "status"),
    [
        ("no record", "", 400),
        ("no server", "?record=samples/S1", 409),
        ("not pushed", "?record=samples/S1", 404),
    ],
)
def test_tileds_versions_say_why_there_are_none(
    project: Path,
    tiled: FakeTiled,
    experiment: FakeNode,
    case: str,
    query: str,
    status: int,
) -> None:
    from nr_workbench import env as env_module

    catalogued(project)
    if case == "no server":
        env_module.USER_ENV_PATH.write_text("", encoding="utf-8")

    answer = client(project).get(f"/api/history/tiled{query}")

    assert answer.status_code == status, answer.get_json()
    assert answer.get_json()["error"]


# --------------------------------------------------------------------------
# The clocks
# --------------------------------------------------------------------------


def test_each_catalog_record_has_a_clock_that_opens_its_history_in_a_new_tab(
    project: Path,
) -> None:
    (project / "samples" / "S1").mkdir(parents=True, exist_ok=True)
    save(
        project,
        "2026-12-02T09:00:00Z",
        samples=[SampleChange("S1", 0, {"title": "Cu"})],
    )

    experiment_page = client(project).get("/experiment").get_data(as_text=True)
    sample_page = client(project).get("/s/S1").get_data(as_text=True)

    def clocks(html: str) -> list[str]:
        return [
            part.split(">", 1)[0] for part in html.split('<a class="history-clock"')[1:]
        ]

    shown = clocks(experiment_page)
    assert len(shown) == 3, "the experiment, the sample editor, the run dialog"
    assert 'href="/history?record=experiment"' in shown[0]
    assert all('target="_blank"' in clock for clock in shown)
    assert {'id="expt-editor-clock"', 'id="expt-run-clock"'} <= {
        part for clock in shown for part in clock.split() if part.startswith("id=")
    }
    (sample_clock,) = clocks(sample_page)
    assert 'href="/history?record=samples/S1"' in sample_clock


# --------------------------------------------------------------------------
# In a browser
# --------------------------------------------------------------------------


@pytest.mark.integration
def test_in_a_browser_each_of_tileds_versions_shows_what_it_changed(
    project: Path, tiled: FakeTiled, experiment: FakeNode, page: Any
) -> None:
    from nr_workbench.web.app import create_app

    from .test_fits_page_browser import serving

    catalogued(project)
    pushed(project)
    save(
        project,
        "2026-12-02T10:00:00Z",
        samples=[SampleChange("S1", 1, {"title": "Cu/Pt, annealed"})],
    )
    pushed(project)

    with serving(create_app(project, autostart=False)) as served:
        page.send("Page.navigate", url=f"{served.url}/history?record=samples/S1")
        page.wait_for(
            "document.getElementById('tiled-history-load') !== null"
            " && document.readyState === 'complete'",
            what="the history page",
        )
        page.js("document.getElementById('tiled-history-load').click()")
        page.wait_for(
            "document.querySelectorAll('#tiled-history li').length === 2",
            what="Tiled's two versions",
        )
        newest = page.js("document.querySelector('#tiled-history li').textContent")
        assert "title: Cu/Pt → Cu/Pt, annealed" in newest
        oldest = page.js(
            "document.querySelectorAll('#tiled-history li')[1].textContent"
        )
        assert "title: Cu/Pt" in oldest and "→" not in oldest
        assert page.js(
            "document.getElementById('offline-warning').classList.contains('d-none')"
        ), "no plots, so no warning that Plotly did not load"
        assert page.errors == []
