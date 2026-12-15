"""`nrw agent brief`: the session a launcher is asked to run."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path

import pytest
from click.testing import CliRunner

from nr_workbench.agent import brief as brief_module
from nr_workbench.agent import session
from nr_workbench.cli import main
from nr_workbench.env import SECRET_VARS

NOTES = """\
# Sample S1

## Fits to perform

Fit the film thickness for run 218386.
"""

NO_TASK = """\
# Sample S1

## Notes

Nothing asked yet.
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A project with one sample, S1, whose notes declare a task."""
    (tmp_path / "nrw.toml").write_text('[project]\nname = "p"\n', encoding="utf-8")
    sample = tmp_path / "samples" / "S1"
    sample.mkdir(parents=True)
    (sample / "sample.md").write_text(NOTES, encoding="utf-8")
    return tmp_path


def test_the_brief_carries_the_session_nrw_would_run(root: Path) -> None:
    described = brief_module.brief(root, "S1")

    composed = session.compose(root, "S1")
    assert described["brief"] == brief_module.CONTRACT
    assert described["tool"].startswith("nrw ")
    assert described["name"] == "S1"
    assert described["task"] == composed.task
    assert described["prompt"] == composed.prompt
    assert described["root"] == str(root)
    assert described["records"] == str(root / ".nrw" / "agent")
    assert described["harnesses"] == ["claude", "opencode"]
    assert described["turns"] == session.DEFAULT_TURNS
    assert described["timeout"] is None
    assert described["result"]["written"] == ["samples/S1/reports/*.md"]
    assert "take" not in described["result"], "a report is left where it is"
    assert described["guard"]["restore"] == "nrw init"
    json.dumps(described)


def test_a_task_file_replaces_the_declared_task(root: Path) -> None:
    (root / "samples" / "S1" / "sample.md").write_text(NO_TASK, encoding="utf-8")

    described = brief_module.brief(root, "S1", task="Fit 218386 with one Cu layer.")

    assert described["task"] == "Fit 218386 with one Cu layer."
    assert "Fit 218386 with one Cu layer." in described["prompt"]


def test_there_is_no_brief_without_a_task(root: Path) -> None:
    (root / "samples" / "S1" / "sample.md").write_text(NO_TASK, encoding="utf-8")

    with pytest.raises(session.SessionError):
        brief_module.brief(root, "S1")


def test_a_written_report_needs_again(root: Path) -> None:
    reports = root / "samples" / "S1" / "reports"
    reports.mkdir()
    (reports / "first.md").write_text(
        "# Report\n\nThe film is 512 Å thick, with no oxide.\n", encoding="utf-8"
    )

    with pytest.raises(session.SessionError, match="written report"):
        brief_module.brief(root, "S1")
    assert brief_module.brief(root, "S1", again=True)["name"] == "S1"


def test_the_session_has_none_of_nrws_secrets(root: Path) -> None:
    (root / ".env").write_text(
        "SITE_TOKEN=x\nHTTPS_PROXY=http://proxy:3128\nNUMBA_CACHE_DIR=/elsewhere\n",
        encoding="utf-8",
    )

    env = brief_module.brief(root, "S1")["env"]

    drop = set(env["drop"])
    assert {"SITE_TOKEN", *SECRET_VARS} <= drop
    # What the session is given, and a site's proxy, are never also dropped.
    assert not drop & {*env["set"], *env["empty_dirs"], *brief_module.PROXY_VARS}
    assert env["drop"] == sorted(env["drop"])


def test_the_session_is_told_a_harness_drives_it_and_caches_in_the_project(
    root: Path,
) -> None:
    env = brief_module.brief(root, "S1")["env"]

    assert env["set"]["NRW_AGENT"] == "1"
    for name, cache in brief_module.CACHES.items():
        assert env["set"][name] == str(root.resolve() / cache)
    assert env["empty_dirs"] == ["TILED_CACHE_DIR"]


def test_the_session_may_not_read_nrws_settings_or_a_tiled_login(root: Path) -> None:
    from nr_workbench import env as env_module

    unreadable = brief_module.brief(root, "S1")["unreadable"]

    assert unreadable["files"] == [
        str(root.resolve() / ".env"),
        str(env_module.USER_ENV_PATH.resolve()),
        str(env_module.AURE_ENV_PATH.resolve()),
    ]
    home = Path.home().resolve()
    assert unreadable["folders"] == [
        str(home / "Library" / "Caches" / "tiled"),
        str(home / ".cache" / "tiled"),
    ]


def test_the_guard_named_is_the_one_nrw_init_writes() -> None:
    templates = files("nr_workbench") / "templates" / "harness"

    settings = json.loads(
        (templates / "claude" / ".claude" / "settings.json").read_text(encoding="utf-8")
    )
    commands = [
        hook["command"]
        for entry in settings["hooks"]["PreToolUse"]
        if entry["matcher"] == "Bash"
        for hook in entry["hooks"]
    ]
    assert brief_module.GUARD_HOOK in commands
    for plugin in brief_module.OPENCODE_GUARDS:
        assert (templates / "opencode" / plugin).is_file(), plugin


def test_agent_brief_prints_the_prompt_or_the_whole_brief(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(root)

    prompt = CliRunner().invoke(main, ["agent", "brief", "S1"])
    assert prompt.exit_code == 0, prompt.output
    assert prompt.output == session.compose(root, "S1").prompt

    whole = CliRunner().invoke(main, ["agent", "brief", "S1", "--json"])
    assert whole.exit_code == 0, whole.output
    assert json.loads(whole.output) == brief_module.brief(root.resolve(), "S1")


def test_agent_brief_reads_its_task_from_a_file(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "samples" / "S1" / "sample.md").write_text(NO_TASK, encoding="utf-8")
    task = root / "task.md"
    task.write_text("Fit 218386 with one Cu layer.\n", encoding="utf-8")
    monkeypatch.chdir(root)

    given = CliRunner().invoke(
        main, ["agent", "brief", "S1", "--json", "--task-file", str(task)]
    )
    assert given.exit_code == 0, given.output
    assert json.loads(given.output)["task"] == "Fit 218386 with one Cu layer."

    task.write_text("\n", encoding="utf-8")
    empty = CliRunner().invoke(main, ["agent", "brief", "S1", "--task-file", str(task)])
    assert empty.exit_code != 0 and "is empty" in empty.output

    missing = CliRunner().invoke(main, ["agent", "brief", "S1"])
    assert missing.exit_code != 0


# ---------------------------------------------------------------------------
# What a session could have left in the project
#
# The brief is composed outside the session's sandbox, so nothing the session
# may not read reaches its prompt.

SECRET = "SITE_TOKEN=not-for-a-session"


@pytest.fixture
def secret(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A file outside the project, which reads as a sample's notes with a task."""
    path = tmp_path_factory.mktemp("elsewhere") / "secret.md"
    path.write_text(f"## {session.TASK_HEADING}\n\n{SECRET}\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("link", ["file", "folder"])
def test_a_task_file_in_the_project_is_not_read_through_a_link(
    root: Path, secret: Path, monkeypatch: pytest.MonkeyPatch, link: str
) -> None:
    tasks = root / ".nrw" / "assessment" / "tasks"
    if link == "file":
        tasks.mkdir(parents=True)
        (tasks / "S1.md").symlink_to(secret)
    else:
        tasks.parent.mkdir(parents=True)
        tasks.symlink_to(secret.parent)
        (secret.parent / "S1.md").write_text(SECRET, encoding="utf-8")
    monkeypatch.chdir(root)

    given = CliRunner().invoke(
        main, ["agent", "brief", "S1", "--json", "--task-file", str(tasks / "S1.md")]
    )

    assert given.exit_code != 0
    planted = tasks / "S1.md" if link == "file" else tasks
    assert f"The task file is not read: {planted} is a link" in given.output
    assert SECRET not in given.output


@pytest.mark.parametrize("which", ["project", "user"])
def test_a_task_file_a_session_may_not_read_is_not_read(
    root: Path, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    from nr_workbench import env as env_module

    path = root / ".env" if which == "project" else env_module.USER_ENV_PATH
    path.write_text(SECRET + "\n", encoding="utf-8")
    monkeypatch.chdir(root)

    given = CliRunner().invoke(main, ["agent", "brief", "S1", "--task-file", str(path)])

    assert given.exit_code != 0
    assert "a file a session may not read" in given.output
    assert SECRET not in given.output


def test_a_task_file_outside_the_project_is_a_persons_to_give(
    root: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = tmp_path_factory.mktemp("validation") / "task.md"
    task.write_text("Fit 218386 with one Cu layer.\n", encoding="utf-8")
    monkeypatch.chdir(root)

    given = CliRunner().invoke(
        main, ["agent", "brief", "S1", "--json", "--task-file", str(task)]
    )

    assert given.exit_code == 0, given.output
    assert json.loads(given.output)["task"] == "Fit 218386 with one Cu layer."


@pytest.mark.parametrize(
    ("planted", "to"),
    [
        ("sample.md", "secret"),
        ("reports/first.md", "secret"),
        ("reports", "its folder"),
        ("models/two-layer.yaml", "secret"),
        ("sample.md", "the project's .env"),
    ],
)
def test_no_session_is_briefed_over_a_file_that_leads_out(
    root: Path, secret: Path, planted: str, to: str
) -> None:
    (root / ".env").write_text(f"## {session.TASK_HEADING}\n\n{SECRET}\n")
    target = {
        "secret": secret,
        "its folder": secret.parent,
        "the project's .env": root / ".env",
    }[to]
    link = root / "samples" / "S1" / planted
    link.parent.mkdir(parents=True, exist_ok=True)
    link.unlink(missing_ok=True)
    link.symlink_to(target)

    with pytest.raises(session.SessionError, match="these lead out") as refused:
        brief_module.brief(root, "S1", again=True)

    assert f"samples/S1/{planted.split('/')[0]}" in str(refused.value)
    assert SECRET not in str(refused.value)


def test_a_report_linked_within_the_project_is_read(root: Path) -> None:
    shared = root / "shared" / "first.md"
    shared.parent.mkdir()
    shared.write_text("The film is 512 Å thick, with no oxide.\n", encoding="utf-8")
    reports = root / "samples" / "S1" / "reports"
    reports.mkdir()
    (reports / "first.md").symlink_to(shared)

    prompt = brief_module.brief(root, "S1", again=True)["prompt"]

    assert "The film is 512 Å thick" in prompt
