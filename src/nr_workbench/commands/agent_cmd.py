"""``nrw agent limits``: what an unattended session's DREAM fits may ask for.

The limits are ``[agent.limits.dream]`` in ``nrw.toml``
(:func:`~nr_workbench.fitting.settings.read_agent_limits`). This command shows
them and sets them through nrw's own editor of the file, so a program that
starts sessions (nr-watcher) sets them without writing ``nrw.toml`` itself.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import click

from nr_workbench.fitting.settings import (
    METHOD_SETTINGS,
    FitSettingsError,
    read_agent_limits,
)

#: The table the command edits.
TABLE = "agent.limits.dream"


def _current(root: Path) -> dict[str, int]:
    """The DREAM limits ``nrw.toml`` holds now; none when it holds none."""
    try:
        document = tomllib.loads((root / "nrw.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise click.ClickException(f"Could not read nrw.toml: {exc}") from exc
    try:
        return dict(read_agent_limits(document).per_method.get("dream", {}))
    except FitSettingsError as exc:
        raise click.ClickException(f"nrw.toml: {exc}") from exc


def run_limits(
    *,
    root: Path,
    wanted: dict[str, int],
    clear: bool,
    write: bool,
    as_json: bool,
) -> None:
    """Show the DREAM limits; with values or *clear*, preview or make the change.

    Args:
        root: The project.
        wanted: Each limit to set, by DREAM's setting name.
        clear: Take every DREAM limit out.
        write: Write the change; otherwise only show it.
        as_json: Print ``{"limits": ..., "change": ...}``.

    Raises:
        click.ClickException: A value nrw would refuse, contradicting options,
            or a ``nrw.toml`` it cannot edit safely.
    """
    from nr_workbench.project.nrwtoml import write_as_nrw
    from nr_workbench.project.tomlfile import Set, TomlEditError, Unset

    if clear and wanted:
        raise click.ClickException(
            "--clear takes every limit out; give no values with it."
        )
    if write and not (clear or wanted):
        raise click.ClickException(
            "Nothing to write: give a limit, e.g. --samples 100000, or --clear."
        )
    try:
        # The reader's own checks: a limit nrw would refuse is refused here.
        read_agent_limits({"agent": {"limits": {"dream": wanted}}})
    except FitSettingsError as exc:
        raise click.ClickException(str(exc)) from exc

    current = _current(root)
    change = None
    if clear or wanted:
        # Each value doubles as its placeholder, so a commented line such as
        # "# samples = 100000" (nrw's example) is replaced, not repeated.
        keys = (
            {key: Unset(value) for key, value in current.items()}
            if clear
            else {key: Set(value, default=value) for key, value in wanted.items()}
        )
        try:
            change = write_as_nrw(root, {TABLE: keys}, write=write)
        except TomlEditError as exc:
            raise click.ClickException(exc.explained()) from exc
        except OSError as exc:
            raise click.ClickException(f"Could not write nrw.toml: {exc}") from exc
    limits = _current(root) if write else current

    if as_json:
        click.echo(
            json.dumps(
                {
                    "limits": limits,
                    "change": None
                    if change is None
                    else {
                        "changed": change.changed,
                        "written": write and change.changed,
                        "diff": change.diff,
                    },
                },
                indent=2,
            )
        )
        return
    if change is None:
        if limits:
            shown = ", ".join(
                f"{key} = {limits[key]}"
                for key in METHOD_SETTINGS["dream"]
                if key in limits
            )
            click.echo(f"[{TABLE}]: {shown}")
        else:
            click.echo(
                f"[{TABLE}]: no limits; unattended DREAM fits ask for what they like."
            )
        return
    if not change.changed:
        click.echo("  nrw.toml already says that; nothing to change.")
        return
    click.echo(change.diff, nl=False)
    if write:
        click.echo(f"\n  Saved. The previous nrw.toml is kept at {change.backup}.")
    else:
        click.echo("\n  Nothing was written. Run again with --write to save it.")
