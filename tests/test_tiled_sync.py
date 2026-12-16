"""`nrw tiled`: the person's server, a client that asks no one to log in, a
push in which the last writer wins and nothing is made untagged, and the
guard that keeps every Tiled command a person's.

The official client is replaced by a fake at the one place `tiled/server.py`
loads it (`library`), so nothing here needs it installed, or sends anything.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple

import pytest
from click.testing import CliRunner

from nr_workbench import env as env_module
from nr_workbench.agent.guard import judge
from nr_workbench.cli import main
from nr_workbench.provenance.curation import current_user
from nr_workbench.tiled import server as server_module
from nr_workbench.tiled.context import SIGNED, header
from nr_workbench.tiled.server import NoServer, TiledSyncError, connect, server

KEY = "K" * 32

#: The person's server: nrw has none built in.
URL = "https://tiled.example.org"

#: The node the fake's experiments are under: a project's, whose records are
#: the isaac set's. Not nrw's default, so :func:`own_settings` names it.
NODE = "projects/isaac"


def own_settings(text: str, *, node: str | None = NODE) -> None:
    """The person's ``~/.nrw``, where the suite's isolation points it: naming
    :data:`URL` as their server and *node* as where its experiments are (none
    when ``None``, so nrw's default applies), then *text*, whose own settings
    win."""
    named = f"TILED_EXPERIMENT_PATH={node}\n" if node is not None else ""
    env_module.USER_ENV_PATH.write_text(
        f"TILED_URL={URL}\n{named}{text}", encoding="utf-8"
    )
    env_module.USER_ENV_PATH.chmod(0o600)


def project_env(project: Path, text: str) -> None:
    """The project's own ``.env``, which anyone who commits writes."""
    (project / ".env").write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------
# A fake of the official client
# --------------------------------------------------------------------------


class FakeNode:
    """A node: its children by key, its tags, its metadata and specs. What is
    made in it, or written over it, goes in one log the whole tree shares."""

    def __init__(
        self,
        children: dict[str, FakeNode] | None = None,
        *,
        tags: tuple[str, ...] = ("isaac",),
        metadata: dict[str, Any] | None = None,
        specs: tuple[Any, ...] = (),
        log: list[tuple[str, ...]] | None = None,
        content: bytes | None = None,
        keeps_tags: bool = True,
    ) -> None:
        self.content = content
        self.children = dict(children or {})
        self.tags = list(tags)
        # Whether what is made in it keeps the tags it is given: a server
        # drops those a client of another version sends.
        self.keeps_tags = keeps_tags
        self.metadata = dict(metadata or {})
        self.specs = list(specs)
        self.revisions: list[dict[str, Any]] = []
        self.log = log if log is not None else []
        self.key = ""
        self.status = 200
        self.context: Any = (
            SimpleNamespace(http_client=FakeHttp(self)) if content is not None else None
        )
        for child in self.children.values():
            child.share(self.log)

    def share(self, log: list[tuple[str, ...]]) -> None:
        self.log = log
        for child in self.children.values():
            child.share(log)

    def __iter__(self):
        return iter(self.children)

    @property
    def item(self) -> dict[str, Any]:
        """What the client keeps of the node: its own address, and its tags as
        a tiled 0.2.23 server sends them."""
        return {
            "attributes": {
                "access_tags": list(self.tags),
                "structure_family": "container" if self.content is None else "bytes",
            },
            "links": {"self": f"{URL}/api/v1/metadata/{self.key}"},
        }

    def data_sources(self) -> list[Any]:
        """What backs the node: one file, when it holds one."""
        if self.content is None:
            return []
        return [SimpleNamespace(assets=[SimpleNamespace(id=7, is_directory=False)])]

    def items(self) -> list[tuple[str, FakeNode]]:
        return list(self.children.items())

    def create_container(
        self, key: str, *, metadata=None, specs=None, access_tags=None
    ) -> FakeNode:
        assert key not in self.children, f"{key} made twice"
        made = FakeNode(
            tags=tuple(access_tags or ()) if self.keeps_tags else (),
            metadata=metadata,
            specs=tuple(specs or ()),
            log=self.log,
            keeps_tags=self.keeps_tags,
        )
        made.key = key
        self.children[key] = made
        self.log.append(("create", key, *sorted(access_tags or ())))
        return made

    def replace_metadata(self, metadata=None, specs=None, access_tags=None) -> None:
        assert access_tags is None, "a replace leaves the tags"
        # As Tiled does: what a replace replaces is kept, numbered, with when.
        self.revisions.append(
            {
                "revision_number": len(self.revisions) + 1,
                "attributes": {
                    "metadata": dict(self.metadata),
                    "specs": list(self.specs),
                    "time_updated": REPLACED + timedelta(minutes=len(self.revisions)),
                },
            }
        )
        self.metadata = dict(metadata or {})
        if specs is not None:
            self.specs = list(specs)
        self.log.append(("replace", self.key))

    @property
    def metadata_revisions(self) -> FakeRevisions:
        """What the client's ``metadata_revisions`` gives: the versions
        replaced, by position, oldest first."""
        return FakeRevisions(self.revisions)

    def __getitem__(self, key: str) -> FakeNode:
        node = self
        for part in key.strip("/").split("/"):
            node = node.children[part]
        return node


class FakeRevisions:
    """The client's ``MetadataRevisions``: a length, and one revision by its
    position."""

    def __init__(self, revisions: list[dict[str, Any]]) -> None:
        self.revisions = revisions

    def __len__(self) -> int:
        return len(self.revisions)

    def __getitem__(self, position: int) -> dict[str, Any]:
        assert isinstance(position, int), "nrw reads revisions one by one"
        return self.revisions[position]


#: When the fake's first revision was replaced; each later one a minute on.
REPLACED = datetime(2026, 12, 1, 19, 16, 50, tzinfo=UTC)


class FakeHttp:
    """A file node's ``context.http_client``: it serves the node's file, or
    the refusal its ``status`` says, and keeps what it was asked."""

    def __init__(self, node: FakeNode) -> None:
        self.node = node
        self.asked: list[tuple[str, dict[str, Any], str]] = []

    def get(self, url: str, *, params=None, headers=None) -> FakeResponse:
        self.asked.append(
            (url, dict(params or {}), (headers or {}).get("Accept-Encoding"))
        )
        return FakeResponse(self.node.content or b"", self.node.status)


class FakeResponse:
    """An answer, as httpx gives it."""

    def __init__(self, content: bytes, status: int) -> None:
        self.content = content
        self.status = status

    def raise_for_status(self) -> None:
        import httpx

        request = httpx.Request("GET", f"{URL}/api/v1/asset/bytes/x")
        httpx.Response(self.status, request=request).raise_for_status()


class FakeSpec(NamedTuple):
    """The client's ``Spec``: a name, and a version."""

    name: str
    version: str | None = None


class CannotRefresh(Exception):
    """The client's ``CannotRefreshAuthentication``: the login ran out."""


class FakeContext:
    """What the client's ``Context`` is asked by nrw."""

    def __init__(self, *, providers: tuple[str, ...] = ("globus",), kept=False):
        self.server_info = SimpleNamespace(
            authentication=SimpleNamespace(
                providers=[SimpleNamespace(provider=name) for name in providers],
                # A server with logins names its routes; one with keys alone,
                # none.
                links={"whoami": "/api/v1/auth/whoami"} if providers else None,
            )
        )
        self.http_client = object()
        self.kept = kept
        # Each login: the providers the client was given, and whether it was
        # kept.
        self.logins: list[tuple[list[str], bool]] = []
        self.offered: list[str] = []
        self.logged_out = False
        self.principal: dict[str, Any] = {
            "type": "user",
            "identities": [{"id": "someone@ornl.gov", "provider": "globus"}],
        }

    def use_cached_tokens(self) -> bool:
        return self.kept

    def prompt_for_credentials(self, http_client: Any, providers: list[Any]) -> dict:
        """The client's: asks its own question only when given several."""
        assert http_client is self.http_client
        self.offered = [provider.provider for provider in providers]
        return {"access_token": "a", "refresh_token": "r"}

    def configure_auth(self, tokens: dict, remember_me: bool = True) -> None:
        self.logins.append((self.offered, remember_me))
        self.kept = True

    def logout(self) -> None:
        self.logged_out = True
        self.kept = False

    def whoami(self) -> dict[str, Any]:
        return self.principal


class FakeTiled:
    """The client's ``Context`` and ``from_context``, over one fake server."""

    def __init__(self, root: FakeNode | None = None, **context: Any) -> None:
        self.root = root or FakeNode()
        self.context = FakeContext(**context)
        self.asked: list[tuple[str, str | None]] = []
        # Whether each client made asked for what backs each node with it.
        self.data_sources: list[bool] = []

    def library(self) -> server_module.Library:
        fake = self

        class Context:
            @staticmethod
            def from_any_uri(url: str, *, api_key: str | None = None):
                fake.asked.append((url, api_key))
                return fake.context, []

        def from_context(
            context: FakeContext, node_path_parts=(), include_data_sources=False
        ):
            fake.data_sources.append(include_data_sources)
            fake.root.context = context
            return fake.root

        return server_module.Library(
            Context,
            from_context,
            FakeSpec,
            CannotRefresh,
            fake.context.prompt_for_credentials,
        )


@pytest.fixture
def tiled(monkeypatch, tmp_path: Path) -> FakeTiled:
    """The fake, loaded where the real client would be, as the person's
    server; its token cache in the test's own folder, never the person's."""
    fake = FakeTiled(FakeNode({"projects": FakeNode({"isaac": FakeNode({})})}))
    monkeypatch.setattr(server_module, "library", fake.library)
    monkeypatch.setenv("TILED_CACHE_DIR", str(tmp_path / "tiled-cache"))
    own_settings("")
    return fake


@pytest.fixture(params=["httpx2", "httpx"])
def http(request) -> Any:
    """The HTTP library a request fails in: each one a client in nrw's range
    uses, when it is installed."""
    return pytest.importorskip(request.param)


def on_tiled(fake: FakeTiled, ipts: str = "IPTS-00001", **node: Any) -> FakeNode:
    experiment = FakeNode(**node)
    experiment.share(fake.root.log)
    fake.root[NODE].children[ipts] = experiment
    return experiment


# --------------------------------------------------------------------------
# The person's server, and the key
# --------------------------------------------------------------------------


def test_no_server_is_built_in_so_a_command_says_how_to_name_one(
    project: Path,
) -> None:
    with pytest.raises(NoServer):
        server(project)

    shown = nrw("status", "--root", str(project))

    assert shown.exit_code == 1
    assert "No Tiled server is set" in shown.output and "nrw join" in shown.output


def test_the_server_is_the_one_the_person_names(project: Path) -> None:
    own_settings("TILED_URL=https://tiled-test.example.org/\n")

    chosen = server(project)

    assert chosen.url == "https://tiled-test.example.org"
    assert chosen.source.endswith(".nrw")


def test_the_experiments_are_under_neutrons_ref_l_unless_the_person_names_another(
    project: Path,
) -> None:
    own_settings("", node=None)
    chosen = server(project)

    assert (chosen.experiments, chosen.experiments_source) == (
        "neutrons/REF_L",
        "nrw's default",
    )
    assert chosen.experiment_path("IPTS-1") == "neutrons/REF_L/IPTS-1"

    own_settings("TILED_EXPERIMENT_PATH=/beamlines/ref_l/\n")
    chosen = server(project)

    assert chosen.experiment_path("IPTS-1") == "beamlines/ref_l/IPTS-1"
    assert chosen.address("IPTS-1") == f"{URL}/beamlines/ref_l/IPTS-1"
    assert chosen.experiments_source.endswith(".nrw")


def test_a_command_looks_for_the_experiment_under_the_path_set(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    elsewhere = FakeNode({"ref_l": FakeNode({"IPTS-00001": FakeNode()})})
    elsewhere.share(tiled.root.log)
    tiled.root.children["beamlines"] = elsewhere
    own_settings("TILED_EXPERIMENT_PATH=beamlines/ref_l\n")

    found = json.loads(nrw("status", "--root", str(project), "--json").output)

    assert found["experiment"] == "beamlines/ref_l/IPTS-00001"
    assert found["experiment_found"]
    assert found["address"] == f"{URL}/beamlines/ref_l/IPTS-00001"


def test_the_persons_key_is_sent_and_said_where_it_is_set(project: Path) -> None:
    own_settings(f"TILED_API_KEY={KEY}\n")

    chosen = server(project)

    assert chosen.key == KEY and chosen.key_source.endswith(".nrw")


def test_an_address_with_a_path_is_refused(project: Path) -> None:
    """The client would take the path for the place everything is under."""
    own_settings(f"TILED_URL={URL}/api/v1\n")

    with pytest.raises(TiledSyncError, match="has a path"):
        server(project)


# --------------------------------------------------------------------------
# Connecting, and logging in
# --------------------------------------------------------------------------


def test_a_client_not_installed_says_how_to_install_it(project: Path, monkeypatch):
    import sys

    own_settings("")
    monkeypatch.setitem(sys.modules, "tiled.client.constructors", None)

    with pytest.raises(TiledSyncError, match="re-run the nr-workbench installer"):
        connect(project)


def test_a_server_that_does_not_answer_the_real_client_is_said_as_nrws(
    project: Path, monkeypatch, tmp_path: Path
) -> None:
    """The installed client's own request, failing in its own HTTP library:
    the failure the fakes stand in for."""
    import socket

    pytest.importorskip("tiled.client")
    import stamina

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed = probe.getsockname()[1]
    own_settings(f"TILED_URL=http://127.0.0.1:{closed}\n")
    monkeypatch.setenv("TILED_CACHE_DIR", str(tmp_path / "tiled-cache"))

    # One attempt, not the client's retries and their waits.
    with stamina.set_testing(True), pytest.raises(TiledSyncError) as raised:
        connect(project)

    assert f"http://127.0.0.1:{closed} did not answer as asked" in str(raised.value)


def test_a_command_never_starts_a_login(project: Path, tiled: FakeTiled) -> None:
    """Only `nrw tiled login` prints Globus's address and waits."""
    with pytest.raises(TiledSyncError, match="run `nrw tiled login`"):
        connect(project)

    assert tiled.context.logins == []


def test_a_login_is_started_when_asked_and_kept_by_the_client(
    project: Path, tiled: FakeTiled
) -> None:
    client = connect(project, login=True)

    assert tiled.context.logins == [(["globus"], True)]
    assert client is tiled.root


def test_with_the_persons_key_no_login_is_looked_for(
    project: Path, tiled: FakeTiled
) -> None:
    own_settings(f"TILED_API_KEY={KEY}\n")

    connect(project)

    assert tiled.asked == [(URL, KEY)]
    assert tiled.context.logins == []


@pytest.mark.parametrize(
    ("failure", "said"),
    [
        ("no-answer", f"{URL} did not answer as asked: refused"),
        ("the-clients-own", f"{URL}: a key and a login both"),
    ],
)
def test_the_clients_failures_on_connecting_are_said_as_nrws(
    project: Path, monkeypatch, http: Any, failure: str, said: str
) -> None:
    class Context:
        @staticmethod
        def from_any_uri(url: str, *, api_key=None):
            if failure == "no-answer":
                raise http.ConnectError("refused")
            raise RuntimeError("a key and a login both")

    own_settings("")
    monkeypatch.setattr(
        server_module,
        "library",
        lambda: server_module.Library(Context, None, None, CannotRefresh, None),
    )

    with pytest.raises(TiledSyncError) as raised:
        connect(project)

    assert str(raised.value) == said


def test_a_login_that_has_run_out_says_to_log_in_again(
    project: Path, tiled: FakeTiled, monkeypatch
) -> None:
    tiled.context.kept = True
    parts = tiled.library()

    def run_out(*args: Any, **kwargs: Any) -> None:
        raise CannotRefresh("Server rejected attempt to refresh token.")

    monkeypatch.setattr(
        server_module, "library", lambda: parts._replace(from_context=run_out)
    )

    shown = nrw("status", "--root", str(project))

    assert shown.exit_code == 1
    assert f"The login for {URL} has run out" in shown.output


def test_logging_out_ends_the_kept_login(project: Path, tiled: FakeTiled) -> None:
    tiled.context.kept = True

    said = server_module.logout(project)

    assert tiled.context.logged_out
    assert f"Logged out of {URL}" in said


def test_with_a_key_there_is_no_login_to_end(project: Path, tiled: FakeTiled) -> None:
    own_settings(f"TILED_API_KEY={KEY}\n")

    said = server_module.logout(project)

    assert "no login to end" in said and tiled.asked == []


# --------------------------------------------------------------------------
# `nrw tiled login`, `logout` and `status`
# --------------------------------------------------------------------------


def nrw(*args: str):
    return CliRunner().invoke(main, ["tiled", *args])


def test_status_says_whose_the_login_is_and_what_the_experiment_holds(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    on_tiled(tiled, tags=("isaac", "ipts-1"))

    shown = nrw("status", "--root", str(project))
    found = json.loads(nrw("status", "--root", str(project), "--json").output)

    assert shown.exit_code == 0, shown.output
    assert "someone@ornl.gov (globus)" in shown.output
    assert "tagged isaac, ipts-1" in shown.output
    assert "not made yet" in shown.output
    assert found["experiment"] == "projects/isaac/IPTS-00001"
    assert (found["experiment_found"], found["context_found"]) == (True, False)
    # Last, the line its owner sends a collaborator.
    assert shown.output.rstrip().endswith(
        f"invite      nrw join {URL}/projects/isaac/IPTS-00001"
    )


def test_status_of_an_experiment_not_on_tiled_says_so(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True

    shown = nrw("status", "--root", str(project))

    assert shown.exit_code == 0, shown.output
    assert "not there, or not shared with this login" in shown.output


def test_status_without_a_login_says_how_to_log_in(
    project: Path, tiled: FakeTiled
) -> None:
    shown = nrw("status", "--root", str(project))

    assert shown.exit_code == 1
    assert "nrw tiled login" in shown.output and tiled.context.logins == []


def test_login_with_a_key_set_says_to_remove_it(project: Path, tiled: FakeTiled):
    own_settings(f"TILED_API_KEY={KEY}\n")

    shown = nrw("login", "--root", str(project))

    assert shown.exit_code == 1 and "remove it to log in" in shown.output
    assert KEY not in shown.output


def test_login_logs_in_and_says_as_whom(project: Path, tiled: FakeTiled) -> None:
    shown = nrw("login", "--root", str(project))

    assert shown.exit_code == 0, shown.output
    assert "as someone@ornl.gov (globus)" in shown.output


@pytest.fixture
def two_logins(tiled: FakeTiled) -> FakeTiled:
    """A server that offers two logins, as the facility's does."""
    tiled.context.server_info.authentication.providers = [
        SimpleNamespace(provider="globus"),
        SimpleNamespace(provider="password"),
    ]
    return tiled


def logging_in(project: Path, answers: str):
    """`nrw tiled login`, with *answers* typed at its question."""
    return CliRunner().invoke(
        main, ["tiled", "login", "--root", str(project)], input=answers
    )


@pytest.mark.parametrize(
    ("answers", "chosen"),
    [
        ("globus\n", "globus"),
        ("1\n", "globus"),
        ("2\n", "password"),
        ("  Globus \n", "globus"),
        ("orcid\n3\nglobus\n", "globus"),
    ],
    ids=["by-name", "by-number", "the-other", "as-typed", "asked-again"],
)
def test_login_asks_which_login_by_name_or_number_and_gives_the_client_that_one(
    project: Path, two_logins: FakeTiled, answers: str, chosen: str
) -> None:
    """The client's own question takes a number alone, and fails on a name."""
    shown = logging_in(project, answers)

    assert shown.exit_code == 0, shown.output
    assert "  1  globus\n  2  password\n" in shown.output
    assert two_logins.context.logins == [([chosen], True)]


def test_a_login_answered_with_neither_is_asked_again(
    project: Path, two_logins: FakeTiled
) -> None:
    shown = logging_in(project, "orcid\nglobus\n")

    assert shown.exit_code == 0, shown.output
    assert "Answer globus or password, or 1 to 2." in shown.output


def test_a_login_cancelled_with_enter_logs_nothing_in(
    project: Path, two_logins: FakeTiled
) -> None:
    shown = logging_in(project, "\n")

    assert shown.exit_code == 1
    assert "No login chosen: nothing was done." in shown.output
    assert "Traceback" not in shown.output
    assert two_logins.context.logins == []


def test_a_server_with_one_login_is_not_asked_which(
    project: Path, tiled: FakeTiled
) -> None:
    shown = logging_in(project, "")

    assert shown.exit_code == 0, shown.output
    assert "offers these logins" not in shown.output
    assert tiled.context.logins == [(["globus"], True)]


# --------------------------------------------------------------------------
# The guard
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "nrw tiled status",
        "nrw tiled login",
        "cd x && nrw tiled push",
        f"tiled login {URL}",
        f"nrw join {URL}/projects/isaac/IPTS-1",
        "cd x && python -m nr_workbench.cli join x",
        "tiled api_key create",
        "/opt/conda/bin/tiled tree /projects",
        "python -m tiled whoami",
        "bash -c 'tiled logout'",
    ],
)
def test_the_hook_refuses_every_tiled_command(command: str) -> None:
    verdict = judge(command)

    assert not verdict.allowed and verdict.rule == "tiled"


@pytest.mark.parametrize(
    "command",
    [
        "grep tiled notes.md",
        "nrw fit ls --tiled-x",
        "grep join notes.md",
        "nrw fit run fit.py --note join",
    ],
)
def test_the_hook_lets_the_word_alone_through(command: str) -> None:
    assert judge(command).allowed


# --------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("installed", "settings", "said"),
    [
        (False, "", "client is not installed"),
        (True, f"TILED_API_KEY={KEY}\n", "TILED_API_KEY is sent"),
        (True, "", "the Tiled client's login"),
    ],
    ids=["not-installed", "a-key", "the-clients-login"],
)
def test_doctor_says_where_tiled_commands_would_go_and_with_what(
    monkeypatch, installed: bool, settings: str, said: str
) -> None:
    import importlib.util

    from nr_workbench.commands import doctor

    own_settings(settings)
    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a: (
            (object() if installed else None) if name == "tiled" else real(name, *a)
        ),
    )

    (check,) = doctor._tiled_checks()

    assert said in check.detail and KEY not in check.detail
    assert check.detail.startswith(f"{URL} (")


def test_doctor_says_no_server_is_set_and_how_to_set_one() -> None:
    """Tiled is optional: a project of one's own needs no server."""
    from nr_workbench.commands import doctor

    (check,) = doctor._tiled_checks()

    assert check.status == "ok"
    assert "no server set" in check.detail and "nrw join" in check.detail


def test_doctor_warns_of_an_address_no_command_would_use() -> None:
    from nr_workbench.commands import doctor

    own_settings(f"TILED_URL={URL}/api/v1\n")

    (check,) = doctor._tiled_checks()

    assert check.status == "warn" and "has a path" in check.detail


# --------------------------------------------------------------------------
# `nrw tiled push`
# --------------------------------------------------------------------------

NOW = "2026-10-27T12:00:00Z"


def catalogued(project: Path, **sample: Any) -> None:
    """A sample and two of its runs, in the project's own catalog."""
    from nr_workbench.experiment.model import RunChange, RunKey, SampleChange
    from nr_workbench.experiment.store import ParquetCatalogStore

    ParquetCatalogStore.for_project(project).update(
        runs=[
            RunChange(RunKey(234277), 0, {"sample_id": "S1", "condition": "OCV"}),
            RunChange(RunKey(234280), 0, {"sample_id": "S1", "condition": "CA"}),
        ],
        samples=[SampleChange("S1", 0, {"title": "Cu/Pt", **sample})],
        now=NOW,
        how="test",
    )


def pushed(project: Path, *args: str):
    return nrw("push", "--root", str(project), "--yes", *args)


@pytest.fixture
def ready(project: Path, tiled: FakeTiled) -> FakeNode:
    """Logged in, the experiment on Tiled, two runs and a sample to push."""
    tiled.context.kept = True
    catalogued(project)
    return on_tiled(tiled, tags=("isaac", "ipts-1"))


def test_a_first_push_makes_the_catalog_with_the_experiments_tags(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "Pushed 3 record(s)." in shown.output
    tags = ("ipts-1", "isaac")
    assert tiled.root.log == [
        ("create", "context", *tags),
        ("create", "runs", *tags),
        ("create", "samples", *tags),
        # The sample before its runs: no reader meets a run whose sample is
        # not there yet.
        ("create", "S1", *tags),
        ("create", "234277-steady", *tags),
        ("create", "234280-steady", *tags),
    ]
    context = ready["context"]
    assert context.metadata == header(
        "IPTS-00001", "projects/isaac/IPTS-00001", server(project).url
    )
    assert context.specs == [FakeSpec("context-experiment", "1")]
    run = ready["context/runs/234277-steady"]
    assert run.specs == [FakeSpec("context-run", "2")]
    assert (run.metadata["run"], run.metadata["sample_id"]) == (234277, "S1")
    assert ready["context/samples/S1"].metadata["title"] == "Cu/Pt"


def described(project: Path, rev: int = 0, **fields: str) -> None:
    """The experiment's own context, in the project's catalog."""
    from nr_workbench.experiment.model import ExperimentChange
    from nr_workbench.experiment.store import ParquetCatalogStore

    ParquetCatalogStore.for_project(project).update(
        experiment=ExperimentChange(rev, fields), now=NOW, how="test"
    )


def test_a_push_writes_the_experiments_context_into_contexts_metadata(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    described(project, summary="Does Li plate on Cu?")

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "+ the experiment's context: summary, notes" in shown.output
    assert "Pushed 3 record(s) and the experiment's context." in shown.output
    metadata = ready["context"].metadata
    signed = {name: metadata["experiment"].pop(name) for name in SIGNED}
    assert metadata == {
        **header("IPTS-00001", "projects/isaac/IPTS-00001", server(project).url),
        "experiment": {
            "summary": "Does Li plate on Cu?",
            "notes": "",
        },
    }
    assert signed["pushed_by"] == current_user()
    assert signed["pushed_as"] == "someone@ornl.gov (globus)"
    assert signed["pushed_at"].endswith("Z")


def test_a_push_that_changes_no_context_leaves_the_context_in_place(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    """The header is merged over context/'s metadata on every push; the
    experiment's own context there is not the header's to touch."""
    described(project, summary="Does Li plate on Cu?")
    pushed(project)
    first = dict(ready["context"].metadata["experiment"])
    from nr_workbench.experiment.model import RunChange, RunKey
    from nr_workbench.experiment.store import ParquetCatalogStore

    ParquetCatalogStore.for_project(project).update(
        runs=[RunChange(RunKey(234277), 1, {"note": "realigned"})], now=NOW, how="test"
    )

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert ready["context"].metadata["experiment"] == first, "and who pushed it"
    status = json.loads(nrw("status", "--root", str(project), "--json").output)
    assert status["experiment_context"]["state"] == "same"


def test_a_changed_context_replaces_tileds_and_keeps_others_keys(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    """The last writer wins for nrw's three fields, and what another program
    keeps beside them stays."""
    described(project, summary="First.")
    pushed(project)
    context = ready["context"]
    context.metadata["beamline"] = "BL-4B"
    context.metadata["experiment"]["proposal"] = "IPTS-00001 abstract"
    described(project, rev=1, summary="Second.")

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "~ the experiment's context: summary" in shown.output
    assert tiled.root.log[-1] == ("replace", "context")
    assert context.metadata["beamline"] == "BL-4B"
    assert {
        name: value
        for name, value in context.metadata["experiment"].items()
        if name not in SIGNED
    } == {
        "summary": "Second.",
        "notes": "",
        "proposal": "IPTS-00001 abstract",
    }

    again = pushed(project)

    assert "Tiled already holds this catalog." in again.output


def test_a_catalog_with_only_the_experiments_context_is_pushed(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    experiment = on_tiled(tiled, tags=("isaac",))
    described(project, notes="Cu/Pt in LiPF6.")

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "nothing to push" not in shown.output
    assert experiment["context"].metadata["experiment"]["notes"] == "Cu/Pt in LiPF6."


def test_a_first_context_onto_a_catalog_pushed_before_is_new_there(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    """As IPTS-37740's: context/ made by an earlier push, with no context of
    the experiment in it yet. A record Tiled has no copy of is new."""
    pushed(project)
    described(project, summary="Does Li plate on Cu?")

    before = nrw("status", "--root", str(project))
    shown = pushed(project)

    assert "the experiment's context not there yet" in before.output
    assert "+ the experiment's context: summary, notes" in shown.output
    assert tiled.root.log[-1] == ("replace", "context")


def test_status_says_whether_the_experiments_context_matches(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    described(project, summary="First.")
    pushed(project)
    same = nrw("status", "--root", str(project), "--json")
    described(project, rev=1, summary="Second.")

    differs = nrw("status", "--root", str(project))

    assert json.loads(same.output)["experiment_context"] == {
        "state": "same",
        "changed": [],
    }
    assert "the experiment's context different: summary" in differs.output


def test_a_push_of_what_tiled_holds_already_writes_nothing(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    pushed(project)
    before = list(tiled.root.log)

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "Tiled already holds this catalog." in shown.output
    assert tiled.root.log == before


def test_an_overwrite_writes_over_tileds_copy_and_another_programs_fields_stay(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    pushed(project)
    sample = ready["context/samples/S1"]
    sample.metadata["title"] = "Changed on Tiled"
    sample.metadata["beamline_note"] = "kept by another program"
    sample.specs.append(FakeSpec("beamline-note", "2"))
    from nr_workbench.experiment.model import SampleChange
    from nr_workbench.experiment.store import ParquetCatalogStore

    ParquetCatalogStore.for_project(project).update(
        samples=[SampleChange("S1", 1, {"title": "Cu/Pt, annealed"})],
        now=NOW,
        how="test",
    )

    shown = pushed(project, "--overwrite")

    assert shown.exit_code == 0, shown.output
    assert "0 new, 1 changed, 2 the same" in shown.output
    assert sample.metadata["title"] == "Cu/Pt, annealed"
    assert sample.metadata["beamline_note"] == "kept by another program"
    assert sample.specs == [
        FakeSpec("context-sample", "2"),
        FakeSpec("beamline-note", "2"),
    ]
    assert sample.tags == ["isaac", "ipts-1"]


def test_a_record_tiled_alone_holds_is_left_and_said(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    pushed(project)
    ready["context/samples"].create_container("S9", metadata={"title": "theirs"})

    shown = pushed(project)
    status = json.loads(nrw("status", "--root", str(project), "--json").output)

    assert "Tiled already holds this catalog." in shown.output
    assert "S9" in ready["context/samples"].children
    assert status["only_on_tiled"] == ["samples/S9"]
    assert status["records"]["same"] == [
        "runs/234277-steady",
        "runs/234280-steady",
        "samples/S1",
    ]


def test_a_record_made_in_a_container_on_tiled_takes_that_containers_tags(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    """Its parent's, as read, not the experiment's: a container someone has
    shared more narrowly keeps what is made in it as narrow."""
    from nr_workbench.experiment.model import RunChange, RunKey
    from nr_workbench.experiment.store import ParquetCatalogStore

    pushed(project)
    ready["context/runs"].tags = ["isaac", "ipts-1", "runs-only"]
    ParquetCatalogStore.for_project(project).update(
        runs=[RunChange(RunKey(234281), 0, {"sample_id": "S1"})], now=NOW, how="test"
    )

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert tiled.root.log[-1] == (
        "create",
        "234281-steady",
        "ipts-1",
        "isaac",
        "runs-only",
    )


def test_nothing_is_made_where_there_are_no_tags_to_give(
    project: Path, tiled: FakeTiled
) -> None:
    """A node made without them is its maker's alone: an empty catalog to
    everyone else on the experiment, with no error anywhere."""
    tiled.context.kept = True
    catalogued(project)
    on_tiled(tiled, tags=())

    shown = pushed(project)

    assert shown.exit_code == 1
    assert "has no access tags" in shown.output
    assert tiled.root.log == []


def test_a_server_that_drops_the_tags_stops_the_push_at_the_first_node(
    project: Path, tiled: FakeTiled
) -> None:
    """A client of another version than the server's sends tags the server
    does not read: what is made is its maker's alone, and the push says so
    rather than make the rest the same way."""
    tiled.context.kept = True
    catalogued(project)
    on_tiled(tiled, tags=("isaac", "ipts-1"), keeps_tags=False)

    shown = pushed(project)

    assert shown.exit_code == 1
    assert (
        "context/ was made on Tiled without the tags it was given (isaac, ipts-1): "
        "it has none"
    ) in shown.output
    assert "Nothing more was made." in shown.output
    assert tiled.root.log == [("create", "context", "ipts-1", "isaac")]


def test_a_server_that_keeps_the_tags_is_read_back_once_per_push(
    project: Path, tiled: FakeTiled, monkeypatch
) -> None:
    from nr_workbench.tiled import context as context_module

    tiled.context.kept = True
    catalogued(project)
    on_tiled(tiled, tags=("isaac",))
    read: list[str] = []
    real = context_module._kept
    monkeypatch.setattr(
        context_module,
        "_kept",
        lambda node, given, where: (read.append(where), real(node, given, where)),
    )

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert read == ["context/"]


@pytest.mark.parametrize(
    ("access", "tags"),
    [
        ({"access_tags": ["isaac", "ipts-1"]}, ["isaac", "ipts-1"]),
        ({"access_blob": {"tags": ["isaac", "ipts-1"]}}, ["isaac", "ipts-1"]),
        ({"access_blob": {"user": "someone"}}, []),
        ({"access_tags": ["user:someone"]}, []),
        ({"access_blob": {}}, []),
    ],
    ids=[
        "a-0.2.23-server",
        "a-0.2.18-server",
        "a-persons-own-0.2.18",
        "a-persons-own-0.2.23",
        "untagged",
    ],
)
def test_the_tags_are_read_from_the_clients_node_as_each_server_sends_them(
    access: dict[str, Any], tags: list[str]
) -> None:
    """Read from what the server sent, they are read alike from a 0.2.18
    server's node and a 0.2.23 server's. Each node is the client's own, made
    from the attributes a local server of that version sends."""
    pytest.importorskip("tiled.client")
    from tiled.client.container import Container

    from nr_workbench.tiled.server import tags_of

    attributes = {
        "ancestors": ["projects", "isaac"],
        "structure_family": "container",
        "specs": [],
        "metadata": {},
        "structure": None,
        "sorting": None,
        "data_sources": None,
        **access,
    }
    item = {"id": "IPTS-00001", "links": {}, "attributes": attributes}
    node = Container(None, item=item, structure_clients=None)

    assert tags_of(node) == tags


def test_a_dry_run_says_what_would_be_written_and_writes_nothing(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    shown = pushed(project, "--dry-run")

    assert shown.exit_code == 0, shown.output
    assert "3 new, 0 changed, 0 the same" in shown.output
    assert "+ samples/S1" in shown.output and "+ runs/234277-steady" in shown.output
    assert "Nothing written (--dry-run)." in shown.output
    assert tiled.root.log == []


def test_a_push_not_confirmed_writes_nothing(
    project: Path, tiled: FakeTiled, ready: FakeNode
) -> None:
    shown = CliRunner().invoke(
        main, ["tiled", "push", "--root", str(project)], input="n\n"
    )

    assert shown.exit_code == 1
    assert "for everyone on the experiment" in shown.output
    assert "Aborted!" in shown.output and "Error" not in shown.output
    assert tiled.root.log == []


def test_a_push_stopped_partway_says_what_it_wrote_and_the_next_finishes(
    project: Path, tiled: FakeTiled, ready: FakeNode, monkeypatch, http: Any
) -> None:
    """Each record is written whole, or not at all: a push run again writes
    only what is still different."""
    made = FakeNode.create_container

    def server_goes_away(self, name, **kwargs):
        if name.startswith("234280"):
            raise http.ConnectError("the server went away")
        return made(self, name, **kwargs)

    monkeypatch.setattr(FakeNode, "create_container", server_goes_away)
    stopped = pushed(project)
    monkeypatch.setattr(FakeNode, "create_container", made)
    finished = pushed(project)

    assert stopped.exit_code == 1
    assert "runs/234280-steady could not be written" in stopped.output
    assert "2 record(s) were written before it" in stopped.output
    assert finished.exit_code == 0, finished.output
    assert "1 new, 0 changed, 2 the same" in finished.output
    assert "234280-steady" in ready["context/runs"].children


def test_a_push_to_an_experiment_not_on_tiled_writes_nothing(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    catalogued(project)

    shown = pushed(project)

    assert shown.exit_code == 1
    assert f"projects/isaac/IPTS-00001 is not on {URL}" in shown.output


def test_an_empty_catalog_has_nothing_to_push(project: Path, tiled: FakeTiled):
    tiled.context.kept = True

    shown = pushed(project)

    assert shown.exit_code == 0 and "nothing to push" in shown.output
    assert tiled.asked == []


def test_a_field_a_newer_nrw_wrote_is_left_for_it_to_push(project: Path) -> None:
    """Its type is not known to be JSON's, and it is that nrw's to send."""
    from nr_workbench.experiment.model import Catalog, SampleContext
    from nr_workbench.tiled.context import records_of

    catalog = Catalog(
        samples={"S1": SampleContext("S1", title="Cu", extra={"future": object()})}
    )

    (record,) = records_of(
        catalog, ipts="IPTS-00001", node="projects/isaac/IPTS-00001", reduced={}
    )

    assert "future" not in record.fields and record.fields["title"] == "Cu"


def test_a_push_links_each_run_to_its_sample_and_its_reduced_files(
    project: Path, tiled: FakeTiled
) -> None:
    """A reader without nrw follows paths: a run to its sample and to its
    files in autoreduction/, a sample to its fits, and the header to all of
    it."""
    tiled.context.kept = True
    catalogued(project)
    experiment = reduced(tiled, {SEGMENT: b"1", COMBINED: b"2", OTHER_RUN: b"3"})

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    place = "projects/isaac/IPTS-00001"
    run = experiment["context/runs/234277-steady"].metadata
    assert run["ipts"] == "IPTS-00001"
    assert "title" in run and "start_time" in run, "a project's node keeps both"
    assert "name" not in run, "nor has a place for a measurement's name"
    assert run["links"] == {
        "sample": f"{place}/context/samples/S1",
        "data": [
            f"{place}/autoreduction/{SEGMENT}",
            f"{place}/autoreduction/{COMBINED}",
        ],
    }
    assert experiment["context/runs/234280-steady"].metadata["links"]["data"] == [
        f"{place}/autoreduction/{OTHER_RUN}"
    ]
    assert experiment["context/samples/S1"].metadata["links"] == {
        "fits": f"{place}/analysis/S1"
    }
    head = experiment["context"].metadata
    assert (head["server"], head["node"]) == (server(project).url, place)
    assert "the fits that used a run" in head["guide"]["queries"]
    # Status compares what a push would write: the same links.
    status = json.loads(nrw("status", "--root", str(project), "--json").output)
    assert len(status["records"]["same"]) == 3


# --------------------------------------------------------------------------
# `nrw tiled pull --data`
# --------------------------------------------------------------------------

SEGMENT = "REFL_234277_1_234277_partial.txt"
COMBINED = "REFL_234277_combined_data_auto.txt"
OTHER_RUN = "REFL_234280_1_234280_partial.txt"


def reduced(fake: FakeTiled, files: dict[str, bytes]) -> FakeNode:
    """The experiment's autoreduction/ on Tiled, holding *files*."""
    nodes = {}
    for name, content in files.items():
        node = FakeNode(content=content)
        node.key = name
        nodes[name] = node
    experiment = on_tiled(fake)
    experiment.children["autoreduction"] = FakeNode(nodes)
    return experiment


#: The facility's node, which experiments are under as it registers them.
FACILITY_NODE = "neutrons/REF_L"

#: A file the facility's reduction writes beside the reduced files.
TEMPLATE = "REF_L_234280_auto_template.xml"

#: Two runs on the facility's node: the first reduced twice, the newest
#: reduction keeping its file in a folder; the second once, with a template.
REDUCTIONS: dict[str, dict[str, dict[str, Any]]] = {
    "234277": {
        "20261210T170000Z": {SEGMENT: b"first"},
        "20261210T180000Z": {"new_reduction": {SEGMENT: b"again"}},
    },
    "234280": {"20261210T190000Z": {OTHER_RUN: b"x", TEMPLATE: b"<x/>"}},
}


def folder_of(files: dict[str, Any]) -> FakeNode:
    """A container of *files*: bytes, each a file; a dict, a folder of them."""
    nodes = {}
    for name, held in files.items():
        node = folder_of(held) if isinstance(held, dict) else FakeNode(content=held)
        node.key = name
        nodes[name] = node
    return FakeNode(nodes)


def facility(
    fake: FakeTiled, runs: dict[str, dict[str, dict[str, Any]]] | None = None
) -> FakeNode:
    """IPTS-00001 under the facility's node, tagged as the facility tags it:
    its ``reduced/`` holding *runs*, each run's reductions by name, oldest
    first, and ``latest``, a copy of the newest naming it. No ``reduced/``
    without *runs*."""
    reduced = {}
    for run, versions in (runs or {}).items():
        children = {version: folder_of(files) for version, files in versions.items()}
        newest = list(versions)[-1]
        latest = folder_of(versions[newest])
        latest.metadata = {"version": newest}
        reduced[run] = FakeNode({**children, "latest": latest})
    experiment = FakeNode(
        {"reduced": FakeNode(reduced)} if runs is not None else {},
        tags=("neutrons",),
    )
    fake.root.children["neutrons"] = FakeNode(
        {"REF_L": FakeNode({"IPTS-00001": experiment})}
    )
    experiment.share(fake.root.log)
    return experiment


def on_the_facilitys_node(project: Path) -> None:
    """The project's experiment under the facility's node, as `nrw join`
    names it."""
    project_env(project, f"TILED_EXPERIMENT_PATH={FACILITY_NODE}\n")


def pulled(project: Path, folder: Path, *args: str):
    return nrw("pull", "--data", "--root", str(project), "--into", str(folder), *args)


@pytest.fixture
def away(project: Path, tiled: FakeTiled, tmp_path: Path) -> Path:
    """Logged in, and a data folder of the person's own, away from the mount."""
    tiled.context.kept = True
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


def test_a_pull_copies_what_the_folder_lacks_and_leaves_the_rest(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    reduced(tiled, {SEGMENT: b"q r", COMBINED: b"q r dr", OTHER_RUN: b"x"})
    (away / OTHER_RUN).write_bytes(b"x")

    shown = pulled(project, away)

    assert shown.exit_code == 0, shown.output
    assert "Copied 2 file(s)" in shown.output
    assert (away / SEGMENT).read_bytes() == b"q r"
    assert (away / COMBINED).read_bytes() == b"q r dr"
    # Nothing half-written is left for the watcher to read.
    assert [p.name for p in away.iterdir() if p.name.startswith(".")] == []


def test_a_file_the_folder_holds_already_is_left_as_it_is(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    """Neither a size nor a time tells a file reduced again from the same
    one: deleting it is how it is copied again."""
    reduced(tiled, {SEGMENT: b"reduced again, longer"})
    (away / SEGMENT).write_bytes(b"first")

    shown = pulled(project, away)

    assert shown.exit_code == 0, shown.output
    assert "0 file(s) to copy, 1 held already" in shown.output
    assert (away / SEGMENT).read_bytes() == b"first"


def test_a_file_that_appears_while_the_pull_runs_is_left_as_it_is(
    project: Path, tiled: FakeTiled, away: Path, monkeypatch
) -> None:
    """The reduction may write it meanwhile: its file stays, not Tiled's copy."""
    from nr_workbench.tiled import data as data_module

    reduced(tiled, {SEGMENT: b"from Tiled"})
    fetch = data_module.content_of

    def meanwhile(node):
        (away / SEGMENT).write_bytes(b"reduced just now")
        return fetch(node)

    monkeypatch.setattr(data_module, "content_of", meanwhile)

    shown = pulled(project, away)

    assert shown.exit_code == 0, shown.output
    assert "Copied 0 file(s)" in shown.output
    assert (away / SEGMENT).read_bytes() == b"reduced just now"
    assert [p.name for p in away.iterdir() if p.name.startswith(".")] == []


def test_a_link_planted_in_the_folder_is_not_written_through(
    project: Path, tiled: FakeTiled, away: Path, tmp_path: Path
) -> None:
    """At a file's own name, a link to nothing is not a file the folder
    holds: the copy takes its place, and what it named is not written."""
    elsewhere = tmp_path / "elsewhere.txt"
    (away / SEGMENT).symlink_to(elsewhere)
    reduced(tiled, {SEGMENT: b"q"})

    shown = pulled(project, away)

    assert shown.exit_code == 0, shown.output
    assert not elsewhere.exists()
    assert not (away / SEGMENT).is_symlink()
    assert (away / SEGMENT).read_bytes() == b"q"


def test_only_names_the_reduction_writes_are_copied(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    """Nothing a node is called can become a path here."""
    reduced(tiled, {SEGMENT: b"q", "../outside.txt": b"x", "notes.json": b"{}"})

    shown = pulled(project, away)

    assert shown.exit_code == 0, shown.output
    assert [p.name for p in away.iterdir()] == [SEGMENT]
    assert not (away.parent / "outside.txt").exists()


def test_a_pull_of_one_run_copies_its_files_alone(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    reduced(tiled, {SEGMENT: b"q", COMBINED: b"c", OTHER_RUN: b"x"})

    pulled(project, away, "--run", "234280")

    assert [p.name for p in away.iterdir()] == [OTHER_RUN]


def test_a_dry_run_says_what_would_be_copied_and_copies_nothing(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    reduced(tiled, {SEGMENT: b"q"})

    shown = pulled(project, away, "--dry-run")

    assert f"+ {SEGMENT}" in shown.output and "Nothing copied" in shown.output
    assert list(away.iterdir()) == []


def test_a_folder_nrw_cannot_write_is_refused(
    project: Path, tiled: FakeTiled, tmp_path: Path
) -> None:
    tiled.context.kept = True
    reduced(tiled, {SEGMENT: b"q"})

    shown = pulled(project, tmp_path / "not-there")

    assert shown.exit_code == 1 and "not a folder nrw can write" in shown.output
    assert "give --into another folder. Nothing was pulled." in shown.output


def test_a_configured_folder_nrw_cannot_write_says_how_to_choose_another(
    project: Path, tiled: FakeTiled, tmp_path: Path
) -> None:
    from nr_workbench.project.settings import save

    tiled.context.kept = True
    reduced(tiled, {SEGMENT: b"q"})
    save(project, {"source.location": str(tmp_path / "SNS" / "{ipts}")})

    shown = nrw("pull", "--data", "--root", str(project))

    assert shown.exit_code == 1, shown.output
    assert f"{tmp_path / 'SNS' / 'IPTS-00001'} is not a folder nrw can write" in (
        shown.output
    )
    assert "nrw experiment settings --location DIR --write" in shown.output
    assert "--into DIR" in shown.output


def test_a_download_that_fails_names_what_was_copied_before_it(
    project: Path, tiled: FakeTiled, away: Path, monkeypatch, http: Any
) -> None:
    reduced(tiled, {COMBINED: b"c", SEGMENT: b"q"})
    served = FakeHttp.get

    def goes_away(self, url, **kwargs):
        if self.node.key == COMBINED:
            raise http.ReadTimeout("no answer")
        return served(self, url, **kwargs)

    monkeypatch.setattr(FakeHttp, "get", goes_away)

    shown = pulled(project, away)

    # In name order: the segment, then the combined curve.
    assert shown.exit_code == 1
    assert f"{COMBINED} could not be downloaded" in shown.output
    assert "1 file(s) were copied before it" in shown.output
    assert [p.name for p in away.iterdir()] == [SEGMENT]


@pytest.mark.parametrize(
    "assets",
    [
        [
            SimpleNamespace(id=1, is_directory=False),
            SimpleNamespace(id=2, is_directory=False),
        ],
        [SimpleNamespace(id=1, is_directory=True)],
    ],
    ids=["two-files", "a-folder"],
)
def test_a_node_that_is_not_one_file_is_not_copied_in_part(
    project: Path, tiled: FakeTiled, away: Path, monkeypatch, assets: list[Any]
) -> None:
    experiment = reduced(tiled, {SEGMENT: b"q"})
    monkeypatch.setattr(
        FakeNode, "data_sources", lambda self: [SimpleNamespace(assets=assets)]
    )

    shown = pulled(project, away)

    assert shown.exit_code == 1
    assert f"{SEGMENT} on Tiled is not one file" in shown.output
    assert list(away.iterdir()) == []
    assert experiment[f"autoreduction/{SEGMENT}"].context.http_client.asked == []


def test_each_file_is_fetched_from_its_own_address_whole(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    """The route the client's raw_export takes, uncompressed; what backs each
    node asked for in the one listing, not file by file."""
    experiment = reduced(tiled, {SEGMENT: b"q"})

    pulled(project, away)

    http = experiment[f"autoreduction/{SEGMENT}"].context.http_client
    address = f"{URL}/api/v1/asset/bytes/{SEGMENT}"
    assert http.asked == [(address, {"id": 7}, "identity")]
    assert tiled.data_sources == [True]


def test_a_download_the_server_refuses_is_said_and_nothing_is_copied(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    """Said as the server's refusal, not as a node of no files: the client's
    own export would have logged it, and copied nothing."""
    experiment = reduced(tiled, {SEGMENT: b"q"})
    experiment[f"autoreduction/{SEGMENT}"].status = 403

    shown = pulled(project, away)

    assert shown.exit_code == 1
    assert f"{SEGMENT} could not be downloaded" in shown.output
    assert "403 Forbidden" in shown.output
    assert list(away.iterdir()) == []


def test_a_login_that_runs_out_during_a_pull_says_to_log_in_again(
    project: Path, tiled: FakeTiled, away: Path, monkeypatch
) -> None:
    reduced(tiled, {SEGMENT: b"q"})

    def run_out(self, url, **kwargs):
        raise CannotRefresh("Server rejected attempt to refresh token.")

    monkeypatch.setattr(FakeHttp, "get", run_out)

    shown = pulled(project, away)

    assert shown.exit_code == 1
    assert f"The login for {URL} has run out" in shown.output
    assert list(away.iterdir()) == []


def test_a_copy_that_cannot_be_written_leaves_nothing_half_written(
    project: Path, tiled: FakeTiled, away: Path, monkeypatch
) -> None:
    """The watcher would read a partial file as a run's."""
    import os

    reduced(tiled, {SEGMENT: b"q"})
    real = os.replace

    def disk_full(source, target, *args, **kwargs):
        if Path(target).parent == away:
            raise OSError(28, "No space left on device")
        return real(source, target, *args, **kwargs)

    monkeypatch.setattr(os, "replace", disk_full)

    shown = pulled(project, away)

    assert shown.exit_code == 1
    assert "No space left on device" in shown.output
    assert "0 file(s) were copied before it" in shown.output
    assert list(away.iterdir()) == []


def test_a_copied_file_has_the_mode_any_file_written_there_would(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    """Not the owner-only mode of a temporary file: `nrw experiment apply`
    copies a file with its mode, and a sample's data others cannot read
    is a project no one else can open."""
    import os
    import stat

    reduced(tiled, {SEGMENT: b"q"})
    before = os.umask(0o022)
    try:
        shown = pulled(project, away)
    finally:
        os.umask(before)

    assert shown.exit_code == 0, shown.output
    assert stat.S_IMODE((away / SEGMENT).stat().st_mode) == 0o644


def test_an_experiment_with_no_reduced_data_on_tiled_says_so(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    on_tiled(tiled)

    shown = pulled(project, away)

    assert shown.exit_code == 1
    assert (
        "Neither projects/isaac/IPTS-00001/reduced nor "
        "projects/isaac/IPTS-00001/autoreduction is on Tiled" in shown.output
    )


def test_a_facility_nodes_reduced_files_are_each_runs_newest_at_any_depth(
    tiled: FakeTiled,
) -> None:
    from nr_workbench.tiled.data import reduced_by_run, reduced_files

    experiment = facility(tiled, REDUCTIONS)

    found = reduced_files(experiment)

    assert found is not None and found.tree == "reduced"
    newest = "reduced/234277/20261210T180000Z/new_reduction"
    assert {name: file.path for name, file in found.files.items()} == {
        SEGMENT: f"{newest}/{SEGMENT}",
        OTHER_RUN: f"reduced/234280/20261210T190000Z/{OTHER_RUN}",
        TEMPLATE: f"reduced/234280/20261210T190000Z/{TEMPLATE}",
    }
    assert found.files[SEGMENT].node.content == b"again"
    # Of the files, the reduction's own, by run: what records link.
    assert reduced_by_run(experiment) == {
        234277: {SEGMENT: f"{newest}/{SEGMENT}"},
        234280: {OTHER_RUN: f"reduced/234280/20261210T190000Z/{OTHER_RUN}"},
    }


def test_a_latest_naming_no_reduction_of_its_run_is_linked_as_latest(
    tiled: FakeTiled,
) -> None:
    from nr_workbench.tiled.data import reduced_files

    experiment = facility(tiled, {"234280": {"20261210T190000Z": {OTHER_RUN: b"x"}}})
    experiment["reduced/234280/latest"].metadata = {"version": "elsewhere"}

    found = reduced_files(experiment)

    assert found is not None
    assert found.files[OTHER_RUN].path == f"reduced/234280/latest/{OTHER_RUN}"


def test_a_pull_from_the_facilitys_node_copies_each_runs_newest_files(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    on_the_facilitys_node(project)
    facility(tiled, REDUCTIONS)

    shown = pulled(project, away)

    assert shown.exit_code == 0, shown.output
    assert f"{FACILITY_NODE}/IPTS-00001/reduced -> {away}: 2 file(s)" in shown.output
    assert (away / SEGMENT).read_bytes() == b"again"
    assert (away / OTHER_RUN).read_bytes() == b"x"
    assert not (away / TEMPLATE).exists()


def test_a_push_to_the_facilitys_node_links_each_run_to_its_newest_files(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    catalogued(project)
    on_the_facilitys_node(project)
    experiment = facility(tiled, REDUCTIONS)

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    place = f"{FACILITY_NODE}/IPTS-00001"
    assert ("create", "context", "neutrons") in tiled.root.log
    run = "context/measurements/234277-steady"
    assert experiment[run].metadata["links"]["data"] == [
        f"{place}/reduced/234277/20261210T180000Z/new_reduction/{SEGMENT}"
    ]
    assert experiment["context/measurements/234280-steady"].metadata["links"][
        "data"
    ] == [f"{place}/reduced/234280/20261210T190000Z/{OTHER_RUN}"]
    status = json.loads(nrw("status", "--root", str(project), "--json").output)
    assert len(status["records"]["same"]) == 3
    assert status["data"]["files"] == 2


#: The facility's own record of a run, in ``context/runs/`` on its node.
FACILITYS_RUN = {"run": 234277, "title": "Cu/Ti on Si, OCV"}


def with_the_facilitys_runs(experiment: FakeNode) -> FakeNode:
    """*experiment* whose ``context/runs/`` the facility made, with one run."""
    runs = FakeNode({"234277": FakeNode(metadata=FACILITYS_RUN)}, tags=("neutrons",))
    experiment.children["context"] = FakeNode({"runs": runs}, tags=("neutrons",))
    experiment.share(experiment.log)
    return experiment


def test_on_the_facilitys_node_nrw_keeps_its_records_in_measurements_and_leaves_runs(
    project: Path, tiled: FakeTiled
) -> None:
    """``context/runs/`` there is the facility's: nrw neither writes nor reads
    it as its own."""
    tiled.context.kept = True
    catalogued(project)
    on_the_facilitys_node(project)
    experiment = with_the_facilitys_runs(facility(tiled, REDUCTIONS))

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "+ measurements/234277-steady" in shown.output
    assert sorted(experiment["context/measurements"].children) == [
        "234277-steady",
        "234280-steady",
    ]
    assert list(experiment["context/runs"].children) == ["234277"]
    assert experiment["context/runs/234277"].metadata == FACILITYS_RUN
    status = json.loads(nrw("status", "--root", str(project), "--json").output)
    assert status["records"]["same"] == [
        "measurements/234277-steady",
        "measurements/234280-steady",
        "samples/S1",
    ]
    assert status["only_on_tiled"] == []
    assert status["others"] == ["runs"]


#: The facility's record of the second run of 234277's measurement.
SECOND_RUN = {
    "run": 234278,
    "title": "Cu/Ti on Si, OCV, angle 2",
    "measurement": {"first_run": 234277, "segment": 2, "segments": 2},
}


def titled(project: Path, run: int, **fields: str | int) -> None:
    """Run *run*'s title, start time, name or segment count in the project's
    catalog."""
    from nr_workbench.experiment.model import RunChange, RunKey
    from nr_workbench.experiment.store import ParquetCatalogStore

    store = ParquetCatalogStore.for_project(project)
    rev = store.load().runs[RunKey(run)].rev
    store.update(runs=[RunChange(RunKey(run), rev, fields)], now=NOW, how="test")


def test_on_the_facilitys_node_a_measurement_links_its_runs_and_writes_no_title(
    project: Path, tiled: FakeTiled
) -> None:
    """The facility writes the title and start time, in its record of each
    run: the measurement's record links those of its runs instead."""
    tiled.context.kept = True
    catalogued(project)
    titled(project, 234277, title="Mine", start_time="2026-12-10")
    on_the_facilitys_node(project)
    experiment = with_the_facilitys_runs(facility(tiled, REDUCTIONS))
    experiment["context/runs"].children["234278"] = FakeNode(metadata=SECOND_RUN)

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    place = f"{FACILITY_NODE}/IPTS-00001/context/runs"
    first = experiment["context/measurements/234277-steady"].metadata
    assert "title" not in first and "start_time" not in first
    assert first["links"]["runs"] == [f"{place}/234277", f"{place}/234278"]
    other = experiment["context/measurements/234280-steady"].metadata
    assert other["links"]["runs"] == []
    assert experiment["context/runs/234277"].metadata == FACILITYS_RUN


def test_a_pull_on_the_facilitys_node_takes_each_runs_title_from_the_facility(
    project: Path, tiled: FakeTiled
) -> None:
    """For a run Tiled holds no measurement of yet, too."""
    from nr_workbench.experiment.model import RunKey
    from nr_workbench.experiment.store import ParquetCatalogStore

    tiled.context.kept = True
    catalogued(project)
    on_the_facilitys_node(project)
    experiment = with_the_facilitys_runs(facility(tiled, REDUCTIONS))
    assert pushed(project).exit_code == 0
    titled(project, 234277, title="Mine")
    experiment["context/runs"].children["234280"] = FakeNode(
        metadata={"run": 234280, "title": "Cu/Ti on Si, CA", "start_time": "t2"}
    )
    del experiment["context/measurements"].children["234280-steady"]

    shown = nrw("pull", "--context", "--root", str(project), "--yes")

    assert shown.exit_code == 0, shown.output
    assert "~ measurements/234277-steady  (title)" in shown.output
    assert "~ measurements/234280-steady  (title, start_time)" in shown.output
    runs = ParquetCatalogStore.for_project(project).load().runs
    assert runs[RunKey(234277)].title == FACILITYS_RUN["title"]
    assert (runs[RunKey(234280)].title, runs[RunKey(234280)].start_time) == (
        "Cu/Ti on Si, CA",
        "t2",
    )


def test_on_the_facilitys_node_a_measurements_name_is_written_and_read_back(
    project: Path, tiled: FakeTiled
) -> None:
    from nr_workbench.experiment.model import RunKey
    from nr_workbench.experiment.store import ParquetCatalogStore

    tiled.context.kept = True
    catalogued(project)
    titled(project, 234277, name="Cu/Ti at OCV")
    on_the_facilitys_node(project)
    experiment = facility(tiled, REDUCTIONS)

    assert pushed(project).exit_code == 0
    measurement = experiment["context/measurements/234277-steady"]
    other = experiment["context/measurements/234280-steady"].metadata
    measurement.metadata["name"] = "Cu/Ti | first OCV"

    shown = nrw("pull", "--context", "--root", str(project), "--yes")

    assert shown.exit_code == 0, shown.output
    assert other["name"] == "", "empty: it reads as its first run's title"
    runs = ParquetCatalogStore.for_project(project).load().runs
    assert runs[RunKey(234277)].name == "Cu/Ti | first OCV", "a name is in no table"


@pytest.mark.parametrize("node", ["isaac", "facility"])
def test_a_measurements_own_record_carries_no_segment_count(
    project: Path, tiled: FakeTiled, node: str
) -> None:
    """Neither set has a place for it there: the facility's record of each
    run says its place in its measurement, for any program to read."""
    from nr_workbench.experiment.model import RunKey
    from nr_workbench.experiment.store import ParquetCatalogStore

    tiled.context.kept = True
    catalogued(project)
    titled(project, 234277, segments=3)
    if node == "facility":
        on_the_facilitys_node(project)
        experiment = facility(tiled, REDUCTIONS)
        record = "context/measurements/234277-steady"
    else:
        experiment = reduced(tiled, {SEGMENT: b"1", COMBINED: b"2"})
        record = "context/runs/234277-steady"

    assert pushed(project).exit_code == 0
    written = experiment[record].metadata
    assert "segments" not in written
    written["segments"] = 7

    shown = nrw("pull", "--context", "--root", str(project), "--yes")

    assert shown.exit_code == 0, shown.output
    runs = ParquetCatalogStore.for_project(project).load().runs
    assert runs[RunKey(234277)].segments == 3


FIRST_SEGMENT = {"first_run": 234277, "segment": 1, "segments": 3}


def with_both_runs(tiled: FakeTiled) -> FakeNode:
    """The facility's node with its records of 234277's first two runs, and
    of 234280, which says no measurement."""
    experiment = with_the_facilitys_runs(facility(tiled, REDUCTIONS))
    runs = experiment["context/runs"]
    for key, record in {
        "234277": {**FACILITYS_RUN, "measurement": FIRST_SEGMENT},
        "234278": SECOND_RUN,
        "234280": {"run": 234280, "title": "alone"},
    }.items():
        runs.children[key] = FakeNode(metadata=copy.deepcopy(record))
    experiment.share(experiment.log)
    return experiment


def test_a_push_writes_the_segment_count_into_the_facilitys_records_of_the_runs(
    project: Path, tiled: FakeTiled
) -> None:
    """Analysis needs it right, and any program may write it there: each of
    the measurement's runs says it, and nothing else of the record changes."""
    tiled.context.kept = True
    catalogued(project)
    titled(project, 234277, segments=4)
    titled(project, 234280, segments=1)
    on_the_facilitys_node(project)
    experiment = with_both_runs(tiled)

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    runs = experiment["context/runs"]
    first, second = runs["234277"].metadata, runs["234278"].metadata
    assert first["measurement"] == {"first_run": 234277, "segment": 1, "segments": 4}
    assert second["measurement"] == {"first_run": 234277, "segment": 2, "segments": 4}
    assert first["written_by"] == "nr-workbench"
    assert first["title"] == "Cu/Ti on Si, OCV"
    assert runs["234280"].metadata == {"run": 234280, "title": "alone"}, (
        "a record that says no measurement is the facility's to make"
    )
    assert "measurement.segments 3 -> 4" in shown.output
    assert "facility's record of run(s) 234277, 234278" in shown.output


def test_a_push_of_the_segment_count_alone_is_a_push(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    catalogued(project)
    on_the_facilitys_node(project)
    experiment = with_both_runs(tiled)
    assert pushed(project).exit_code == 0
    titled(project, 234277, segments=2)

    dry = pushed(project, "--dry-run")
    held = copy.deepcopy(experiment["context/runs/234277"].metadata)
    shown = pushed(project)

    assert "Nothing written (--dry-run)." in dry.output
    assert held["measurement"]["segments"] == 3
    assert shown.exit_code == 0, shown.output
    assert "already holds" not in shown.output
    assert experiment["context/runs/234277"].metadata["measurement"]["segments"] == 2


def test_a_colleague_on_the_facilitys_node_pulls_no_run_from_the_facilitys_records(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    on_the_facilitys_node(project)
    with_the_facilitys_runs(facility(tiled, REDUCTIONS))

    shown = nrw("pull", "--context", "--root", str(project), "--yes")

    from nr_workbench.experiment.store import ParquetCatalogStore

    assert shown.exit_code == 0, shown.output
    assert "0 new" in shown.output
    assert ParquetCatalogStore.for_project(project).load().runs == {}


def test_status_says_which_reduced_files_on_tiled_the_data_folder_lacks(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    """What a pull would copy, before it is run."""
    from nr_workbench.project.settings import save

    save(project, {"source.location": str(away)})
    reduced(tiled, {SEGMENT: b"q", COMBINED: b"c", OTHER_RUN: b"x"})
    (away / OTHER_RUN).write_bytes(b"x")

    shown = nrw("status", "--root", str(project))
    data = json.loads(nrw("status", "--root", str(project), "--json").output)["data"]

    assert shown.exit_code == 0, shown.output
    assert f"2 of the 3 reduced file(s) on Tiled are not in {away}" in shown.output
    assert "`nrw tiled pull --data` copies them" in shown.output
    assert "from run 234277" in shown.output
    assert (data["files"], data["held"]) == (3, 1)
    assert data["missing"] == [SEGMENT, COMBINED]
    assert data["missing_runs"] == [234277]


def test_status_with_every_reduced_file_here_says_so(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    from nr_workbench.project.settings import save

    save(project, {"source.location": str(away)})
    reduced(tiled, {SEGMENT: b"q"})
    (away / SEGMENT).write_bytes(b"q")

    shown = nrw("status", "--root", str(project))

    assert f"all 1 reduced file(s) on Tiled are in {away}" in shown.output
    assert "nrw tiled pull" not in shown.output


def test_status_where_the_data_folder_cannot_be_worked_out_says_so(
    project: Path, tiled: FakeTiled, monkeypatch
) -> None:
    from nr_workbench.commands import tiled_cmd

    tiled.context.kept = True
    reduced(tiled, {SEGMENT: b"q"})
    monkeypatch.setattr(tiled_cmd, "_folder_of", lambda project: None)

    shown = nrw("status", "--root", str(project))

    assert "the data folder cannot be worked out from nrw.toml" in shown.output
    assert "`nrw tiled pull --data --into DIR`" in shown.output


def test_status_of_an_experiment_with_no_reduced_files_on_tiled_says_so(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    on_tiled(tiled)

    shown = nrw("status", "--root", str(project))
    data = json.loads(nrw("status", "--root", str(project), "--json").output)["data"]

    assert "no reduced files on Tiled for this experiment yet" in shown.output
    assert (data["on_tiled"], data["files"], data["missing"]) == (False, 0, [])


@pytest.mark.parametrize(
    ("runs", "said"),
    [
        ([1, 2, 3], "runs 1, 2, 3"),
        (list(range(1, 8)), "7 runs, 1 to 7 (`--json` lists each file)"),
    ],
)
def test_many_runs_are_said_by_their_first_and_last(runs: list[int], said: str) -> None:
    from nr_workbench.commands.tiled_cmd import _runs

    assert _runs(runs) == said


def test_a_pull_copies_into_the_configured_data_folder(
    project: Path, tiled: FakeTiled, away: Path
) -> None:
    from nr_workbench.project.settings import save

    save(project, {"source.location": str(away)})
    reduced(tiled, {SEGMENT: b"q"})

    shown = nrw("pull", "--data", "--root", str(project))

    assert shown.exit_code == 0, shown.output
    assert (away / SEGMENT).read_bytes() == b"q"
