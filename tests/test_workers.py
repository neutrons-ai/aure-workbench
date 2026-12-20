"""Tests for the pool a parallel fit's points are evaluated in."""

from __future__ import annotations

import multiprocessing
import multiprocessing.pool
import os
import socket
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("bumps", reason="bumps is required for the worker pool")

from bumps.mapper import MPMapper

from nr_workbench.fitting import runner
from nr_workbench.fitting.workers import workers_over_pipes

pytestmark = pytest.mark.integration


class Problem:
    """As much of a FitProblem as a mapper and ``run_fit`` use."""

    name = "p"
    models: tuple[Any, ...] = ()

    def getp(self) -> list[float]:
        return []

    def chisq(self) -> float:
        return 1.0

    def nllf(self, point: Any) -> float:
        return float(np.sum(point))


class SaysItsProcess(Problem):
    """Answers with the process that evaluated the point."""

    def nllf(self, point: Any) -> float:
        time.sleep(0.05)  # Long enough for every worker to get some.
        return os.getpid()


def _broken() -> None:
    raise RuntimeError("cannot be read back")


class CannotBeUnpickled(Problem):
    """Pickles, and fails when a worker unpickles it."""

    def __reduce__(self) -> tuple[Any, ...]:
        return _broken, ()


@pytest.fixture
def no_unix_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse to create a Unix socket, as Claude Code's sandbox does.

    In this process and in those it forks. A socket pair is let through, as it
    is there.
    """
    real = socket.socket

    class Refusing(real):  # type: ignore[misc, valid-type]
        def __init__(
            self, family: int = -1, type: int = -1, proto: int = -1, fileno: Any = None
        ) -> None:
            if family == socket.AF_UNIX and fileno is None:
                raise PermissionError(1, "Operation not permitted")
            super().__init__(family, type, proto, fileno)

    monkeypatch.setattr(socket, "socket", Refusing)


def test_the_fixture_refuses_what_bumps_own_mapper_needs(no_unix_sockets) -> None:
    """Without this, the tests below would pass on any mapper."""
    with pytest.raises(PermissionError):
        socket.socket(socket.AF_UNIX)
    with pytest.raises(EOFError):
        multiprocessing.Manager()


def test_points_are_evaluated_on_several_processes(no_unix_sockets) -> None:
    with workers_over_pipes():
        mapper = MPMapper.start_mapper(SaysItsProcess(), [], cpus=3)
        pids = mapper(np.zeros((24, 2)))

    assert len(set(pids)) == 3
    assert os.getpid() not in pids


def test_results_come_back_in_the_order_of_the_points() -> None:
    points = np.arange(40.0).reshape(20, 2)

    with workers_over_pipes():
        answers = MPMapper.start_mapper(Problem(), [], cpus=3)(points)

    assert answers == [float(np.sum(p)) for p in points]


@pytest.mark.skipif(
    "forkserver" not in multiprocessing.get_all_start_methods(),
    reason="no forkserver on this platform",
)
def test_a_forkserver_default_does_not_bring_the_socket_back(
    no_unix_sockets, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is the default on Linux from Python 3.14, and it needs one."""
    monkeypatch.setattr(multiprocessing, "get_start_method", lambda: "forkserver")

    with workers_over_pipes():
        assert MPMapper.start_mapper(Problem(), [], cpus=2)([np.ones(3)]) == [3.0]


def test_bumps_mapper_is_put_back_and_the_workers_stopped() -> None:
    original = MPMapper.start_mapper

    with pytest.raises(ValueError, match="from the fit"), workers_over_pipes():
        pids = set(MPMapper.start_mapper(SaysItsProcess(), [], cpus=2)([0, 1, 2, 3]))
        raise ValueError("from the fit")

    assert MPMapper.start_mapper is original
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid), 0)


def test_a_problem_a_worker_cannot_read_is_an_error_not_a_hang() -> None:
    """A pool replaces a worker that dies as it starts, for as long as it takes."""
    with workers_over_pipes():
        mapper = MPMapper.start_mapper(CannotBeUnpickled(), [], cpus=2)
        with pytest.raises(RuntimeError, match="cannot be read back"):
            mapper([0, 1])


def test_ctrl_c_fails_the_fit_and_does_not_run_it_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Not "ok" with the chain so far, and not a pool failure to retry serially."""
    calls: list[int] = []

    def fit(problem: Any, **kwargs: Any) -> None:
        calls.append(kwargs["parallel"])
        MPMapper.start_mapper(problem, [], cpus=2)([0, 1])

    def interrupted(self: Any, timeout: float | None = None) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("bumps.fitters.fit", fit)
    # Raised where Ctrl-C lands: inside the pool, waiting for its workers.
    monkeypatch.setattr(multiprocessing.pool.MapResult, "wait", interrupted)

    with pytest.raises(runner.FitError, match="Ctrl-C"):
        runner.run_fit(Problem(), tmp_path, method="dream", parallel=0)

    assert calls == [0]


@pytest.mark.fit
def test_a_parallel_dream_runs_where_no_unix_socket_can_be_made(
    no_unix_sockets, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bumps.names import Curve, FitProblem

    said: list[str] = []
    monkeypatch.setattr(runner, "notify", said.append)
    x = np.linspace(0, 1, 20)

    def line(x: Any, m: float, b: float) -> Any:
        return m * x + b

    curve = Curve(line, x, line(x, 2.0, 1.0), 0.1 * np.ones_like(x), m=1.0, b=0.0)
    curve.m.range(0, 4)
    curve.b.range(-2, 2)
    problem = FitProblem(curve)

    runner.run_fit(
        problem,
        tmp_path,
        method="dream",
        samples=2000,
        burn=50,
        parallel=2,
        quiet=True,
    )

    assert said == [], "it fell back to a single CPU"
    found = dict(zip(problem.labels(), problem.getp(), strict=True))
    assert found == pytest.approx({"m": 2.0, "b": 1.0}, abs=0.4)
