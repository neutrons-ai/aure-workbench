"""`nrw join`: from the line a collaborator is sent to the experiment's
project, pulled and open in the browser.

The official client is the fake of `test_tiled_sync`, and `nrw serve` is
stood in for: what it is asked to serve is recorded, and nothing is served.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import socket
import stat
import time
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from nr_workbench import env as env_module
from nr_workbench.cli import main
from nr_workbench.commands.serve import open_when_up
from nr_workbench.experiment.model import RunKey
from nr_workbench.tiled.server import TiledSyncError, parse_address, server

from .test_tiled_analysis import (  # noqa: F401 - fixtures
    A,
    experiment,
    fitted,
    pushed,
    starred,
)
from .test_tiled_pull import catalog_of, desk, index_of  # noqa: F401 - fixtures
from .test_tiled_sync import (  # noqa: F401 - fixtures
    KEY,
    SEGMENT,
    URL,
    FakeNode,
    FakeTiled,
    catalogued,
    own_settings,
    project_env,
    tiled,
)

#: The line the owner of the experiment IPTS-00001 sends.
ADDRESS = f"{URL}/projects/isaac/IPTS-00001"

#: The same experiment's address under the facility's node.
FACILITY = f"{URL}/neutrons/REF_L/IPTS-00001"


@pytest.fixture
def served(monkeypatch) -> list[dict[str, Any]]:
    """`nrw serve`, stood in for: each call's arguments, nothing served."""
    from nr_workbench.commands import serve

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(serve, "run_serve", lambda **kwargs: calls.append(kwargs))
    return calls


def joining(address: str = ADDRESS, answers: str = ""):
    """`nrw join ADDRESS`, with *answers* typed at its questions."""
    return CliRunner().invoke(main, ["join", address], input=answers)


def settings() -> str:
    """The person's ``~/.nrw``."""
    return env_module.USER_ENV_PATH.read_text(encoding="utf-8")


def on_the_facilitys_node(fake: FakeTiled) -> FakeNode:
    """IPTS-00001 under ``neutrons/REF_L`` on the fake server, logged in."""
    fake.context.kept = True
    experiment = FakeNode(tags=("neutrons",))
    fake.root.children["neutrons"] = FakeNode(
        {"REF_L": FakeNode({"IPTS-00001": experiment})}
    )
    experiment.share(fake.root.log)
    return experiment


# --------------------------------------------------------------------------
# The address
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "split"),
    [
        (f"{URL}/projects/isaac/IPTS-34567", (URL, "projects/isaac", "IPTS-34567")),
        (f" {URL}/projects/isaac/34567/ ", (URL, "projects/isaac", "IPTS-34567")),
        (
            "http://127.0.0.1:8000/facility/ref_l/ipts-00001",
            ("http://127.0.0.1:8000", "facility/ref_l", "IPTS-00001"),
        ),
    ],
    ids=["as-sent", "a-number-and-a-slash", "another-server-and-node"],
)
def test_an_address_is_split_into_the_server_the_node_and_the_experiment(
    text: str, split: tuple[str, str, str]
) -> None:
    given = parse_address(text)

    assert (given.url, given.experiments, given.ipts) == split


@pytest.mark.parametrize(
    "text",
    [
        "IPTS-00001",
        "tiled.example.org/projects/isaac/IPTS-00001",
        f"{URL}/IPTS-00001",
        f"{URL}/projects/isaac",
        f"{URL}/projects/isaac/notes",
    ],
    ids=["the-ipts-alone", "no-scheme", "no-node", "no-ipts", "not-an-ipts"],
)
def test_what_is_not_an_address_is_refused_and_nothing_is_done(
    desk: Path, tiled: FakeTiled, served: list, text: str
) -> None:
    env_module.USER_ENV_PATH.unlink()

    shown = joining(text)

    assert shown.exit_code == 1
    assert f"{URL}/projects/isaac/IPTS-34567" in shown.output
    assert not env_module.USER_ENV_PATH.exists()
    assert list(desk.iterdir()) == [] and served == [] and tiled.asked == []


def test_parse_address_says_why_in_its_own_error() -> None:
    with pytest.raises(TiledSyncError, match="does not end in the node"):
        parse_address(f"{URL}/IPTS-00001")


# --------------------------------------------------------------------------
# Joining
# --------------------------------------------------------------------------


def test_join_saves_the_server_and_node_makes_the_project_pulls_it_and_serves_it(
    project: Path, desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    """A collaborator's whole start, on a machine with no ``~/.nrw``."""
    catalogued(project)
    fitted(project)
    starred(project)
    pushed(project)
    env_module.USER_ENV_PATH.unlink()

    shown = joining()

    made = desk / "IPTS-00001"
    assert shown.exit_code == 0, shown.output
    assert settings() == f"TILED_URL={URL}\n"
    assert stat.S_IMODE(env_module.USER_ENV_PATH.stat().st_mode) == 0o600
    own = made / ".env"
    assert own.read_text(encoding="utf-8") == "TILED_EXPERIMENT_PATH=projects/isaac\n"
    assert stat.S_IMODE(own.stat().st_mode) == 0o600
    assert "IPTS-00001/.env: added TILED_EXPERIMENT_PATH=projects/isaac" in shown.output
    assert f"Logged in to {URL} as someone@ornl.gov (globus)." in shown.output
    assert catalog_of(made).runs[RunKey(234277)].condition == "OCV"
    assert index_of(made).find(A)["chisq"] == 1.2
    # A project just made has no catalog of its own to lose: no question.
    assert "Write Tiled's copy" not in shown.output
    assert served == [{"root": str(made), "open_page": "/experiment"}]


def test_join_copies_no_reduced_file(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    """Reduced files are the person's to choose: join pulls the catalog and
    the fits alone."""
    node = FakeNode(content=b"0.01 1.0 0.1\n")
    node.key = SEGMENT
    experiment.children["autoreduction"] = FakeNode({SEGMENT: node})

    shown = joining()

    made = desk / "IPTS-00001"
    assert shown.exit_code == 0, shown.output
    assert not list(made.rglob(SEGMENT))
    assert "No reduced file was copied" in shown.output
    assert "nrw tiled pull --data --runs RUN" in shown.output


def test_join_under_the_facilitys_node_saves_it_in_the_project_alone(
    desk: Path, tiled: FakeTiled, served: list
) -> None:
    """The person's other projects keep the node they read from ``~/.nrw``."""
    on_the_facilitys_node(tiled)
    before = settings()

    shown = joining(FACILITY)

    made = desk / "IPTS-00001"
    assert shown.exit_code == 0, shown.output
    assert "[y/N]" not in shown.output
    assert settings() == before
    assert (made / ".env").read_text(encoding="utf-8") == (
        "TILED_EXPERIMENT_PATH=neutrons/REF_L\n"
    )
    assert server(made).experiment_path("IPTS-00001") == "neutrons/REF_L/IPTS-00001"
    assert server(desk).experiments == "projects/isaac"
    assert served == [{"root": str(made), "open_page": "/experiment"}]


def test_a_node_in_the_persons_settings_is_left_for_their_other_projects(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    own_settings("TILED_EXPERIMENT_PATH=facility/ref_l\n")
    before = settings()

    shown = joining()

    made = desk / "IPTS-00001"
    assert shown.exit_code == 0, shown.output
    assert "[y/N]" not in shown.output and settings() == before
    assert server(made).experiments == "projects/isaac"


def test_joining_a_project_under_another_node_asks_first_and_a_no_does_nothing(
    project: Path, tiled: FakeTiled, served: list, monkeypatch
) -> None:
    on_the_facilitys_node(tiled)
    monkeypatch.chdir(project)

    shown = joining(FACILITY, answers="n\n")

    assert shown.exit_code == 1
    assert "This project's experiment is under projects/isaac (nrw's default)" in (
        shown.output
    )
    assert "moves it to neutrons/REF_L" in shown.output
    assert "Nothing was written or pulled." in shown.output
    assert not (project / ".env").exists() and served == []


def test_a_project_moved_to_another_node_keeps_the_rest_of_its_env(
    project: Path, tiled: FakeTiled, served: list, monkeypatch
) -> None:
    on_the_facilitys_node(tiled)
    monkeypatch.chdir(project)
    project_env(project, "# mine\nTILED_EXPERIMENT_PATH=projects/isaac\nX=1\n")

    shown = joining(FACILITY, answers="y\n")

    assert shown.exit_code == 0, shown.output
    assert "under projects/isaac (.env)" in shown.output
    assert (project / ".env").read_text(encoding="utf-8") == (
        "# mine\nTILED_EXPERIMENT_PATH=neutrons/REF_L\nX=1\n"
    )
    assert server(project).experiments == "neutrons/REF_L"


def test_join_logs_in_when_no_login_is_kept(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    tiled.context.kept = False

    shown = joining()

    assert shown.exit_code == 0, shown.output
    assert tiled.context.logins == [(["globus"], True)]


def test_with_the_persons_key_join_starts_no_login(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    tiled.context.kept = False
    own_settings(f"TILED_API_KEY={KEY}\n")

    shown = joining()

    assert shown.exit_code == 0, shown.output
    assert tiled.context.logins == [] and (URL, KEY) in tiled.asked
    assert f"TILED_API_KEY={KEY}\n" in settings() and KEY not in shown.output


def test_joining_again_updates_the_same_project_and_writes_no_setting(
    project: Path, desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    first = joining()
    catalogued(project)
    pushed(project)

    second = joining(answers="y\n")

    made = desk / "IPTS-00001"
    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    assert ".env: added" in first.output and ".env:" not in second.output
    assert "~/.nrw:" not in first.output + second.output
    assert [folder.name for folder in desk.iterdir()] == ["IPTS-00001"]
    # A project there already is asked, as a pull asks.
    assert "Write Tiled's copy over this project's catalog" in second.output
    assert catalog_of(made).runs[RunKey(234277)].condition == "OCV"
    assert [call["root"] for call in served] == [str(made), str(made)]


def test_join_changes_no_other_line_of_the_persons_settings(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    env_module.USER_ENV_PATH.write_bytes(
        b"# mine\r\nLLM_PROVIDER=claude_code\r\nTILED_URL=https://tiled.example.org/\r\n"
    )
    env_module.USER_ENV_PATH.chmod(0o640)

    shown = joining()

    assert shown.exit_code == 0, shown.output
    assert env_module.USER_ENV_PATH.read_bytes() == (
        b"# mine\r\nLLM_PROVIDER=claude_code\r\nTILED_URL=https://tiled.example.org\r\n"
    )
    assert stat.S_IMODE(env_module.USER_ENV_PATH.stat().st_mode) == 0o640


def untouched(desk: Path, tiled: FakeTiled, served: list) -> bool:
    """Nothing made, nothing served, and the server asked nothing."""
    return list(desk.iterdir()) == [] and served == [] and tiled.asked == []


@pytest.mark.parametrize(
    ("nrw", "aure", "named"),
    [
        ("TILED_URL=https://other.example.org\n", None, "https://other.example.org"),
        (None, "TILED_URL=https://other.example.org\n", "https://other.example.org"),
    ],
    ids=["another-server", "a-server-in-aure"],
)
def test_join_asks_before_changing_what_other_projects_use_and_a_no_does_nothing(
    desk: Path,
    tiled: FakeTiled,
    experiment: FakeNode,
    served: list,
    nrw: str | None,
    aure: str | None,
    named: str,
) -> None:
    if nrw is None:
        env_module.USER_ENV_PATH.unlink()
    else:
        own_settings(nrw)
    if aure is not None:
        env_module.AURE_ENV_PATH.write_text(aure, encoding="utf-8")
    before = [
        path.read_bytes() if path.exists() else None
        for path in (env_module.USER_ENV_PATH, env_module.AURE_ENV_PATH)
    ]

    shown = joining(answers="n\n")

    after = [
        path.read_bytes() if path.exists() else None
        for path in (env_module.USER_ENV_PATH, env_module.AURE_ENV_PATH)
    ]
    assert shown.exit_code == 1
    assert named in shown.output and "your other projects use it too" in shown.output
    assert "Nothing was written or pulled." in shown.output
    assert after == before and untouched(desk, tiled, served)


def test_with_a_key_and_no_server_set_join_asks_before_the_key_is_sent(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    """A key kept from before servers were set names no server: it may be
    another's than the address's."""
    env_module.USER_ENV_PATH.write_text(f"TILED_API_KEY={KEY}\n", encoding="utf-8")
    before = settings()

    shown = joining(answers="n\n")

    assert shown.exit_code == 1
    assert f"would be sent to {URL}" in shown.output and KEY not in shown.output
    assert settings() == before and untouched(desk, tiled, served)


def test_a_key_is_sent_to_the_address_once_the_person_says_it_is_its(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    env_module.USER_ENV_PATH.write_text(f"TILED_API_KEY={KEY}\n", encoding="utf-8")

    shown = joining(answers="y\n")

    assert shown.exit_code == 0, shown.output
    assert set(tiled.asked) == {(URL, KEY)}
    assert settings() == f"TILED_API_KEY={KEY}\nTILED_URL={URL}\n"


def test_a_key_and_another_server_are_asked_about_in_one_question(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    own_settings(f"TILED_URL=https://other.example.org\nTILED_API_KEY={KEY}\n")

    shown = joining(answers="n\n")

    assert shown.exit_code == 1
    assert "Your Tiled server is https://other.example.org" in shown.output
    assert f"would be sent to {URL}" in shown.output
    assert shown.output.count("[y/N]") == 1 and untouched(desk, tiled, served)


def test_join_replaces_another_server_once_the_person_says_so(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list
) -> None:
    own_settings("TILED_URL=https://other.example.org\n")

    shown = joining(answers="y\n")

    assert shown.exit_code == 0, shown.output
    assert settings() == f"TILED_URL={URL}\n"
    assert server(desk).url == URL


@pytest.mark.parametrize("there", ["the-shell", "the-projects-env"])
def test_a_server_named_here_does_not_hide_what_other_projects_use(
    project: Path,
    tiled: FakeTiled,
    experiment: FakeNode,
    served: list,
    monkeypatch,
    there: str,
) -> None:
    """Here the shell, or the project's `.env`, names the address's server;
    every other project reads `~/.nrw`, which names another, with its key."""
    monkeypatch.chdir(project)
    if there == "the-shell":
        monkeypatch.setenv("TILED_URL", URL)
    else:
        project_env(project, f"TILED_URL={URL}\n")
    own_settings(f"TILED_URL=https://other.example.org\nTILED_API_KEY={KEY}\n")
    before = settings()

    shown = joining(answers="n\n")

    assert shown.exit_code == 1
    assert "Your Tiled server is https://other.example.org" in shown.output
    assert f"would then be sent to {URL} by your other projects" in shown.output
    assert KEY not in shown.output
    assert settings() == before and served == [] and tiled.asked == []


def test_a_key_in_the_shell_does_not_hide_the_one_other_projects_send(
    desk: Path, tiled: FakeTiled, experiment: FakeNode, served: list, monkeypatch
) -> None:
    monkeypatch.setenv("TILED_API_KEY", "S" * 32)
    own_settings(f"TILED_URL=https://other.example.org\nTILED_API_KEY={KEY}\n")
    before = settings()

    shown = joining(answers="n\n")

    assert shown.exit_code == 1
    assert f"TILED_API_KEY, set in the environment, would be sent to {URL}." in (
        shown.output
    )
    assert "by your other projects" in shown.output
    assert "Say yes only if each is a key of that server." in shown.output
    assert shown.output.count("[y/N]") == 1
    assert settings() == before and untouched(desk, tiled, served)


def test_a_project_under_the_addresss_node_already_is_joined_without_a_question(
    project: Path, tiled: FakeTiled, served: list, monkeypatch
) -> None:
    """`~/.nrw` names the same server with nrw's default node; the project's
    `.env` names another, which the address names too."""
    on_the_facilitys_node(tiled)
    monkeypatch.chdir(project)
    project_env(project, "TILED_EXPERIMENT_PATH=neutrons/REF_L\n")
    before = settings()

    shown = joining(FACILITY)

    assert shown.exit_code == 0, shown.output
    assert "[y/N]" not in shown.output and ".env:" not in shown.output
    assert settings() == before
    assert served == [{"root": str(project), "open_page": "/experiment"}]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TILED_URL", "https://other.example.org"),
        ("TILED_EXPERIMENT_PATH", "other/place"),
    ],
)
def test_a_setting_the_shell_makes_wins_over_the_persons_so_join_stops(
    desk: Path,
    tiled: FakeTiled,
    experiment: FakeNode,
    served: list,
    monkeypatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)
    before = settings()

    shown = joining()

    assert shown.exit_code == 1
    assert f"{name} is {value} in the environment" in shown.output
    assert settings() == before and untouched(desk, tiled, served)


def test_a_server_the_projects_env_names_stops_join_there(
    project: Path, tiled: FakeTiled, experiment: FakeNode, served: list, monkeypatch
) -> None:
    monkeypatch.chdir(project)
    project_env(project, "TILED_URL=https://other.example.org\n")
    before = settings()

    shown = joining()

    assert shown.exit_code == 1
    assert "TILED_URL is https://other.example.org in .env" in shown.output
    assert settings() == before and served == [] and tiled.asked == []


def test_join_in_another_experiments_project_writes_nothing(
    project: Path, tiled: FakeTiled, served: list, monkeypatch
) -> None:
    monkeypatch.chdir(project)
    before = settings()

    shown = joining(f"{URL}/projects/isaac/IPTS-00002")

    assert shown.exit_code == 1
    assert "is the project of IPTS-00001, not of IPTS-00002" in shown.output
    assert settings() == before and served == []


def test_an_experiment_not_on_tiled_writes_makes_and_serves_nothing(
    desk: Path, tiled: FakeTiled, served: list
) -> None:
    """A mistyped address must not point the person's other projects at it."""
    tiled.context.kept = True
    env_module.USER_ENV_PATH.unlink()

    shown = joining(f"{URL}/project/isaac/IPTS-00001")

    assert shown.exit_code == 1
    assert f"project/isaac/IPTS-00001 is not on {URL}" in shown.output
    assert "Nothing was written or pulled." in shown.output
    assert not env_module.USER_ENV_PATH.exists()
    assert list(desk.iterdir()) == [] and served == []


def test_a_server_that_does_not_answer_writes_nothing(
    desk: Path, served: list, monkeypatch
) -> None:
    from nr_workbench.tiled import server as server_module

    from .test_tiled_sync import CannotRefresh

    httpx = pytest.importorskip("httpx")

    class Context:
        @staticmethod
        def from_any_uri(url: str, *, api_key=None):
            raise httpx.ConnectError("refused")

    monkeypatch.setattr(
        server_module,
        "library",
        lambda: server_module.Library(Context, None, None, CannotRefresh, None),
    )

    shown = joining()

    assert shown.exit_code == 1
    assert f"{URL} did not answer as asked: refused" in shown.output
    assert not env_module.USER_ENV_PATH.exists()
    assert list(desk.iterdir()) == [] and served == []


def test_an_address_nrw_cannot_write_is_refused_before_anything_is_asked(
    desk: Path, tiled: FakeTiled, served: list
) -> None:
    before = settings()

    shown = joining(f"{URL}/my%20projects/IPTS-00001")

    assert shown.exit_code == 1
    assert "Nothing was written or pulled." in shown.output
    assert settings() == before and untouched(desk, tiled, served)


# --------------------------------------------------------------------------
# The page, opened once the server answers
# --------------------------------------------------------------------------


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    import webbrowser

    pages: list[str] = []
    monkeypatch.setattr(webbrowser, "open", pages.append)
    return pages


def test_the_page_opens_once_the_server_answers_and_not_before(
    opened: list[str],
) -> None:
    with socket.socket() as listening:
        listening.bind(("127.0.0.1", 0))
        port = listening.getsockname()[1]
        page = f"http://127.0.0.1:{port}/experiment"

        open_when_up("127.0.0.1", port, page)
        time.sleep(0.5)
        before = list(opened)
        listening.listen()
        deadline = time.monotonic() + 5
        while not opened and time.monotonic() < deadline:
            time.sleep(0.05)

    assert before == [] and opened == [page]


def test_no_page_is_opened_when_another_server_holds_the_port(
    opened: list[str],
) -> None:
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]

        open_when_up("127.0.0.1", port, f"http://127.0.0.1:{port}/experiment")
        time.sleep(0.5)

    assert opened == []
