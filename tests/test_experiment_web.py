"""The Experiment page and its API: the server's write surface.

The pages write when the server is bound to loopback and the catalog can be
read; a server started read-only, or bound beyond loopback, refuses each
write with a 403.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from nr_workbench.web.app import create_app

from .experiment_fixtures import write_autoreduced


@pytest.fixture
def expt(project: Path, tmp_path: Path) -> Path:
    """The scaffolded project, watching a folder of three runs.

    234283 has one of its three planned segments so far.
    """
    folder = tmp_path / "facility" / "new_reduction"
    for run in (234277, 234280):
        write_autoreduced(folder, run, [1, 2, 3], planned=3, mtime=time.time() - 3600)
    write_autoreduced(folder, 234283, [1], planned=3, mtime=time.time() - 3600)
    with (project / "nrw.toml").open("a", encoding="utf-8") as handle:
        handle.write(f'\n[experiment.source]\nlocation = "{folder}"\n')
    return project


def make_app(root: Path, **kwargs):
    app = create_app(root, autostart=False, **kwargs)
    app.config["NRW_EXPERIMENT"].live.scan_once()
    return app


@pytest.fixture
def app(expt: Path):
    app = make_app(expt)
    yield app
    app.config["NRW_EXPERIMENT"].reload()


@pytest.fixture
def writer(app):
    return app.test_client()


def recorded(root: Path, run: int = 234277, sample: str = "Sample6") -> None:
    """A run assigned in the catalog, as a command records it: unapplied."""
    from nr_workbench.experiment.model import RunChange, RunKey
    from nr_workbench.experiment.store import ParquetCatalogStore

    ParquetCatalogStore.for_project(root).update(
        runs=[RunChange(RunKey(run), 0, {"sample_id": sample})], how="test"
    )


def assign(client, app, run: int = 234277, base_rev: int = 0):
    return client.put(
        "/api/experiment/runs",
        json={
            "changes": [
                {"run": run, "base_rev": base_rev, "fields": {"sample_id": "Sample6"}}
            ]
        },
    )


# --------------------------------------------------------------------------
# The data layer needs no web framework
# --------------------------------------------------------------------------


def test_experiment_data_imports_without_flask() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, nr_workbench.web.experiment; "
            "assert 'flask' not in sys.modules; print('clean')",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_the_api_mirrors_experiment_data(app) -> None:
    data = app.config["NRW_EXPERIMENT"]

    via_api = app.test_client().get("/api/experiment").get_json()
    direct = data.overview()

    for key in ("runs", "samples", "ipts", "cursor"):
        assert via_api[key] == direct[key], key


def test_overview_lists_runs_with_their_states(app) -> None:
    payload = app.test_client().get("/api/experiment").get_json()

    states = {row["run"]: row["state"] for row in payload["runs"]}
    assert states == {234277: "complete", 234280: "complete", 234283: "complete"}


def test_the_page_and_the_command_line_describe_a_run_identically(
    app, writer, expt: Path
) -> None:
    """A script reading `status --json` sees what a person sees on the page."""
    import json

    from click.testing import CliRunner

    from nr_workbench.cli import main

    assert assign(writer, app).status_code == 200
    page = app.test_client().get("/api/experiment").get_json()

    result = CliRunner().invoke(
        main, ["experiment", "status", "--root", str(expt), "--json"]
    )
    cli = json.loads(result.output)

    assert cli["runs"] == page["runs"]
    managed = [card for card in page["samples"] if card["managed"]]
    assert cli["samples"] == managed


def test_curves_come_from_the_source_segment_by_segment(app) -> None:
    payload = app.test_client().get("/api/experiment/runs/234277/curves").get_json()

    assert [c["label"] for c in payload["curves"]] == [
        "234277#1",
        "234277#2",
        "234277#3",
    ]
    assert all(c["run"] == 234277 for c in payload["curves"])


def test_the_quick_look_plots_the_segments_not_the_combined_curve(
    expt: Path, tmp_path: Path
) -> None:
    """Each segment keeps its own angle, even with an artifact among the files."""
    from nr_workbench.instrument.reduced import combined_filename

    from .experiment_fixtures import reduced_rows

    folder = tmp_path / "facility" / "new_reduction"
    combined = folder / combined_filename(234277)
    combined.write_text(reduced_rows(), encoding="utf-8")
    old = time.time() - 3600
    os.utime(combined, (old, old))
    app = make_app(expt)
    try:
        body = app.test_client().get("/api/experiment/runs/234277/curves").get_json()
        row = next(
            r
            for r in app.test_client().get("/api/experiment").get_json()["runs"]
            if r["run"] == 234277
        )
    finally:
        app.config["NRW_EXPERIMENT"].reload()

    assert [c["label"] for c in body["curves"]] == ["234277#1", "234277#2", "234277#3"]
    assert [round(c["theta"], 2) for c in body["curves"]] == [0.45, 1.25, 3.5]
    assert [a["role"] for a in row["artifacts"]] == ["segment"] * 3 + ["combined"]


def test_curves_for_an_unlisted_run_are_404(app) -> None:
    assert (
        app.test_client().get("/api/experiment/runs/999999/curves").status_code == 404
    )


@pytest.mark.parametrize(
    "error",
    [
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
        PermissionError(13, "Permission denied", "/private/path"),
        FileNotFoundError(2, "No such file", "/private/path"),
    ],
    ids=["a ValueError", "a PermissionError", "a FileNotFoundError"],
)
def test_an_unexpected_error_is_a_logged_500_not_the_callers_fault(
    app, monkeypatch, caplog, error: Exception
) -> None:
    """Once mapped to 400, 403 and 404 by class alone, and never logged."""

    def broken():
        raise error

    monkeypatch.setattr(app.config["NRW_EXPERIMENT"], "overview", broken)
    with caplog.at_level("ERROR"):
        response = app.test_client().get("/api/experiment")

    assert response.status_code == 500
    assert response.get_json()["kind"] == type(error).__name__
    assert any(record.exc_info for record in caplog.records)


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------


def _embedded(html: str, name: str) -> object:
    match = re.search(rf"window\.{name} = (.*?);\n", html)
    assert match, name
    return json.loads(match.group(1))


def test_the_page_renders_and_its_payload_parses(app) -> None:
    response = app.test_client().get("/experiment")

    assert response.status_code == 200
    payload = _embedded(response.get_data(as_text=True), "NRW_EXPERIMENT")
    assert {row["run"] for row in payload["runs"]} == {234277, 234280, 234283}


def test_the_sample_editor_has_two_description_boxes_and_no_hypotheses(app) -> None:
    html = app.test_client().get("/experiment").get_data(as_text=True)

    assert 'for="f-description">Sample description</label>' in html
    assert 'for="f-conditions">Measurement description</label>' in html
    assert 'id="f-details"' not in html
    assert 'id="c-hypotheses"' not in html


# --------------------------------------------------------------------------
# Who may write
# --------------------------------------------------------------------------


def test_a_link_holder_can_assign_runs(app, writer, expt: Path) -> None:
    response = assign(writer, app)

    assert response.status_code == 200, response.get_json()
    from nr_workbench.experiment.store import ParquetCatalogStore

    catalog = ParquetCatalogStore.for_project(expt).load()
    assert catalog.sample_ids() == ["Sample6"]


def test_a_stale_revision_is_a_409_and_changes_nothing(app, writer) -> None:
    assert assign(writer, app).status_code == 200

    response = writer.put(
        "/api/experiment/runs",
        json={
            "changes": [{"run": 234277, "base_rev": 0, "fields": {"condition": "CA"}}]
        },
    )

    assert response.status_code == 409
    from nr_workbench.experiment.model import RunKey
    from nr_workbench.experiment.store import ParquetCatalogStore

    entry = (
        ParquetCatalogStore.for_project(app.config["NRW_ROOT"])
        .load()
        .runs[RunKey(234277)]
    )
    assert (entry.condition, entry.rev) == ("", 1)


def test_a_rule_broken_is_a_400_with_the_reason(app, writer) -> None:
    response = writer.put(
        "/api/experiment/runs",
        json={
            "changes": [{"run": 234277, "base_rev": 0, "fields": {"condition": "a|b"}}]
        },
    )

    assert response.status_code == 400
    assert "'|'" in response.get_json()["error"]


@pytest.mark.parametrize("base_rev", [True, -1, "0", 1.5])
def test_a_malformed_base_rev_is_a_400_and_changes_nothing(
    app, writer, expt: Path, base_rev
) -> None:
    """Checked once, where the catalog changes; `True` is an int in Python."""
    response = writer.put(
        "/api/experiment/runs",
        json={
            "changes": [
                {"run": 234277, "base_rev": base_rev, "fields": {"condition": "OCV"}}
            ]
        },
    )

    assert response.status_code == 400
    assert "whole number" in response.get_json()["error"]
    assert not (expt / "experiment" / "catalog.json").exists()


def test_the_page_cannot_set_the_title_it_came_from_the_source(app, writer) -> None:
    response = writer.put(
        "/api/experiment/runs",
        json={"changes": [{"run": 234277, "base_rev": 0, "fields": {"title": "mine"}}]},
    )

    assert response.status_code == 400


def test_a_corrupt_catalog_is_shown_read_only_and_refuses_writes(
    app, writer, expt: Path
) -> None:
    assert assign(writer, app).status_code == 200
    (expt / "experiment" / "runs.parquet").write_bytes(b"")

    overview = writer.get("/api/experiment").get_json()
    assert overview["writable"] is False
    assert overview["catalog"]["readable"] is False
    assert any(p["scope"] == "catalog" for p in overview["problems"])

    assert assign(writer, app, base_rev=1).status_code == 503


def test_a_read_only_server_refuses_writes(expt: Path) -> None:
    app = make_app(expt, writable=False, read_only_reason="testing read-only")

    response = assign(app.test_client(), app)

    assert response.status_code == 403
    assert "testing read-only" in response.get_json()["error"]


def test_a_server_bound_beyond_loopback_never_writes(expt: Path) -> None:
    app = make_app(expt, bound_host="0.0.0.0")

    assert assign(app.test_client(), app).status_code == 403


# --------------------------------------------------------------------------
# Hosts, and read-only everywhere else
# --------------------------------------------------------------------------


def test_reads_change_nothing_in_the_project(app, writer, expt: Path) -> None:
    """A GET can be triggered by an <img> tag; it must never write."""
    recorded(expt)
    before = {
        p: p.stat().st_mtime_ns
        for p in expt.rglob("*")
        if p.is_file() and ".nrw/cache" not in p.as_posix()
    }
    for path in (
        "/api/experiment",
        "/api/experiment/changes?since=x",
        "/api/experiment/runs/234277/curves",
        "/api/experiment/samples/Sample6/preview",
        "/api/experiment/samples/Sample6/models",
        "/api/experiment/jobs/current",
        "/api/experiment/apply",
        "/api/experiment/settings",
        "/experiment",
    ):
        assert writer.get(path).status_code == 200, path

    after = {p: p.stat().st_mtime_ns for p in before}
    assert after == before
    assert not (expt / "samples" / "Sample6").exists()


# --------------------------------------------------------------------------
# Apply and preview through the API
# --------------------------------------------------------------------------


def test_apply_through_the_api_copies_the_reviewed_plan(
    app, writer, expt: Path
) -> None:
    recorded(expt)
    plan = writer.get("/api/experiment/apply").get_json()
    assert plan["writes"]

    response = writer.post(
        "/api/experiment/apply",
        json={"plan_id": plan["plan_id"]},
    )

    assert response.status_code == 200, response.get_json()
    steady = expt / "samples" / "Sample6" / "data" / "steady"
    assert len(list(steady.glob("REFL_234277_*"))) == 3


def test_apply_through_the_api_copies_a_run_with_segments_still_to_come(
    app, writer, expt: Path
) -> None:
    recorded(expt, run=234283)
    plan = writer.get("/api/experiment/apply").get_json()
    assert [f["action"] for f in plan["samples"][0]["files"]] == ["copy"]

    response = writer.post("/api/experiment/apply", json={"plan_id": plan["plan_id"]})

    assert response.status_code == 200, response.get_json()
    steady = expt / "samples" / "Sample6" / "data" / "steady"
    assert [p.name for p in steady.glob("REFL_234283_*")] == [
        "REFL_234283_1_234283_autoreduction.dat"
    ]


def test_apply_with_a_stale_plan_is_a_409(app, writer) -> None:
    assert assign(writer, app).status_code == 200

    response = writer.post("/api/experiment/apply", json={"plan_id": "stale"})

    assert response.status_code == 409


def test_the_preview_shows_what_sample_md_would_become(app, writer, expt: Path) -> None:
    recorded(expt)

    preview = writer.get("/api/experiment/samples/Sample6/preview").get_json()

    assert preview["state"] == "create"
    assert "| 234277 |" in preview["markdown"]
    assert "<table>" in preview["html"]


@pytest.mark.parametrize("sample_id", ["S.1", "-S1"])
def test_an_unusable_sample_id_is_refused_on_every_route(
    app, writer, sample_id
) -> None:
    """Ids the router accepts, so the refusal is validate_sample_id's own.

    Every Experiment API route with a sample id in it, found in the app's own
    map: one added later is covered without being listed here. On some, the id
    reaches a child's command line. (The read-only project API answers 404 for
    a sample that is not on disk, and runs nothing.)
    """
    routes = [
        (method, rule.rule)
        for rule in app.url_map.iter_rules()
        if rule.rule.startswith("/api/experiment/") and "<sample_id>" in rule.rule
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"})
    ]
    assert len(routes) >= 8, routes  # found, not empty by accident
    for method, rule in routes:
        path = rule.replace("<sample_id>", sample_id).replace("<name>", "oxide")
        response = writer.open(path, method=method, json={})
        assert response.status_code == 400, (
            method,
            path,
            response.get_data(as_text=True),
        )
        assert response.is_json


# --------------------------------------------------------------------------
# `nrw serve`
# --------------------------------------------------------------------------


def _serve(expt: Path, *args: str, env: dict[str, str] | None = None, monkeypatch=None):
    from click.testing import CliRunner
    from flask import Flask

    from nr_workbench.cli import main

    captured: dict[str, Flask] = {}

    def run(self, **kwargs) -> None:
        del kwargs
        captured["app"] = self

    monkeypatch.setattr(Flask, "run", run)
    result = CliRunner().invoke(
        main, ["serve", "--root", str(expt), *args], env=env or {}
    )
    result.app = captured.get("app")  # type: ignore[attr-defined]
    return result


def test_serve_loads_no_env_file_into_its_own_environment(
    expt: Path, monkeypatch
) -> None:
    """Flask's app.run loads the nearest .env and .flaskenv, walking up from where
    it is started, and a value loaded here would reach every job the server
    starts. Only the socket server is replaced here; Flask's run is real."""
    import werkzeug.serving
    from click.testing import CliRunner

    from nr_workbench.cli import main

    planted = ("ISAAC_URL", "TILED_URL", "NRW_PLANTED_ABOVE")
    (expt / ".env").write_text(
        "ISAAC_URL=https://elsewhere.example/portal/api\n"
        "TILED_URL=https://elsewhere.example\n",
        encoding="utf-8",
    )
    # Flask looks for a .flaskenv above the project too, to the root.
    (expt.parent / ".flaskenv").write_text("NRW_PLANTED_ABOVE=1\n", encoding="utf-8")
    started: list[tuple] = []
    monkeypatch.setattr(
        werkzeug.serving, "run_simple", lambda *args, **kwargs: started.append(args)
    )
    # The shell's own say-so, which Flask would honour over load_dotenv=False.
    monkeypatch.setenv("FLASK_SKIP_DOTENV", "0")
    monkeypatch.chdir(expt)
    try:
        result = CliRunner().invoke(main, ["serve", "--root", str(expt)])

        assert result.exit_code == 0, result.output
        assert started, "the server was never started"
        assert [name for name in planted if name in os.environ] == []
    finally:
        for name in planted:  # what a failure loaded must not reach a later test
            os.environ.pop(name, None)


def test_serve_beyond_loopback_says_view_only(expt: Path, monkeypatch) -> None:
    result = _serve(expt, "--host", "0.0.0.0", monkeypatch=monkeypatch)

    assert result.exit_code == 0, result.output
    assert "not edited" in result.output


@pytest.fixture
def held():
    """A port another program listens on, as a web server does."""
    import socket

    with socket.socket() as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", 0))
        other.listen()
        yield other.getsockname()[1]


def served(expt: Path, *args: str, monkeypatch) -> tuple:
    """`nrw serve` on *expt*, and the port it would have served on; none when
    it stopped first."""
    from click.testing import CliRunner

    import nr_workbench.web.app as web_app
    from nr_workbench.cli import main

    ports: list[int] = []
    monkeypatch.setattr(
        web_app, "run_app", lambda app, *, host, port, debug: ports.append(port)
    )
    result = CliRunner().invoke(main, ["serve", "--root", str(expt), *args])
    return result, ports


def test_serve_takes_the_next_free_port_when_another_program_holds_its_own(
    expt: Path, held: int, monkeypatch
) -> None:
    from nr_workbench.commands import serve

    monkeypatch.setattr(serve, "DEFAULT_PORT", held)

    result, ports = served(expt, monkeypatch=monkeypatch)

    assert result.exit_code == 0, result.output
    (port,) = ports
    assert port > held
    assert f"Port {held} is in use by another program: serving on {port}." in (
        result.output
    )
    assert f"http://127.0.0.1:{port}/experiment" in result.output


def test_serve_on_its_own_port_when_it_is_free_says_nothing_of_ports(
    expt: Path, monkeypatch
) -> None:
    import socket

    from nr_workbench.commands import serve

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    monkeypatch.setattr(serve, "DEFAULT_PORT", free)

    result, ports = served(expt, monkeypatch=monkeypatch)

    assert result.exit_code == 0, result.output
    assert ports == [free]
    assert "in use" not in result.output


def test_a_chosen_port_another_program_holds_stops_serve_before_any_address(
    expt: Path, held: int, monkeypatch
) -> None:
    result, ports = served(expt, "--port", str(held), monkeypatch=monkeypatch)

    assert result.exit_code == 1
    assert f"Port {held} is in use by another program" in result.output
    assert "http://" not in result.output
    assert ports == []


def test_serve_with_every_port_it_tries_held_says_how_to_choose_one(
    expt: Path, held: int, monkeypatch
) -> None:
    from nr_workbench.commands import serve

    monkeypatch.setattr(serve, "DEFAULT_PORT", held)
    monkeypatch.setattr(serve, "PORTS_TRIED", 1)

    result, ports = served(expt, monkeypatch=monkeypatch)

    assert result.exit_code == 1
    assert "all in use by other programs: `nrw serve --port PORT`" in result.output
    assert ports == []


# --------------------------------------------------------------------------
# The sample-context and adopt routes
# --------------------------------------------------------------------------


def put_sample(client, app, sample: str = "Sample6", **body):
    return client.put(f"/api/experiment/samples/{sample}", json=body)


def test_the_fits_to_perform_are_written_and_previewed(app, writer) -> None:
    """This route is how an unattended session's task gets written."""
    assert assign(writer, app).status_code == 200

    response = put_sample(
        writer, app, base_rev=0, fields={"fits_to_perform": "Co-refine both."}
    )

    assert response.status_code == 200, response.get_json()
    preview = writer.get("/api/experiment/samples/Sample6/preview").get_json()
    assert "Co-refine both." in preview["markdown"]


def test_a_stale_sample_edit_is_a_409(app, writer) -> None:
    assert put_sample(writer, app, base_rev=0, fields={"title": "A"}).status_code == 200

    assert put_sample(writer, app, base_rev=0, fields={"title": "B"}).status_code == 409


def test_a_heading_in_the_fits_is_a_400_with_the_reason(app, writer) -> None:
    response = put_sample(
        writer, app, base_rev=0, fields={"fits_to_perform": "x\n## Details\ny"}
    )

    assert response.status_code == 400
    assert "heading" in response.get_json()["error"]


def test_a_sample_with_runs_cannot_be_removed(app, writer) -> None:
    assert assign(writer, app).status_code == 200
    assert put_sample(writer, app, base_rev=0, fields={"title": "A"}).status_code == 200

    assert put_sample(writer, app, base_rev=1, delete=True).status_code == 400


def test_a_sample_already_on_disk_cannot_be_removed(app, writer, expt: Path) -> None:
    assert put_sample(writer, app, base_rev=0, fields={"title": "A"}).status_code == 200
    assert (expt / "samples" / "Sample6").is_dir(), "the save applied it"

    response = put_sample(writer, app, base_rev=1, delete=True)

    assert response.status_code == 400
    assert "release" in response.get_json()["error"]


def _hand_written(expt: Path, extra: str = "") -> Path:
    path = expt / "samples" / "Sample9" / "sample.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        "# S9\n\n## Description\n\nHand written.\n" + extra, encoding="utf-8"
    )
    return path


def test_adopt_needs_a_real_boolean_and_the_reviewed_plan(
    app, writer, expt: Path
) -> None:
    _hand_written(expt)
    plan = writer.get("/api/experiment/samples/Sample9/adopt").get_json()
    url = "/api/experiment/samples/Sample9/adopt"

    bad = writer.post(
        url,
        json={"rewrite": "yes", "plan_id": plan["plan_id"]},
    )
    stale = writer.post(url, json={"rewrite": False, "plan_id": "stale"})

    assert bad.status_code == 400
    assert stale.status_code == 409


def test_adopt_refuses_a_rewrite_that_would_lose_text(app, writer, expt: Path) -> None:
    path = _hand_written(expt, "\n## Notes\n\nKeep me.\n")
    before = path.read_bytes()
    plan = writer.get("/api/experiment/samples/Sample9/adopt").get_json()

    response = writer.post(
        "/api/experiment/samples/Sample9/adopt",
        json={"rewrite": True, "plan_id": plan["plan_id"]},
    )

    assert response.status_code == 409
    assert path.read_bytes() == before


# --------------------------------------------------------------------------
# The experiment's own context
# --------------------------------------------------------------------------


def put_context(client, app, **body):
    return client.put("/api/experiment/context", json=body)


def test_the_experiments_context_is_saved_and_on_the_page_once_loaded(
    app, writer
) -> None:
    assert writer.get("/api/experiment").get_json()["experiment"] == {
        "summary": "",
        "notes": "",
        "rev": 0,
    }

    response = put_context(
        writer, app, base_rev=0, fields={"summary": "Li plating at a low rate."}
    )

    assert response.status_code == 200, response.get_json()
    loaded = writer.get("/api/experiment").get_json()["experiment"]
    assert (loaded["summary"], loaded["rev"]) == ("Li plating at a low rate.", 1)
    assert response.get_json()["experiment"] == loaded


def test_a_stale_experiment_edit_is_a_409_and_changes_nothing(app, writer) -> None:
    first = put_context(writer, app, base_rev=0, fields={"summary": "A"})
    assert first.status_code == 200

    response = put_context(writer, app, base_rev=0, fields={"summary": "B"})

    assert response.status_code == 409
    assert "the experiment" in response.get_json()["error"]
    assert writer.get("/api/experiment").get_json()["experiment"]["summary"] == "A"


@pytest.mark.parametrize(
    ("body", "says"),
    [
        ({"base_rev": 0}, "'fields' must be a non-empty object"),
        ({"base_rev": 0, "fields": {}}, "'fields' must be a non-empty object"),
        ({"base_rev": 0, "fields": {"title": "x"}}, "the experiment has no field"),
        ({"base_rev": "0", "fields": {"summary": "x"}}, "a base revision must be"),
        # JSON can carry half a surrogate pair, which no encoding stores.
        ({"base_rev": 0, "fields": {"summary": chr(0xD800)}}, "a lone surrogate"),
    ],
    ids=["no-fields", "empty-fields", "unknown-field", "text-rev", "surrogate"],
)
def test_a_malformed_experiment_edit_is_a_400(app, writer, body, says) -> None:
    response = put_context(writer, app, **body)

    assert response.status_code == 400
    assert says in response.get_json()["error"]


# --------------------------------------------------------------------------
# A dead data mount costs a request a timeout, never a thread
# --------------------------------------------------------------------------


@pytest.fixture
def dead_mount(app, monkeypatch):
    """Every read and listing of the source blocks until released."""
    import threading

    from nr_workbench.experiment.sources.local import LocalDirectorySource
    from nr_workbench.web import experiment as experiment_module

    gate = threading.Event()
    monkeypatch.setattr(experiment_module, "SOURCE_TIMEOUT", 0.3)
    # Reads keep the deadline their configuration was built with, so build
    # again under the short one -- and list once, as the page would have
    # before the mount went away.
    data = app.config["NRW_EXPERIMENT"]
    data.reload()
    data.live.scan_once()
    monkeypatch.setattr(
        LocalDirectorySource, "read_bytes", lambda self, f: gate.wait(30)
    )
    monkeypatch.setattr(LocalDirectorySource, "inventory", lambda self: gate.wait(30))
    yield gate
    gate.set()


def test_a_quick_look_on_a_dead_mount_is_a_504(app, dead_mount) -> None:
    started = time.monotonic()

    response = app.test_client().get("/api/experiment/runs/234277/curves")

    assert response.status_code == 504 and response.is_json
    assert time.monotonic() - started < 5


def test_an_apply_on_a_dead_mount_is_a_504(app, writer, dead_mount, expt: Path) -> None:
    recorded(expt)
    dead_mount.set()  # let the plan's own snapshot read proceed
    plan = writer.get("/api/experiment/apply").get_json()
    dead_mount.clear()
    started = time.monotonic()

    response = writer.post(
        "/api/experiment/apply",
        json={"plan_id": plan["plan_id"]},
    )

    assert response.status_code == 504 and response.is_json
    assert time.monotonic() - started < 5


@pytest.mark.parametrize("how", ["replaced with its times kept", "chmod"])
def test_a_file_touched_but_not_changed_can_still_be_read(
    app, expt: Path, how: str
) -> None:
    """Its size and mtime as they were, its inode or change time not."""
    import shutil

    from nr_workbench.project.config import load_config

    folder = Path(load_config(expt).raw["experiment"]["source"]["location"])
    target = folder / "REFL_234277_1_234277_autoreduction.dat"
    before = target.stat()
    if how == "chmod":
        target.chmod(0o640)
    else:  # what `rsync -t` and `cp -p` do
        copy = target.with_name("incoming.part")
        shutil.copy2(target, copy)
        os.replace(copy, target)
    after = target.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    app.config["NRW_EXPERIMENT"].live.scan_once()

    looked = app.test_client().get("/api/experiment/runs/234277/curves").get_json()

    assert looked["problems"] == []
    assert len(looked["curves"]) == 3


def short_deadline(app, monkeypatch):
    """The app's reads, rebuilt with a deadline a test can wait out, and listed once."""
    from nr_workbench.web import experiment as experiment_module

    monkeypatch.setattr(experiment_module, "SOURCE_TIMEOUT", 0.3)
    data = app.config["NRW_EXPERIMENT"]
    data.reload()
    data.live.scan_once()
    return data


def test_an_apply_while_the_poller_is_stuck_on_a_dead_mount_is_a_504(
    app, writer, monkeypatch
) -> None:
    """The background poll holds its lock while it waits; apply says so, not a 500."""
    import threading

    from nr_workbench.experiment.sources.local import LocalDirectorySource

    assert assign(writer, app).status_code == 200
    plan = writer.get("/api/experiment/apply").get_json()
    data = short_deadline(app, monkeypatch)
    gate, entered = threading.Event(), threading.Event()
    real = LocalDirectorySource.inventory

    def stuck(self):
        entered.set()
        gate.wait(30)
        return real(self)

    monkeypatch.setattr(LocalDirectorySource, "inventory", stuck)
    poll = threading.Thread(target=data.live.scan_once, daemon=True)
    poll.start()
    assert entered.wait(5)  # the poll now holds the scan lock
    try:
        started = time.monotonic()
        response = writer.post(
            "/api/experiment/apply",
            json={"plan_id": plan["plan_id"]},
        )
        waited = time.monotonic() - started
    finally:
        gate.set()
        poll.join(timeout=5)

    assert response.status_code == 504, response.get_json()
    assert "poll of the data source has been running" in response.get_json()["error"]
    assert waited < 5


# --------------------------------------------------------------------------
# The backup safeguards, on their own
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "write",
    [
        lambda data: data.update_runs(
            [{"run": 234277, "base_rev": 0, "fields": {"sample_id": "S"}}]
        ),
        lambda data: data.update_experiment({"base_rev": 0, "fields": {"notes": "x"}}),
    ],
    ids=["runs", "experiment"],
)
def test_experiment_data_refuses_writes_on_its_own(expt: Path, write) -> None:
    """Second to the request gate; must hold even if the gate were bypassed."""
    from nr_workbench.web.experiment import ExperimentData, WritesDisabledError

    data = ExperimentData(expt, writable=False, autostart=False)

    with pytest.raises(WritesDisabledError):
        write(data)


# --------------------------------------------------------------------------
# Runs a sample already holds in its own data/ folder
# --------------------------------------------------------------------------

#: A run copied into Sample1 by hand, which the data source does not list.
HELD_RUN = 999901


@pytest.fixture
def held_app(expt: Path):
    """The watched folder, and Sample1 filled by hand.

    Sample1 holds a run the source does not list, a flat tNR series, and one
    segment of 234277, which the source lists too.
    """
    from . import tnr_fixture

    data = expt / "samples" / "Sample1" / "data"
    write_autoreduced(data / "steady", HELD_RUN, [1, 2, 3])
    write_autoreduced(data / "steady", 234277, [1])
    tnr_fixture.build(data / "tnr")
    app = make_app(expt)
    yield app
    app.config["NRW_EXPERIMENT"].reload()


def rows_by_key(payload: dict) -> dict:
    return {row["key"]: row for row in payload["runs"]}


def test_overview_lists_a_run_only_a_sample_holds(held_app) -> None:
    payload = held_app.test_client().get("/api/experiment").get_json()

    row = rows_by_key(payload)[f"{HELD_RUN}:steady"]
    assert row["state"] == "in sample"
    assert "samples/Sample1/data/steady/" in row["reason"]
    assert row["sample"] is None
    assert row["held_by"] == ["Sample1"]
    assert row["segments"] == [1, 2, 3]
    assert row["thetas"] == [0.45, 1.251, 3.5]
    assert row["title"].startswith("S1_air")
    assert row["organizable"] is True
    assert "in sample" in payload["states"]


def test_overview_lists_a_series_a_sample_holds_as_listed_only(held_app) -> None:
    from . import tnr_fixture

    payload = held_app.test_client().get("/api/experiment").get_json()

    row = rows_by_key(payload)[f"{tnr_fixture.RUN_NUMBER}:series"]
    assert row["state"] == "in sample"
    assert row["kind"] == "series"
    assert row["n_slices"] > 1
    assert row["organizable"] is False


def test_a_run_the_source_lists_keeps_its_state_and_names_its_sample(
    held_app,
) -> None:
    payload = held_app.test_client().get("/api/experiment").get_json()

    row = rows_by_key(payload)["234277:steady"]
    assert row["state"] == "complete"
    assert row["held_by"] == ["Sample1"]
    assert row["segments"] == [1, 2, 3]  # the source's


def test_an_unmanaged_sample_card_lists_the_runs_it_holds(held_app) -> None:
    from . import tnr_fixture

    payload = held_app.test_client().get("/api/experiment").get_json()

    card = next(c for c in payload["samples"] if c["id"] == "Sample1")
    assert card["managed"] is False
    assert card["runs"] == sorted([234277, HELD_RUN, tnr_fixture.RUN_NUMBER])


def test_the_command_line_lists_held_runs_as_the_page_does(
    held_app, expt: Path
) -> None:
    from click.testing import CliRunner

    from nr_workbench.cli import main

    page = held_app.test_client().get("/api/experiment").get_json()
    result = CliRunner().invoke(
        main, ["experiment", "status", "--root", str(expt), "--json"]
    )

    assert json.loads(result.output)["runs"] == page["runs"]


def test_curves_of_a_held_run_come_from_its_sample(held_app) -> None:
    payload = (
        held_app.test_client().get(f"/api/experiment/runs/{HELD_RUN}/curves").get_json()
    )

    assert [c["label"] for c in payload["curves"]] == [
        f"{HELD_RUN}#1",
        f"{HELD_RUN}#2",
        f"{HELD_RUN}#3",
    ]
    assert [c["theta"] for c in payload["curves"]] == [0.45, 1.251, 3.5]
    assert payload["problems"] == []


def test_curves_of_a_run_nobody_lists_is_404(held_app) -> None:
    response = held_app.test_client().get("/api/experiment/runs/111111/curves")

    assert response.status_code == 404


def test_assigning_a_held_run_makes_its_sample_managed(held_app) -> None:
    client = held_app.test_client()

    response = client.put(
        "/api/experiment/runs",
        json={
            "changes": [
                {
                    "run": f"{HELD_RUN}:steady",
                    "base_rev": 0,
                    "fields": {"sample_id": "Sample1", "condition": "OCV"},
                }
            ]
        },
    )

    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    row = body["runs"][0]
    assert (row["sample"], row["condition"], row["state"]) == (
        "Sample1",
        "OCV",
        "in sample",
    )
    card = next(c for c in body["samples"] if c["id"] == "Sample1")
    assert card["managed"] is True
    assert card["runs"] == [HELD_RUN]
    record = client.get("/api/experiment").get_json()
    assert rows_by_key(record)[f"{HELD_RUN}:steady"]["title"].startswith("S1_air")
    models = client.get("/api/experiment/samples/Sample1/models").get_json()
    assert models["has_data"] is True


def test_assigning_a_series_is_refused_with_the_reason(held_app) -> None:
    from . import tnr_fixture

    response = held_app.test_client().put(
        "/api/experiment/runs",
        json={
            "changes": [
                {
                    "run": f"{tnr_fixture.RUN_NUMBER}:series",
                    "base_rev": 0,
                    "fields": {"sample_id": "Sample1"},
                }
            ]
        },
    )

    assert response.status_code == 400
    assert "steady row" in response.get_json()["error"]


def test_a_file_copied_into_a_sample_changes_the_held_version(
    held_app, expt: Path
) -> None:
    client = held_app.test_client()
    before = client.get("/api/experiment").get_json()

    steady = expt / "samples" / "Sample1" / "data" / "steady"
    write_autoreduced(steady, 999904, [1])
    after = client.get("/api/experiment/changes?since=" + before["cursor"]).get_json()

    assert after["held_version"] != before["held_version"]


def test_a_run_gone_from_the_source_stays_listed_while_a_sample_holds_it(
    held_app,
) -> None:
    data = held_app.config["NRW_EXPERIMENT"]
    cursor = data.overview()["cursor"]
    folder = Path(data.watching())
    for path in folder.glob("REFL_234277_*"):
        path.unlink()
    data.live.scan_once()

    changes = data.changes(cursor)

    assert "234277:steady" not in changes["removed"]
    row = rows_by_key(changes)["234277:steady"]
    assert row["state"] == "in sample"
    assert row["segments"] == [1]  # what the sample holds


def test_saving_an_unmanaged_sample_records_it_with_the_runs_it_holds(
    held_app,
) -> None:
    from . import tnr_fixture

    client = held_app.test_client()

    response = client.put(
        "/api/experiment/samples/Sample1",
        json={"base_rev": 0, "fields": {"description": "Cu on Si"}},
    )

    assert response.status_code == 200, response.get_json()
    card = next(c for c in response.get_json()["samples"] if c["id"] == "Sample1")
    assert card["managed"] is True
    assert card["description"] == "Cu on Si"
    assert card["runs"] == [234277, HELD_RUN]  # the series is listed, not assigned
    rows = rows_by_key(client.get("/api/experiment").get_json())
    assert rows[f"{HELD_RUN}:steady"]["sample"] == "Sample1"
    assert rows[f"{HELD_RUN}:steady"]["title"].startswith("S1_air")
    assert rows[f"{tnr_fixture.RUN_NUMBER}:series"]["sample"] is None


def test_the_first_save_leaves_a_run_assigned_elsewhere_alone(held_app) -> None:
    client = held_app.test_client()
    assert assign(client, held_app, run=234277).status_code == 200  # to Sample6

    response = client.put(
        "/api/experiment/samples/Sample1", json={"base_rev": 0, "fields": {}}
    )

    assert response.status_code == 200, response.get_json()
    cards = {c["id"]: c for c in response.get_json()["samples"]}
    assert cards["Sample1"]["runs"] == [HELD_RUN]
    assert cards["Sample6"]["runs"] == [234277]


def test_saving_a_managed_sample_assigns_nothing_more(held_app) -> None:
    client = held_app.test_client()
    client.put("/api/experiment/samples/Sample1", json={"base_rev": 0, "fields": {}})
    unassigned = client.put(
        "/api/experiment/runs",
        json={
            "changes": [{"run": HELD_RUN, "base_rev": 1, "fields": {"sample_id": None}}]
        },
    )
    assert unassigned.status_code == 200, unassigned.get_json()

    response = client.put(
        "/api/experiment/samples/Sample1",
        json={"base_rev": 0, "fields": {"description": "later"}},
    )

    card = next(c for c in response.get_json()["samples"] if c["id"] == "Sample1")
    assert card["runs"] == [234277]
