"""Tests for `nrw check-llm`.

Nothing here makes a real API call. The parts worth testing are the ones that
decide *what a result means* -- a call that failed, a gateway that replied with
something else, an endpoint that is simply not configured -- and each of those
is reachable by standing in for AuRE's client.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap

import pytest
from click.testing import CliRunner

from nr_workbench.cli import main
from nr_workbench.commands import check_llm


@pytest.fixture
def endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    """An installed AuRE with a configured endpoint, and no call made."""
    monkeypatch.setattr("nr_workbench.aure_adapter.is_available", lambda: True)
    monkeypatch.setattr("nr_workbench.aure_adapter.llm_available", lambda: True)
    monkeypatch.setattr(
        "nr_workbench.aure_adapter.llm_info",
        lambda: {
            "provider": "openai",
            "model": "gpt-4o",
            "base_url": "https://llm.example",
        },
    )


def _answers(monkeypatch: pytest.MonkeyPatch, reply: str) -> None:
    monkeypatch.setattr(
        "nr_workbench.aure_adapter.complete", lambda *args, **kwargs: reply
    )


def test_an_absent_endpoint_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Testing something that is not set up is a question, and the answer is no."""
    monkeypatch.setattr("nr_workbench.aure_adapter.llm_available", lambda: False)
    monkeypatch.setattr("nr_workbench.aure_adapter.is_available", lambda: True)

    assert check_llm.probe_endpoint().status == "error"


def test_the_endpoint_probe_reports_a_failed_call_without_raising(
    monkeypatch: pytest.MonkeyPatch, endpoint: None
) -> None:
    from nr_workbench import aure_adapter

    def explode(*args: object, **kwargs: object) -> str:
        raise aure_adapter.AureUnavailableError("401 Unauthorized")

    monkeypatch.setattr("nr_workbench.aure_adapter.complete", explode)

    probe = check_llm.probe_endpoint()

    assert probe.status == "error"
    assert "401" in probe.detail


def test_a_reply_without_the_token_warns_rather_than_passing(
    monkeypatch: pytest.MonkeyPatch, endpoint: None
) -> None:
    """A round-trip happened, so the transport works; the reply did not."""
    _answers(monkeypatch, "Sure! Here is the token you asked for.")

    probe = check_llm.probe_endpoint()

    assert probe.status == "warn"
    assert check_llm.PROBE_TOKEN in probe.detail


def test_check_llm_reports_what_answered(
    monkeypatch: pytest.MonkeyPatch, endpoint: None
) -> None:
    _answers(monkeypatch, check_llm.PROBE_TOKEN)

    result = CliRunner().invoke(main, ["check-llm", "--json"])

    assert result.exit_code == 0, result.output
    (probe,) = json.loads(result.output)["probes"]
    assert probe["status"] == "ok"
    assert probe["model"] == "openai/gpt-4o @ https://llm.example"


def test_check_llm_exits_non_zero_when_the_endpoint_fails(
    monkeypatch: pytest.MonkeyPatch, endpoint: None
) -> None:
    """The whole point of the exit status: this belongs in a pre-beamtime script."""
    from nr_workbench import aure_adapter

    def explode(*args: object, **kwargs: object) -> str:
        raise aure_adapter.AureUnavailableError("deployment 'gpt-4o' not found")

    monkeypatch.setattr("nr_workbench.aure_adapter.complete", explode)

    result = CliRunner().invoke(main, ["check-llm"])

    assert result.exit_code == 1
    assert "not found" in result.output


def test_check_llm_help_does_not_import_heavy_modules() -> None:
    """`nrw check-llm --help` must not pay for the LLM stack either.

    The command's whole subject is language models, which makes it the most
    likely place for a module-scope `import aure` to be added without thinking.
    """
    script = textwrap.dedent(
        """
        import sys
        from click.testing import CliRunner
        from nr_workbench.cli import main

        result = CliRunner().invoke(main, ["check-llm", "--help"])
        assert result.exit_code == 0, result.output

        leaked = [m for m in ("aure", "langchain_core") if m in sys.modules]
        if leaked:
            print("LEAKED:" + ",".join(leaked))
            sys.exit(1)
        """
    )

    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=120
    )

    assert result.returncode == 0, result.stdout
