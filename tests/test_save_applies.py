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

import os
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

    data._apply_settled(data.live.scan_once())  # the poller, once it answers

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
# A run that settles later
# --------------------------------------------------------------------------


def test_a_run_assigned_while_arriving_is_copied_when_it_settles(
    app, writer, expt: Path
) -> None:
    from nr_workbench.project.config import load_config

    folder = Path(load_config(expt).raw["experiment"]["source"]["location"])
    files = write_autoreduced(folder, 234290, [1, 2], planned=2)  # just landed
    data = app.config["NRW_EXPERIMENT"]
    data._apply_settled(data.live.scan_once())  # the poller's first look

    response = assign(writer, app, run=234290)

    assert response.status_code == 200, response.get_json()
    assert steady(expt) == [], "still arriving: nothing copied yet"
    settled = time.time() - 3600
    for path in files:
        os.utime(path, (settled, settled))
    data.live.scan_once()
    data._apply_settled(data.live.scan_once())

    assert steady(expt) == [p.name for p in sorted(files)]


def test_a_run_the_poller_first_finds_settled_is_only_noted(
    app, writer, expt: Path
) -> None:
    """What was left unapplied before the page was served is not written by
    the poller: a save, or Write it now, writes it."""
    recorded(expt)
    data = app.config["NRW_EXPERIMENT"]

    data._apply_settled(data.live.scan_once())

    assert steady(expt) == []


def test_a_read_only_server_writes_nothing_as_runs_settle(expt: Path) -> None:
    app = make_app(expt, writable=False)

    assert app.config["NRW_EXPERIMENT"].live.after_poll is None
