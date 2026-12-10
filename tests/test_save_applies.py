"""Saving on the Experiment page is the only step: each save writes the
catalog and, at once, the samples it touched; a run that settles later is
copied as it settles; what apply leaves alone is listed for the person.

The project and the app are `tests/test_experiment_web.py`'s: a folder of
three settled runs, 234283 with one of its three segments so far.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import time
from pathlib import Path

from nr_workbench.experiment.store import ParquetCatalogStore

from .experiment_fixtures import write_autoreduced
from .test_experiment_web import (  # noqa: F401 - fixtures
    app,
    assign,
    expt,
    make_app,
    put_sample,
    recorded,
    writer,
)


def steady(root: Path, sample: str = "Sample6") -> list[str]:
    folder = root / "samples" / sample / "data" / "steady"
    return sorted(p.name for p in folder.glob("REFL_*")) if folder.is_dir() else []


def move(writer, run: int, sample: str, base_rev: int):
    return writer.put(
        "/api/experiment/runs",
        json={
            "changes": [
                {"run": run, "base_rev": base_rev, "fields": {"sample_id": sample}}
            ]
        },
    )


# --------------------------------------------------------------------------
# A save writes the samples it touched
# --------------------------------------------------------------------------


def test_assigning_a_run_copies_it_and_writes_sample_md_at_once(
    app, writer, expt: Path
) -> None:
    response = assign(writer, app)

    assert response.status_code == 200, response.get_json()
    applied = response.get_json()["applied"]
    assert applied["samples"] == ["Sample6"] and applied["error"] is None
    assert applied["sample_md"] == {"Sample6": "create"}
    assert len(steady(expt)) == 3
    assert "| 234277 |" in (expt / "samples/Sample6/sample.md").read_text()
    plan = writer.get("/api/experiment/apply").get_json()
    assert plan["to_write"] == [] and plan["left"] == []


def test_a_sample_saved_writes_its_sample_md(app, writer, expt: Path) -> None:
    assign(writer, app)

    response = put_sample(writer, app, base_rev=0, fields={"description": "Cu on Si."})

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["applied"]["sample_md"] == {"Sample6": "upgrade"}
    assert "Cu on Si." in (expt / "samples/Sample6/sample.md").read_text()


def test_a_run_moved_to_another_sample_is_moved_out_of_one_and_into_the_other(
    app, writer, expt: Path
) -> None:
    assign(writer, app)
    # Kept in the catalog by its own record once its only run has gone.
    put_sample(writer, app, base_rev=0, fields={"title": "Cu"})

    response = move(writer, 234277, "Sample7", base_rev=1)

    applied = response.get_json()["applied"]
    assert applied["samples"] == ["Sample6", "Sample7"]
    assert steady(expt) == [] and len(steady(expt, "Sample7")) == 3
    assert list((expt / "samples/Sample6/data/excluded/234277").glob("REFL_*"))


def test_a_sample_md_edited_by_hand_is_kept_and_left_for_the_person(
    app, writer, expt: Path
) -> None:
    assign(writer, app)
    path = expt / "samples/Sample6/sample.md"
    path.write_text(path.read_text() + "\nMy own words.\n")

    response = put_sample(writer, app, base_rev=0, fields={"description": "Cu on Si."})

    applied = response.get_json()["applied"]
    assert "My own words." in path.read_text()
    assert "Cu on Si." in (path.parent / "sample.md.nrw-new").read_text()
    (left,) = applied["left"]
    assert (left["sample"], left["name"], left["action"]) == (
        "Sample6",
        "sample.md",
        "drifted",
    )
    plan = writer.get("/api/experiment/apply").get_json()
    assert plan["to_write"] == [], "nothing to write: it is the person's to decide"
    assert [item["name"] for item in plan["left"]] == ["sample.md"]


def test_the_experiments_context_saved_writes_nothing_in_samples(
    app, writer, expt: Path
) -> None:
    before = sorted(p.relative_to(expt) for p in (expt / "samples").rglob("*"))

    response = writer.put(
        "/api/experiment/context", json={"base_rev": 0, "fields": {"summary": "Why"}}
    )

    assert response.status_code == 200
    assert "applied" not in response.get_json()
    assert sorted(p.relative_to(expt) for p in (expt / "samples").rglob("*")) == before


# --------------------------------------------------------------------------
# When the save cannot reach samples/
# --------------------------------------------------------------------------


def test_a_save_that_cannot_reach_samples_is_kept_said_and_written_later(
    app, writer, expt: Path, monkeypatch
) -> None:
    from nr_workbench.bounded import TimedOut
    from nr_workbench.experiment.live import LiveInventory

    data = app.config["NRW_EXPERIMENT"]

    def no_answer(self, timeout):
        raise TimedOut("A poll of the data source has been running too long.")

    with monkeypatch.context() as patch:
        patch.setattr(LiveInventory, "scan_fresh", no_answer)
        response = assign(writer, app)

    assert response.status_code == 200, response.get_json()
    assert "running too long" in response.get_json()["applied"]["error"]
    catalog = ParquetCatalogStore.for_project(expt).load()
    assert catalog.runs[next(iter(catalog.runs))].sample_id == "Sample6"
    assert steady(expt) == []
    assert writer.get("/api/experiment/apply").get_json()["to_write"] == ["Sample6"]

    data._apply_complete(data.live.scan_once())  # the poller, once it answers

    assert len(steady(expt)) == 3


def test_a_command_s_assignment_is_left_for_write_it_now(
    app, writer, expt: Path
) -> None:
    recorded(expt)

    plan = writer.get("/api/experiment/apply").get_json()
    response = writer.post("/api/experiment/apply", json={"plan_id": plan["plan_id"]})

    assert plan["to_write"] == ["Sample6"]
    assert response.status_code == 200
    assert len(steady(expt)) == 3


# --------------------------------------------------------------------------
# A segment that lands later
# --------------------------------------------------------------------------


def test_a_segment_landing_after_its_run_was_copied_is_copied_by_the_poller(
    app, writer, expt: Path
) -> None:
    """The run is complete before and after; its files changing is what the
    poller applies on."""
    from nr_workbench.project.config import load_config

    folder = Path(load_config(expt).raw["experiment"]["source"]["location"])
    first = write_autoreduced(folder, 234290, [1, 2], planned=3)  # just landed
    data = app.config["NRW_EXPERIMENT"]
    data._apply_complete(data.live.scan_once())  # the poller's first look

    response = assign(writer, app, run=234290)

    assert response.status_code == 200, response.get_json()
    assert steady(expt) == [p.name for p in sorted(first)], "copied on save"
    third = write_autoreduced(folder, 234290, [3], planned=3)
    data._apply_complete(data.live.scan_once())

    assert steady(expt) == [p.name for p in sorted(first + third)]


def test_a_run_the_poller_first_finds_complete_is_only_noted(
    app, writer, expt: Path
) -> None:
    """What was left unapplied before the page was served is not written by
    the poller: a save, or Write it now, writes it."""
    recorded(expt)
    data = app.config["NRW_EXPERIMENT"]

    data._apply_complete(data.live.scan_once())

    assert steady(expt) == []


def test_a_read_only_server_writes_nothing_as_runs_become_complete(expt: Path) -> None:
    app = make_app(expt, writable=False)

    assert app.config["NRW_EXPERIMENT"].live.after_poll is None


# --------------------------------------------------------------------------
# Applies that overlap, and what apply leaves where fits read it
# --------------------------------------------------------------------------


def test_an_apply_writes_the_catalog_as_it_is_when_its_turn_comes(
    app, writer, expt: Path, monkeypatch
) -> None:
    """A save's apply waits on the source; a later save excludes the run
    meanwhile. The first apply must not write the older catalog."""
    import threading

    from nr_workbench.experiment.live import LiveInventory
    from nr_workbench.experiment.model import RunChange, RunKey

    reached, go = threading.Event(), threading.Event()
    real = LiveInventory.scan_fresh

    def waiting(self, timeout):
        reached.set()
        go.wait(10)
        return real(self, timeout)

    monkeypatch.setattr(LiveInventory, "scan_fresh", waiting)
    answers: list = []
    first = threading.Thread(target=lambda: answers.append(assign(writer, app)))
    first.start()
    assert reached.wait(10), "the first save's apply never looked at the source"
    ParquetCatalogStore.for_project(expt).update(
        runs=[RunChange(RunKey(234277), 1, {"include": False})], how="test"
    )
    go.set()
    first.join(10)

    assert answers and answers[0].status_code == 200
    assert steady(expt) == [], "the run is excluded in the catalog applied"


def test_an_excluded_run_whose_file_nrw_did_not_copy_is_left_for_the_person(
    app, writer, expt: Path
) -> None:
    from nr_workbench.experiment.model import RunChange, RunKey

    folder = expt / "samples" / "Sample6" / "data" / "steady"
    write_autoreduced(folder, 999901, [1], planned=1, mtime=time.time() - 3600)
    store = ParquetCatalogStore.for_project(expt)
    store.update(
        runs=[RunChange(RunKey(999901), 0, {"sample_id": "Sample6"})], how="test"
    )
    put_sample(writer, app, base_rev=0, fields={"title": "Cu"})

    response = writer.put(
        "/api/experiment/runs",
        json={
            "changes": [{"run": 999901, "base_rev": 1, "fields": {"include": False}}]
        },
    )

    assert response.status_code == 200, response.get_json()
    left = response.get_json()["applied"]["left"]
    assert [(i["action"], i["name"].startswith("REFL_999901")) for i in left] == [
        ("not-managed", True)
    ]
    assert "is excluded, but nrw did not copy" in left[0]["detail"]
    plan = writer.get("/api/experiment/apply").get_json()
    assert [item["action"] for item in plan["left"]] == ["not-managed"]
    assert len(list(folder.glob("REFL_999901_*"))) == 1, "left where it was"
