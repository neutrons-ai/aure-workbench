"""``nrw check-llm`` -- make a real call to the endpoint, and say what answered.

`nrw doctor` reports what is *configured*: the endpoint variables that are set.
That is not a connection. A deployment name that was never created, an expired
key, a gateway that resolves but refuses -- all three look exactly like a
working setup right up to the first request.

This makes the request, to the ``LLM_BASE_URL``/``LLM_API_KEY`` completions
API AuRE uses for ``nrw assess``, ``nrw model new --from-notes`` and ``nrw
isaac export`` when a person is driving. An unattended session does not use
it; ``agent-launcher check`` makes the same kind of call to a session's
harness.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import click

from nr_workbench.commands.doctor import STATUS_MARKERS

#: What a working round-trip returns. Short, so a model cannot get it subtly
#: right, and distinctive enough that it will not appear in a refusal or an
#: error page a misconfigured gateway hands back with a 200.
PROBE_TOKEN = "NRW-OK"


@dataclass
class Probe:
    """One live call, and what came back.

    Attributes:
        name: ``endpoint``.
        status: ``ok``, ``warn`` or ``error``.
        detail: One human-readable line.
        model: The provider, model and address that were called.
        seconds: Wall-clock time for the round-trip.
        reply: The text that came back, trimmed.
    """

    name: str
    status: str
    detail: str
    model: str = ""
    seconds: float | None = None
    reply: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return the JSON form."""
        return {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "model": self.model or None,
            "seconds": round(self.seconds, 2) if self.seconds is not None else None,
            "reply": self.reply or None,
        }


#: How much of a failure message to quote. Enough for a stack trace's last
#: useful line; not enough to turn a diagnostic into a transcript.
TAIL_CHARS = 400


def _tail(text: str) -> str:
    """The informative end of an error message, flattened to one line."""
    flat = " ".join((text or "").split())
    if len(flat) <= TAIL_CHARS:
        return flat
    return "…" + flat[-TAIL_CHARS:]


# --------------------------------------------------------------------------
# The endpoint
# --------------------------------------------------------------------------


def probe_endpoint() -> Probe:
    """Send one completion to the AuRE endpoint and report what answered.

    Returns:
        The probe result. An endpoint that is not configured is an error:
        testing something that is not set up is a question with an answer, and
        the answer is no.
    """
    import time

    from nr_workbench import aure_adapter
    from nr_workbench.env import load_env

    load_env()

    if not aure_adapter.is_available():
        return Probe(
            "endpoint",
            "error",
            "AuRE is not installed, so there is no endpoint client. "
            "`pip install -e .` pulls it from git.",
        )

    if not aure_adapter.llm_available():
        return Probe(
            "endpoint",
            "error",
            "no endpoint configured. "
            f"{aure_adapter.endpoint_hint()} "
            "Nothing an unattended session does needs this.",
        )

    info = aure_adapter.llm_info()
    # claude_code reports no model when the CLI resolves its own, and no base
    # URL ever -- what identifies that endpoint is which binary answered.
    model = info.get("model") or "(the CLI's default)"
    where = f"{info.get('provider')}/{model}"
    if info.get("base_url"):
        where += f" @ {info['base_url']}"
    elif info.get("binary"):
        where += f" @ {info['binary']}"

    started = time.monotonic()
    try:
        reply = aure_adapter.complete(
            "You are a connectivity check. Reply with exactly what is asked "
            "for and nothing else.",
            f"Reply with exactly {PROBE_TOKEN} and nothing else.",
        )
    except aure_adapter.AureUnavailableError as exc:
        return Probe(
            "endpoint",
            "error",
            _tail(str(exc)),
            model=where,
            seconds=time.monotonic() - started,
        )

    seconds = time.monotonic() - started
    trimmed = reply.strip()
    if PROBE_TOKEN not in trimmed:
        return Probe(
            "endpoint",
            "warn",
            f"answered, but not with {PROBE_TOKEN}",
            model=where,
            seconds=seconds,
            reply=_tail(trimmed),
        )
    return Probe(
        "endpoint", "ok", "answered", model=where, seconds=seconds, reply=trimmed
    )


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------


def run_check_llm(*, as_json: bool = False) -> None:
    """Probe the endpoint and print what answered.

    Args:
        as_json: Emit machine-readable JSON instead of a line per field.

    Raises:
        SystemExit: With code 1 if the endpoint did not answer, including when
            none is configured.
    """
    probe = probe_endpoint()

    if as_json:
        click.echo(json.dumps({"probes": [probe.as_dict()]}, indent=2))
    else:
        _print(probe)

    if probe.status == "error":
        raise SystemExit(1)


def _print(probe: Probe) -> None:
    """Render the probe for a terminal."""
    marker = STATUS_MARKERS.get(probe.status, "?")
    click.echo(f"  {marker} {probe.name:<9} {probe.detail}")
    if probe.model:
        click.echo(f"    {'':<9} model    {probe.model}")
    if probe.seconds is not None:
        click.echo(f"    {'':<9} took     {probe.seconds:.1f}s")
    if probe.reply and probe.status != "ok":
        click.echo(f"    {'':<9} said     {probe.reply}")
