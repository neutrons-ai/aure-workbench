"""The person's Tiled server, and a client of it that asks no one to log in.

The server, the node its experiments are under, and the key are
``TILED_URL``, ``TILED_EXPERIMENT_PATH`` and ``TILED_API_KEY``, read as every
other setting is: the shell, the project's ``.env``, ``~/.nrw``, then
``~/.aure``. No server is built in: ``nrw join`` writes the first two into
``~/.nrw`` from an experiment's address.

Only ``nrw tiled login`` and ``nrw join`` start a login. When the server
offers several (the facility's offers ``globus`` and ``password``), nrw asks
which, by name or number, and hands the client that one alone; the client's own question
takes only a number and fails on a name. Tiled's device-code flow then
prints Globus's address and a code, and waits. The client keeps the login in
its own token cache, and renews it; every other command uses what it kept,
and says to log in when there is nothing.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from nr_workbench.env import Setting

#: The node the experiments are under when ``TILED_EXPERIMENT_PATH`` names
#: none. An experiment's own node is ``<it>/<IPTS>``; another process makes
#: it, and its ``autoreduction/``.
DEFAULT_EXPERIMENTS = "projects/isaac"

#: A server's address, as the messages that ask for one show it.
EXAMPLE_URL = "https://tiled.example.org"

#: How an environment that lacks the client gets it: nr-workbench requires it,
#: so installing nr-workbench again brings it. Not ``pip install
#: nr-workbench``: nr-workbench is not on PyPI, so that installs nothing, or
#: someone else's.
INSTALL = (
    "re-run the nr-workbench installer (docs/install.md), "
    "or `pip install -e .` in a clone"
)


class TiledSyncError(Exception):
    """A Tiled command could not do what it was asked; the message says why."""


class NoServer(TiledSyncError):
    """``TILED_URL`` is set nowhere: nrw has no server to ask."""


class LoginNeeded(TiledSyncError):
    """Not logged in to the server, or the login has run out."""


#: What :class:`NoServer` says.
NO_SERVER = (
    "No Tiled server is set: paste the `nrw join` line you were sent, or put "
    f"TILED_URL={EXAMPLE_URL} (your server) in ~/.nrw."
)


@dataclass(frozen=True)
class Server:
    """The server a command would use, and the key it would send.

    Attributes:
        url: The server's address, with no trailing ``/``.
        source: Where it was set, as a person reads it: ``~/.nrw``.
        experiments: The node the experiments are under, with no ``/`` at
            either end.
        experiments_source: Where it was set, or "nrw's default".
        key: ``TILED_API_KEY`` as the person set it, sent instead of a login;
            ``None`` when unset.
        key_source: Where the key was set.
    """

    url: str
    source: str
    experiments: str = DEFAULT_EXPERIMENTS
    experiments_source: str = "nrw's default"
    key: str | None = None
    key_source: str = ""

    def experiment_path(self, ipts: str) -> str:
        """The experiment's own node on the server: ``projects/isaac/IPTS-1``."""
        return f"{self.experiments}/{ipts}"

    def address(self, ipts: str) -> str:
        """The experiment's address, which ``nrw join`` takes."""
        return f"{self.url}/{self.experiment_path(ipts)}"


def server(root: Path | None = None, *, to_make: bool = False) -> Server:
    """The person's server, where its experiments are, and the key.

    Args:
        root: The project.
        to_make: *root* is a folder still to make a project of. Its settings
            are read as its commands will read them once it is one: from its
            own ``.env`` when it holds one, and from no ``.env`` above it.

    Raises:
        NoServer: ``TILED_URL`` is set nowhere, or set empty.
        TiledSyncError: ``TILED_URL`` names no server, or has a path.
    """
    from nr_workbench.env import shown_source

    settings = settings_for(root, to_make=to_make)
    named = settings.get("TILED_URL")
    if named is None or not named.value.strip():
        raise NoServer(NO_SERVER)
    url = named.value.strip().rstrip("/")
    source = shown_source(named.source, root)
    problem = _url_problem(url)
    if problem is not None:
        raise TiledSyncError(f"TILED_URL, set in {source}, {problem}")
    experiments, experiments_source = DEFAULT_EXPERIMENTS, "nrw's default"
    path = settings.get("TILED_EXPERIMENT_PATH")
    if path is not None and node_path(path.value):
        experiments = node_path(path.value)
        experiments_source = shown_source(path.source, root)
    key = settings.get("TILED_API_KEY")
    if key is not None and key.value:
        return Server(
            url,
            source,
            experiments,
            experiments_source,
            key.value,
            shown_source(key.source, root),
        )
    return Server(url, source, experiments, experiments_source)


def settings_for(
    root: Path | None = None, *, to_make: bool = False
) -> dict[str, Setting]:
    """The settings a command run in *root* reads, each with where it is set.

    Args:
        root: The project.
        to_make: As :func:`server` takes it.
    """
    from nr_workbench.env import where_set

    # A folder with no nrw.toml does not stop the search for a `.env`, which
    # goes on into the folders above it; a project does.
    above = to_make and root is not None and not (Path(root) / ".env").is_file()
    return where_set(root, skip_project=above)


def node_path(text: str) -> str:
    """*text* as a node's path: its parts joined by one ``/``, none at either
    end; ``""`` when it names none."""
    return "/".join(part for part in text.strip().split("/") if part)


def _url_problem(url: str) -> str | None:
    """Why *url* is no server's address; ``None`` when it is one.

    A path is refused because the client would take it for the place
    everything else is under.
    """
    parts = urllib.parse.urlsplit(url)
    if not parts.hostname:
        return "names no server."
    if parts.path not in ("", "/"):
        return f"has a path: give the server alone, such as {EXAMPLE_URL}."
    return None


@dataclass(frozen=True)
class Address:
    """An experiment's address, split: what ``nrw join`` saves and pulls.

    Attributes:
        url: The server, as ``TILED_URL`` holds it.
        experiments: The node the experiments are under, as
            ``TILED_EXPERIMENT_PATH`` holds it.
        ipts: The experiment.
    """

    url: str
    experiments: str
    ipts: str


def parse_address(text: str) -> Address:
    """Split an experiment's address: the server, the node the experiments
    are under, and the IPTS, its last part.

    Raises:
        TiledSyncError: *text* is not one: no ``http(s)://`` server, no node
            before the IPTS, or a last part that is no IPTS.
    """
    from nr_workbench.project.experiment_schema import normalize_ipts

    example = f"{EXAMPLE_URL}/{DEFAULT_EXPERIMENTS}/IPTS-34567"
    parts = urllib.parse.urlsplit(text.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise TiledSyncError(
            f"{text!r} is not an experiment's address: give the whole line you "
            f"were sent, such as `nrw join {example}`."
        )
    path = node_path(parts.path)
    experiments, _, last = path.rpartition("/")
    ipts = normalize_ipts(last)
    if ipts is None or not experiments:
        raise TiledSyncError(
            f"{text} does not end in the node the experiments are under and "
            f"then an IPTS, as {example} does."
        )
    return Address(f"{parts.scheme}://{parts.netloc}", experiments, ipts)


class Library(NamedTuple):
    """The parts of the official client nrw uses: the one place it is loaded."""

    Context: Any
    from_context: Any
    Spec: Any
    CannotRefresh: type[Exception]
    prompt_for_credentials: Any


def library() -> Library:
    """The official client's parts, imported now.

    Raises:
        TiledSyncError: It is not installed.
    """
    try:
        from tiled.client.auth import CannotRefreshAuthentication
        from tiled.client.constructors import from_context
        from tiled.client.context import Context, prompt_for_credentials
        from tiled.structures.core import Spec
    except ImportError as exc:
        raise TiledSyncError(
            f"The Tiled client is not installed here: {INSTALL}."
        ) from exc
    return Library(
        Context, from_context, Spec, CannotRefreshAuthentication, prompt_for_credentials
    )


def choose_login(url: str, providers: list[Any]) -> Any:
    """The login the person chooses of *providers*, which *url* offers: asked
    at the terminal, by name or by number, until the answer is one of them.

    Raises:
        TiledSyncError: The person chose none, with Enter alone.
    """
    import click

    names = [str(provider.provider) for provider in providers]
    click.echo(f"{url} offers these logins:")
    for number, name in enumerate(names, start=1):
        click.echo(f"  {number}  {name}")
    while True:
        answer = click.prompt(
            "Log in with (a name or a number; Enter to cancel)",
            default="",
            show_default=False,
        ).strip()
        if not answer:
            raise TiledSyncError("No login chosen: nothing was done.")
        if answer.isdigit() and 1 <= int(answer) <= len(names):
            return providers[int(answer) - 1]
        for provider, name in zip(providers, names, strict=True):
            if answer.lower() == name.lower():
                return provider
        click.echo(f"Answer {' or '.join(names)}, or 1 to {len(names)}.")


def http_errors() -> tuple[type[Exception], ...]:
    """The errors the client raises when a request fails: the ``HTTPError``
    of each HTTP library installed.

    tiled 0.2.18, the client nrw requires, makes its requests with ``httpx``;
    0.2.23 with ``httpx2``, whose error is not a subclass of ``httpx``'s. Both
    are caught, so that a client of either version is said as nrw's.
    """
    import importlib

    errors: list[type[Exception]] = []
    for name in ("httpx2", "httpx"):
        try:
            errors.append(importlib.import_module(name).HTTPError)
        except ImportError:
            continue
    return tuple(errors)


@contextmanager
def talking(url: str, tiled: Library) -> Iterator[None]:
    """Every way the client, *tiled*, fails while it talks to *url*, said as
    nrw's: the one place they are caught, for every command.

    Raises:
        TiledSyncError: Instead of the client's own error.
    """
    try:
        yield
    except TiledSyncError:
        raise
    except http_errors() as exc:
        raise TiledSyncError(f"{url} did not answer as asked: {exc}") from None
    except tiled.CannotRefresh:
        raise LoginNeeded(
            f"The login for {url} has run out: run `nrw tiled login`."
        ) from None


def connect(
    root: Path | None = None,
    *,
    login: bool = False,
    data_sources: bool = False,
    to_make: bool = False,
    using: Server | None = None,
) -> Any:
    """A client of the person's server, at its root, acting as the person.

    With the key when one is set; otherwise with the login the client keeps.
    A login is started only with *login*, with the one of the server's logins
    the person chooses (:func:`choose_login`) when it offers several. With
    *data_sources*, each node read says what files back it, in the same
    answer. *to_make* is :func:`server`'s. *using* is the server to ask
    instead of the one the settings name.

    Raises:
        TiledSyncError: Not logged in, the server refused or did not answer,
            or the client is not installed.
    """
    chosen = using if using is not None else server(root, to_make=to_make)
    tiled = library()
    with talking(chosen.url, tiled):
        try:
            context, path = tiled.Context.from_any_uri(chosen.url, api_key=chosen.key)
            providers = context.server_info.authentication.providers
            if chosen.key is None and providers and not context.use_cached_tokens():
                if not login:
                    raise LoginNeeded(
                        f"Not logged in to {chosen.url}: run `nrw tiled login`."
                    )
                # What the client's own `authenticate` does, given the one
                # login chosen, so that its question is never asked.
                one = (
                    providers[0]
                    if len(providers) == 1
                    else choose_login(chosen.url, providers)
                )
                tokens = tiled.prompt_for_credentials(context.http_client, [one])
                context.configure_auth(tokens, remember_me=True)
            return tiled.from_context(
                context, node_path_parts=path, include_data_sources=data_sources
            )
        except RuntimeError as exc:
            # The client's own, on connecting: a server that takes keys
            # alone, or a key and a login both.
            raise TiledSyncError(f"{chosen.url}: {exc}") from None


def logout(root: Path | None = None) -> str:
    """End the login the client keeps for the person's server.

    Returns:
        What was done, for a person.

    Raises:
        TiledSyncError: The server could not be asked.
    """
    chosen = server(root)
    if chosen.key is not None:
        return (
            f"TILED_API_KEY, set in {chosen.key_source}, is what nrw sends to "
            f"{chosen.url}: there is no login to end. Remove the key to stop."
        )
    tiled = library()
    with talking(chosen.url, tiled):
        context, _ = tiled.Context.from_any_uri(chosen.url)
        if not context.use_cached_tokens():
            return f"Not logged in to {chosen.url}: nothing to end."
        context.logout()
    return (
        f"Logged out of {chosen.url}: the session is ended there, and forgotten here."
    )


def whoami(client: Any) -> str:
    """Whose the server takes the login to be, as ``id (provider)``."""
    context = client.context
    if not context.server_info.authentication.links:
        # A server with only a key, as a test's is, names no one.
        return "no one named: the server takes keys alone"
    principal = context.whoami() or {}
    return identity_of(principal) or str(principal.get("type") or "no one named")


def identity(client: Any) -> str | None:
    """The identity the server takes the login to be, as ``id (provider)``,
    or ``None`` when it names none: a server that takes keys alone."""
    context = client.context
    if not context.server_info.authentication.links:
        return None
    return identity_of(context.whoami() or {})


def identity_of(principal: dict[str, Any]) -> str | None:
    """A principal's identities, as ``id (provider)``, or ``None``."""
    identities = [
        f"{each.get('id')} ({each.get('provider')})"
        for each in principal.get("identities") or ()
        if isinstance(each, dict)
    ]
    return ", ".join(identities) or None


def experiment_node(client: Any, path: str) -> Any | None:
    """The experiment's own node, at *path*
    (:meth:`Server.experiment_path`); ``None`` when it is not there, or not
    shared with this login: the server says the same for both."""
    try:
        return client[path]
    except KeyError:
        return None


def tags_of(node: Any) -> list[str]:
    """The access tags *node* has: what everything nrw makes in it is given.

    Read from the node's attributes as the server sent them: a tiled 0.2.23
    server sends ``access_tags``, a 0.2.18 server ``access_blob: {"tags":
    ...}``. The client's own ``metadata_copy`` reads one of the two alone, and
    fails on the other server's node.

    A node someone made for themselves alone carries, from a 0.2.23 server,
    ``user:<id>`` or ``service:<id>``: the maker's, never a tag to give
    anything else, and not counted.
    """
    try:
        attributes = node.item["attributes"]
    except (AttributeError, KeyError, TypeError):
        return []
    tags = attributes.get("access_tags")
    if tags is None:
        blob = attributes.get("access_blob")
        tags = blob.get("tags") if isinstance(blob, dict) else None
    return [
        tag
        for tag in tags or ()
        if isinstance(tag, str) and not tag.startswith(("user:", "service:"))
    ]
