"""``nrw join``: from an experiment's address to its project, open in the browser.

The one command a collaborator runs, pasted from the line the experiment's
owner sends (``nrw tiled status`` prints it). It finds the experiment on the
address's server, logging in when no login is kept; saves the server, and the
node its experiments are under, in ``~/.nrw``; pulls the experiment as
``nrw tiled pull --ipts`` does; and serves the project, opening its
Experiment page.

``~/.nrw`` is every project's, so nothing is written to it until every check
has passed: a setting that would win over it stops the join, a server or a
key the person's other projects use is asked about, and the experiment must
be on the server.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import click

from nr_workbench.tiled.server import Address, Server

if TYPE_CHECKING:
    from nr_workbench.env import Setting

#: The page ``nrw join`` opens.
PAGE = "/experiment"

#: What a join that stops before writing says.
NOTHING_DONE = "Nothing was written or pulled."


def run_join(*, address: str) -> None:
    """Join the experiment at *address*: find it, save its server, pull, serve.

    Pasted again, the same line updates the project and serves it again. A
    project made by this run takes Tiled's catalog without asking, as it has
    none of its own; one there already is asked first, as a pull asks.

    Raises:
        click.ClickException: The address is not one; the folder is another
            experiment's project; another setting wins over ``~/.nrw``; the
            person keeps the server or the key they have; the experiment is
            not on the server, or the login failed; ``~/.nrw`` cannot be
            written; or the pull failed.
    """
    from nr_workbench.commands.serve import run_serve
    from nr_workbench.commands.tiled_cmd import project_folder, run_pull
    from nr_workbench.project.config import CONFIG_FILENAME
    from nr_workbench.tiled.server import TiledSyncError, parse_address, settings_for

    try:
        given = parse_address(address)
    except TiledSyncError as exc:
        raise click.ClickException(str(exc)) from exc
    values_of(given)
    project = project_folder(None, given.ipts)
    new = not (project / CONFIG_FILENAME).is_file()
    settings = settings_for(project, to_make=True)
    _check_wins(given, settings, project)
    _ask_first(given, settings, project)
    who = _find(given, _target(given, settings, project), project)
    for change in save_server(given):
        click.echo(f"~/.nrw: {change}")
    click.echo(f"Logged in to {given.url} as {who}.\n")
    run_pull(ipts=given.ipts, yes=new)
    click.echo()
    run_serve(root=str(project), open_page=PAGE)


def _is_persons(setting: Setting) -> bool:
    """Whether *setting* is in ``~/.nrw`` or ``~/.aure``: read after
    ``~/.nrw`` is, or in it, so what ``nrw join`` writes there replaces it."""
    from nr_workbench import env

    return isinstance(setting.source, Path) and setting.source in (
        env.USER_ENV_PATH,
        env.AURE_ENV_PATH,
    )


def _in_effect(settings: dict[str, Setting]) -> tuple[str, str]:
    """The server and the node as a command reads them now; the server
    ``""`` when none is set."""
    from nr_workbench.tiled.server import DEFAULT_EXPERIMENTS, node_path

    url = settings.get("TILED_URL")
    path = settings.get("TILED_EXPERIMENT_PATH")
    return (
        url.value.strip().rstrip("/") if url is not None else "",
        (node_path(path.value) if path is not None else "") or DEFAULT_EXPERIMENTS,
    )


def _check_wins(given: Address, settings: dict[str, Setting], project: Path) -> None:
    """Stop when the shell or a project's ``.env`` names another server or
    node than *given*: it is read before ``~/.nrw``, so the pull would go
    there.

    Raises:
        click.ClickException: Naming the setting, and where it is set.
    """
    from nr_workbench.env import shown_source

    url, experiments = _in_effect(settings)
    found = {"TILED_URL": url, "TILED_EXPERIMENT_PATH": experiments}
    wanted = {"TILED_URL": given.url, "TILED_EXPERIMENT_PATH": given.experiments}
    for name, value in wanted.items():
        setting = settings.get(name)
        if setting is None or _is_persons(setting) or found[name] == value:
            continue
        raise click.ClickException(
            f"{name} is {found[name]} in {shown_source(setting.source, project)}, "
            f"which nrw reads before ~/.nrw: remove it there to join "
            f"{given.url}/{given.experiments}. {NOTHING_DONE}"
        )


def _ask_first(given: Address, settings: dict[str, Setting], project: Path) -> None:
    """Ask, once, before joining changes what the person's other projects
    use, or sends a key to another server.

    The other projects read ``~/.nrw`` and ``~/.aure``, whatever *settings*,
    read here, take from the shell or a project's ``.env``. A key is named
    when this join would send it to the address's server, and when one kept
    in those files would then be sent there by the other projects.

    Raises:
        click.ClickException: The person said no.
    """
    from nr_workbench.env import persons_settings, shown_source

    def where(setting: Setting) -> str:
        return shown_source(setting.source, project)

    mine = persons_settings()
    url, experiments = _in_effect(mine)
    said: list[str] = []
    if url and (url, experiments) != (given.url, given.experiments):
        sources = sorted(
            {
                where(mine[name])
                for name in ("TILED_URL", "TILED_EXPERIMENT_PATH")
                if name in mine
            }
        )
        said.append(
            f"Your Tiled server is {url}, with its experiments under "
            f"{experiments} (set in {' and '.join(sources)}), and your other "
            "projects use it too."
        )
    keys: list[str] = []
    # The key this join sends: the one read here, when the server read here
    # is not the address's already.
    found = settings.get("TILED_API_KEY")
    sent = (
        found
        if found is not None and found.value and _in_effect(settings)[0] != given.url
        else None
    )
    if sent is not None:
        keys.append(
            f"TILED_API_KEY, set in {where(sent)}, would be sent to {given.url}."
        )
    kept = mine.get("TILED_API_KEY")
    if (
        kept is not None
        and kept.value
        and url != given.url
        and (sent is None or kept.source != sent.source)
    ):
        keys.append(
            f"TILED_API_KEY, set in {where(kept)}, would then be sent to "
            f"{given.url} by your other projects."
        )
    if keys:
        each = "it is a key" if len(keys) == 1 else "each is a key"
        said += [*keys, f"Say yes only if {each} of that server."]
    if not said:
        return
    question = f"Join {given.url}, under {given.experiments}?"
    if not click.confirm(f"{' '.join(said)} {question}", default=False):
        raise click.ClickException(f"Your settings are as they were. {NOTHING_DONE}")


def _target(given: Address, settings: dict[str, Setting], project: Path) -> Server:
    """The server *given* names, with the key a command would send it."""
    from nr_workbench.env import shown_source

    key = settings.get("TILED_API_KEY")
    if key is None or not key.value:
        return Server(given.url, "the address", given.experiments, "the address")
    return Server(
        given.url,
        "the address",
        given.experiments,
        "the address",
        key.value,
        shown_source(key.source, project),
    )


def _find(given: Address, target: Server, project: Path) -> str:
    """Log in to *target* when no login is kept, and find the experiment
    there.

    Returns:
        Whose the login is.

    Raises:
        click.ClickException: The login failed, the server did not answer,
            or the experiment is not there for this login.
    """
    from nr_workbench.tiled.server import (
        TiledSyncError,
        connect,
        experiment_node,
        library,
        talking,
        whoami,
    )

    path = target.experiment_path(given.ipts)
    try:
        tiled = library()
        with talking(target.url, tiled):
            client = connect(project, login=True, to_make=True, using=target)
            who = whoami(client)
            found = experiment_node(client, path) is not None
    except TiledSyncError as exc:
        raise click.ClickException(f"{exc} {NOTHING_DONE}") from exc
    if not found:
        raise click.ClickException(
            f"{path} is not on {target.url}, or not shared with this login. "
            f"{NOTHING_DONE}"
        )
    return who


def values_of(given: Address) -> dict[str, str]:
    """What ``nrw join`` writes into ``~/.nrw`` for *given*.

    Raises:
        click.ClickException: A value is not one nrw writes.
    """
    from nr_workbench.project.envfile import EnvValueError, check_value

    values = {"TILED_URL": given.url, "TILED_EXPERIMENT_PATH": given.experiments}
    try:
        for name, value in values.items():
            check_value(name, value)
    except EnvValueError as exc:
        raise click.ClickException(f"{exc} {NOTHING_DONE}") from exc
    return values


def save_server(given: Address) -> list[str]:
    """Write *given*'s server and node into ``~/.nrw``, changing no other line.

    A new ``~/.nrw`` is readable by its owner only.

    Returns:
        What changed, one line each; empty when it held both already.

    Raises:
        click.ClickException: It cannot be read or written, or a value is not
            one nrw writes.
    """
    from nr_workbench import env
    from nr_workbench.fsutil import atomic_write_bytes
    from nr_workbench.project.envfile import NEW_FILE_MODE, edited

    path = env.USER_ENV_PATH
    values = values_of(given)
    try:
        text = path.read_bytes().decode("utf-8") if path.is_file() else None
    except (OSError, UnicodeError) as exc:
        raise click.ClickException(f"~/.nrw cannot be read: {exc}") from exc
    new, changes = edited(text or "", values)
    if not changes:
        return []
    try:
        atomic_write_bytes(
            path,
            new.encode("utf-8"),
            mode=NEW_FILE_MODE if text is None else None,
        )
    except OSError as exc:
        raise click.ClickException(f"~/.nrw could not be written: {exc}") from exc
    return changes
