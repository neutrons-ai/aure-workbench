"""The worker processes that evaluate a fit's points, reached over pipes alone.

bumps' parallel mapper, ``bumps.mapper.MPMapper``, gives its workers the
problem through a ``multiprocessing.Manager``, which is a server on a Unix
socket. The sandbox an unattended Claude Code session runs its commands in
refuses to create one (``socket(AF_UNIX)`` is ``PermissionError``), and bumps'
only other mapper for one machine's processes is the serial one.

The pool itself needs no socket: its queues are pipes and its locks are
semaphores, which the sandbox allows. So the pool is started here, and each
worker is given the problem as it starts.

bumps is imported inside the functions that use it, as in
:mod:`nr_workbench.fitting.runner`.
"""

from __future__ import annotations

import multiprocessing
import signal
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from typing import Any

#: In a worker: the problem as it was sent, and what it unpickled to.
_sent = b""
_problem: Any = None


class FitInterrupted(Exception):
    """Ctrl-C reached a fit while its workers were evaluating points."""


@contextmanager
def workers_over_pipes() -> Iterator[None]:
    """Have bumps run the parallel fits started inside on a pool of pipes.

    Replaces ``MPMapper.start_mapper``, which ``bumps.fitters.fit`` calls for
    any fit on more than one CPU and takes no argument to choose. It is put
    back on the way out, and the workers are stopped, including on failure.
    """
    from bumps.mapper import MPMapper

    pools: list[Any] = []

    def start_mapper(
        problem: Any, _modelargs: Any = None, cpus: int = 0
    ) -> Callable[[Sequence[Any]], list[float]]:
        """``MPMapper.start_mapper``'s interface; *cpus* 0 means all of them."""
        from bumps.mapper import dumps, pool_size

        pool = _context().Pool(pool_size(cpus), _start_worker, (dumps(problem),))
        pools.append(pool)

        def mapper(points: Sequence[Any]) -> list[float]:
            try:
                return pool.map(_nllf, points)
            except KeyboardInterrupt:
                # Not let through: DREAM takes a keyboard interrupt as "stop
                # sampling" and returns the chain so far, which would be
                # recorded as a finished fit. `from None`, so that the pool's
                # own frames do not make it look like a pool that failed.
                raise FitInterrupted("stopped by Ctrl-C") from None

        return mapper

    original = MPMapper.start_mapper
    MPMapper.start_mapper = staticmethod(start_mapper)
    try:
        yield
    finally:
        MPMapper.start_mapper = staticmethod(original)
        for pool in pools:
            pool.terminate()
            pool.join()


def _context() -> Any:
    """How workers are started: Python's default, unless that needs a socket.

    ``forkserver``, the default on Linux from Python 3.14, reaches its server
    over a Unix socket.
    """
    method = multiprocessing.get_start_method()
    return multiprocessing.get_context("fork" if method == "forkserver" else method)


def _start_worker(sent: bytes) -> None:
    """Set a worker up, as bumps does its own: deaf to Ctrl-C, and at low priority.

    Nothing here may raise. A pool replaces a worker that fails to start, so
    one that always fails is replaced forever and the fit hangs; hence also
    :func:`_nllf` unpickling the problem, where a failure reaches the fit.
    """
    global _sent
    from bumps.mapper import nice

    signal.signal(signal.SIGINT, signal.SIG_IGN)
    with suppress(OSError):
        nice()
    _sent = sent


def _nllf(point: Any) -> float:
    """The problem's negative log-likelihood at *point*, in a worker."""
    global _problem
    if _problem is None:
        from bumps.mapper import loads

        _problem = loads(_sent)
    return _problem.nllf(point)
