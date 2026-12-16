"""`nrw agent limits`: an unattended session's DREAM limits, shown and set."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
from click.testing import CliRunner

from nr_workbench.cli import main
from nr_workbench.fitting.settings import read_agent_limits


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A project rendered by `nrw init`, so nrw.toml is nrw's own."""
    result = CliRunner().invoke(main, ["init", str(tmp_path / "p"), "--name", "p"])
    assert result.exit_code == 0, result.output
    return tmp_path / "p"


def limits(root: Path) -> dict[str, int]:
    document = tomllib.loads((root / "nrw.toml").read_text(encoding="utf-8"))
    return read_agent_limits(document).per_method.get("dream", {})


def run(root: Path, *args: str):
    return CliRunner().invoke(main, ["agent", "limits", "--root", str(root), *args])


def test_agent_limits_none_set_says_so(root: Path) -> None:
    result = run(root)
    assert result.exit_code == 0, result.output
    assert "no limits" in result.output


def test_agent_limits_without_write_changes_nothing(root: Path) -> None:
    before = (root / "nrw.toml").read_text()
    result = run(root, "--samples", "100000")
    assert result.exit_code == 0, result.output
    assert "+samples = 100000" in result.output
    assert "Nothing was written" in result.output
    assert (root / "nrw.toml").read_text() == before


def test_agent_limits_write_sets_what_the_reader_enforces(root: Path) -> None:
    result = run(
        root,
        "--samples",
        "100000",
        "--burn",
        "1000",
        "--steps",
        "300",
        "--pop",
        "10",
        "--write",
    )
    assert result.exit_code == 0, result.output
    assert limits(root) == {"samples": 100000, "burn": 1000, "steps": 300, "pop": 10}
    text = (root / "nrw.toml").read_text()
    assert text.count("samples = 100000") == 1, (
        "the commented example is replaced, not repeated"
    )

    again = run(root, "--samples", "100000", "--write")
    assert "already says that" in again.output

    shown = json.loads(run(root, "--json").output)
    assert shown == {"limits": limits(root), "change": None}


def test_agent_limits_clear_takes_them_out(root: Path) -> None:
    run(root, "--samples", "50000", "--pop", "8", "--write")
    result = run(root, "--clear", "--write")
    assert result.exit_code == 0, result.output
    assert limits(root) == {}
    assert "# samples = 50000" in (root / "nrw.toml").read_text()


def test_agent_limits_refuse_what_nrw_would_refuse(root: Path) -> None:
    before = (root / "nrw.toml").read_text()
    for args in (
        ["--samples", "0", "--write"],
        ["--clear", "--samples", "5"],
        ["--write"],
    ):
        result = run(root, *args)
        assert result.exit_code != 0, args
    assert (root / "nrw.toml").read_text() == before
