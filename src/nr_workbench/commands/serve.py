"""``nrw serve`` -- the web view of a project, and its Experiment page."""

from __future__ import annotations

from pathlib import Path

import click

from nr_workbench.project.layout import ProjectLayout, ProjectNotFoundError

#: The port served on when none is chosen and no other program holds it.
DEFAULT_PORT = 8765

#: How many ports, from :data:`DEFAULT_PORT` on, are tried when none is chosen.
PORTS_TRIED = 20


def run_serve(
    *,
    root: str | None = None,
    host: str = "127.0.0.1",
    port: int | None = None,
    debug: bool = False,
    open_page: str | None = None,
) -> None:
    """Serve the project UI.

    Args:
        root: Project root. Discovered from the working directory if omitted.
        host: Interface to bind to.
        port: Port to listen on. ``None``: :data:`DEFAULT_PORT`, or the next
            one free when another program holds it.
        debug: Enable the Flask reloader and debugger.
        open_page: A page, such as ``/experiment``, to open in the browser
            once the server answers.

    Raises:
        click.ClickException: If no project can be found, *port* is taken, or
            no port tried is free.
    """
    # Imported here rather than at module scope so that `nrw --help` does not
    # pay for Flask, matching how every other command treats its heavy deps.
    from nr_workbench.web.app import create_app, is_loopback, run_app

    try:
        layout = (
            ProjectLayout(root=Path(root).resolve())
            if root
            else ProjectLayout.discover()
        )
    except ProjectNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc

    port = port_for(host, port)
    loopback = is_loopback(host)
    reason = ""
    if not loopback:
        reason = (
            f"Bound to {host}, not loopback, so the experiment can be viewed but "
            "not edited. Run `nrw serve` without --host to edit it."
        )

    try:
        app = create_app(
            layout.root,
            writable=not reason,
            read_only_reason=reason,
            bound_host=host,
        )
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc

    overview = app.config["NRW_DATA"].overview()
    shown = f"[{host}]" if ":" in host else host
    click.echo(f"  {overview['name']}  {layout.root}")
    click.echo(f"  {len(overview['samples'])} sample(s), {overview['n_fits']} fit(s)")
    click.echo("")
    click.echo(f"  http://{shown}:{port}/")
    click.echo(f"  http://{shown}:{port}/experiment      the experiment's runs")
    click.echo(
        f"  http://{shown}:{port}/settings        its IPTS, data folder, watcher "
        "and language model"
    )
    click.echo(f"  http://{shown}:{port}/api/overview    the same data as JSON")
    click.echo("")
    _echo_data_folder(layout.root)
    needs_setup = app.config["NRW_SETTINGS"].needs_setup()
    if needs_setup:
        click.echo(
            "  This experiment is not set up yet: nrw needs its IPTS, or the\n"
            "  folder its reduced data is in, before it can watch anything.\n"
        )
    if reason:
        click.echo(f"  {reason}")
    if not loopback:
        click.echo(
            f"\n  ! Bound to {host}. There is no authentication for reading, so "
            "anyone who\n    can reach this port can read the project.",
            err=True,
        )
    if open_page is not None:
        page = f"http://{shown}:{port}{open_page}"
        click.echo(f"  Opening {page} in your browser. Ctrl-C here stops the server.")
        open_when_up(host, port, page)

    try:
        run_app(app, host=host, port=port, debug=debug)
    except OSError as exc:
        raise click.ClickException(
            f"Cannot bind {host}:{port} -- {exc}. "
            "Another server may already be running; try --port."
        ) from exc
    finally:
        # A fit started from the page runs in a process group of its own, so
        # Ctrl-C here does not reach it; stopping the server stops it, rather
        # than leaving it to hold the cores unseen.
        stopped = app.config["NRW_MODELS"].jobs.stop()
        if stopped is not None:
            click.echo(f"  Stopped the {stopped.label}.")


def port_for(host: str, port: int | None) -> int:
    """The port to serve on: *port*, the person's choice; without one,
    :data:`DEFAULT_PORT` or, when another program holds it, the next free one,
    which is said.

    Raises:
        click.ClickException: *port* is taken, or no port tried is free.
    """
    if port is not None:
        if not is_free(host, port):
            raise click.ClickException(
                f"Port {port} is in use by another program: stop it, or choose "
                "another with --port."
            )
        return port
    last = DEFAULT_PORT + PORTS_TRIED - 1
    for candidate in range(DEFAULT_PORT, last + 1):
        if is_free(host, candidate):
            if candidate != DEFAULT_PORT:
                click.echo(
                    f"  Port {DEFAULT_PORT} is in use by another program: "
                    f"serving on {candidate}."
                )
            return candidate
    raise click.ClickException(
        f"Ports {DEFAULT_PORT} to {last} are all in use by other programs: "
        "`nrw serve --port PORT` serves on another."
    )


def is_free(host: str, port: int) -> bool:
    """Whether the web server could listen on *host* and *port*: bound as it
    binds, by the same address family and reusing an address no server
    listens on."""
    import socket

    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def open_when_up(host: str, port: int, page: str) -> None:
    """Open *page* in the browser once a server answers on *port*.

    From a thread, because the server holds this one. Nothing is opened when
    a server answers there already: it is another, and this one cannot bind.
    """
    import socket
    import threading
    import time
    import webbrowser

    def answers() -> bool:
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return True
        except OSError:
            return False

    if answers():
        return

    def wait() -> None:
        for _ in range(50):
            if answers():
                webbrowser.open(page)
                return
            time.sleep(0.2)

    threading.Thread(target=wait, daemon=True).start()


def _echo_data_folder(root: Path) -> None:
    """Which folder the Experiment page will watch, and anything wrong with that.

    From nrw.toml alone, never the data mount. A location typed into a comment
    once left the server on its default folder, and nothing it printed said so.
    """
    from nr_workbench.experiment.config import experiment_config_for
    from nr_workbench.project.config import DEFAULT_EXPERIMENT_LOCATION

    config = experiment_config_for(root)
    folder = config.source.path or config.source.location
    default = config.source.location == DEFAULT_EXPERIMENT_LOCATION
    click.echo(f"  Data folder  {folder}" + ("  (nrw's default)" if default else ""))
    for problem in config.problems:
        click.secho(f"  ! {problem.message}", fg="yellow")
    click.echo("")
