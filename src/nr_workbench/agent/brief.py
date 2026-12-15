"""The brief for one unattended session: what it is for, and what it is held to.

A program that runs coding-agent sessions (agent-launcher) is given this as
JSON by ``nrw agent brief <sample> --json`` and runs the session it describes.
nrw composes the prompt and says what the session may not read, which
variables it may not have, which guard must be in the project and where its
result goes, and how the launcher takes that result when there is more to do
with it; the launcher drives the harness. The contract is version 2 of
agent-launcher's brief (its ``docs/brief.md``).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from nr_workbench.agent.guard import AGENT_ENV
from nr_workbench.agent.session import (
    DEFAULT_TURNS,
    SESSION_DIR,
    SessionError,
    compose,
)

#: Caches a session's fits write, relative to the project, by the variable
#: that moves each. Their own places are beside bumps' installed source
#: (numba's) and in ``~/.matplotlib``, where a sandboxed session cannot write.
CACHES = {
    "NUMBA_CACHE_DIR": Path(".nrw") / "cache" / "numba",
    "MPLCONFIGDIR": Path(".nrw") / "cache" / "matplotlib",
}

#: How a site's proxy is named to any harness. Kept in a session's
#: environment even when nrw's settings files name it.
PROXY_VARS = frozenset(
    {
        *("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "ALL_PROXY"),
        *("https_proxy", "http_proxy", "no_proxy", "all_proxy"),
    }
)

#: The version of agent-launcher's brief contract this writes.
CONTRACT = 2

#: What stands for the result file in a brief's ``result.take``.
RESULT_MARK = "{result}"

#: The command the project's Claude Code settings run before each Bash call
#: (``templates/harness/claude/.claude/settings.json``).
GUARD_HOOK = "nrw agent guard"

#: The guard plugins ``nrw init`` writes for OpenCode, OpenCode 1's and 2's
#: (``templates/harness/opencode/.opencode/plugins/``).
OPENCODE_GUARDS = (
    ".opencode/plugins/nrw-guard.js",
    ".opencode/plugins/nrw-guard-opencode2.js",
)

#: The variable a Tiled client keeps its login cache under. A session gets an
#: empty one of its own, so it finds no login to act with.
TILED_CACHE_ENV = "TILED_CACHE_DIR"


def unreadable(root: Path) -> tuple[list[Path], list[Path]]:
    """The files and folders a session may not read: nrw's settings and a Tiled login.

    Args:
        root: The project.

    Returns:
        ``(files, folders)``, absolute.
    """
    from nr_workbench.env import AURE_ENV_PATH, USER_ENV_PATH

    home = Path.home().resolve()
    files = [
        Path(root).resolve() / ".env",
        USER_ENV_PATH.resolve(),
        AURE_ENV_PATH.resolve(),
    ]
    # Where Tiled keeps a person's login: its user cache, on macOS and Linux.
    folders = [home / "Library" / "Caches" / "tiled", home / ".cache" / "tiled"]
    return files, folders


def is_unreadable(root: Path, path: Path) -> bool:
    """Whether *path* is, or leads to, a file or folder a session may not read.

    Args:
        root: The project.
        path: The path, which may be a link.
    """
    files, folders = unreadable(root)
    target = Path(path).resolve()
    return target in files or any(target.is_relative_to(f) for f in folders)


def read_task(root: Path, task_file: str | Path) -> str:
    """The task in *task_file*, for ``nrw agent brief --task-file``.

    The prompt is composed outside the session's sandbox, so nothing the
    session may not read reaches it from here. A file in the project
    (``nrw experiment tasks`` gives one) must be a file there, not a link a
    session could have left; one elsewhere is a person's to give, as
    aure-validation's runner does. Neither may lead to a file
    :func:`unreadable` lists.

    Args:
        root: The project.
        task_file: The file.

    Raises:
        SessionError: Saying why it is not read.
    """
    from nr_workbench.fsutil import ConfinementError, confined

    root, path = Path(root), Path(task_file).absolute()
    if path.is_relative_to(root):
        try:
            confined(root, path)
        except ConfinementError as exc:
            raise SessionError(f"The task file is not read: {exc}") from exc
        if not path.is_file():
            raise SessionError(f"The task file is not read: {path} is not a file.")
    if is_unreadable(root, path):
        raise SessionError(
            f"The task file is not read: {path} is, or leads to, a file a "
            "session may not read."
        )
    return path.read_text(encoding="utf-8")


def session_variables(root: Path) -> tuple[dict[str, str], list[str]]:
    """The variables a session is given, and those it may not have.

    It may not have any variable the project ``.env``, ``~/.nrw`` or
    ``~/.aure`` names, nor the keys in :data:`nr_workbench.env.SECRET_VARS`,
    wherever their values came from: the session does not need them, since
    nrw steps aside from its language model while a harness drives it. A
    site's proxy is not among them, whatever the files name. It is
    given ``NRW_AGENT``, which tells nrw a harness is driving it, and caches
    inside the project, where its fits can write them.

    Args:
        root: The project.

    Returns:
        ``(to_set, to_drop)``; no name is in both.
    """
    from nr_workbench.env import SECRET_VARS, named_in_files

    to_set = {AGENT_ENV: "1"}
    for name, cache in CACHES.items():
        to_set[name] = str(Path(root).resolve() / cache)
    given = {*to_set, TILED_CACHE_ENV, *PROXY_VARS}
    to_drop = sorted((named_in_files(root) | SECRET_VARS) - given)
    return to_set, to_drop


def brief(
    root: Path, sample: str, *, again: bool = False, task: str | None = None
) -> dict[str, Any]:
    """The brief for a session over *sample*.

    Args:
        root: The project.
        sample: The sample.
        again: Proceed even when the sample already has a written report.
        task: The session's task, in place of ``## Fits to perform``.

    Returns:
        The brief, as JSON-ready data.

    Raises:
        SessionError: As :func:`nr_workbench.agent.session.compose` does.
    """
    root = Path(root)
    session = compose(root, sample, again=again, task=task)
    return frame(
        root,
        name=sample,
        task=session.task,
        prompt=session.prompt,
        turns=DEFAULT_TURNS,
        result={
            "written": [f"samples/{sample}/reports/*.md"],
            "what": f"report in samples/{sample}/reports/",
        },
    )


def nrw_command() -> str:
    """The ``nrw`` beside the Python running this one, or ``nrw`` on the PATH."""
    script = Path(sys.executable).with_name("nrw")
    return str(script) if script.is_file() else "nrw"


def frame(
    root: Path,
    *,
    name: str,
    task: str,
    prompt: str,
    turns: int,
    result: dict[str, Any],
    take: list[str] | None = None,
) -> dict[str, Any]:
    """A brief around *prompt*: what every session in *root* is held to.

    Args:
        root: The project.
        name: What the session is called; one of a name runs at a time.
        task: What it is for, in a line or a paragraph.
        prompt: All it is told.
        turns: Its cap on turns, which a launch may change.
        result: The brief's result check: the files it must write.
        take: The command line the launcher takes each result file with,
            :data:`RESULT_MARK` standing for its path; None when the result is
            left where it is.

    Returns:
        The brief, as JSON-ready data.
    """
    from nr_workbench import __version__
    from nr_workbench.harness import session_harnesses

    root = Path(root)
    files, folders = unreadable(root)
    to_set, to_drop = session_variables(root)
    return {
        "brief": CONTRACT,
        "tool": f"nrw {__version__}",
        "name": name,
        "task": task,
        "prompt": prompt,
        "root": str(root),
        "records": str(root / ".nrw" / SESSION_DIR),
        "harnesses": [harness.name for harness in session_harnesses()],
        "turns": turns,
        "timeout": None,
        "env": {"set": to_set, "drop": to_drop, "empty_dirs": [TILED_CACHE_ENV]},
        "unreadable": {
            "files": [str(path) for path in files],
            "folders": [str(path) for path in folders],
        },
        "guard": {
            "claude": {"hook": GUARD_HOOK},
            "opencode": {"plugins": list(OPENCODE_GUARDS)},
            "restore": "nrw init",
        },
        "result": {**result, "take": take} if take else result,
    }
