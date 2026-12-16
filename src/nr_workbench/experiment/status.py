"""When is a run's data ready to use?

A run is reduced one angle segment at a time, as each angle finishes being
measured: in the reference corpus, 218386's three segments landed 15 and then
52 minutes apart. A run with reduced files and nothing wrong with them is
*complete*, and what is there is used.

A segment that lands later is more data for the same run, and the new file is
copied beside the others (see :mod:`~nr_workbench.experiment.apply`). A fit
made before it landed is flagged by ``nrw check`` (``run-gained-data``).

How many segments the measurement has -- the catalog's count when a person
or a program has given one, otherwise the header's plan
(:attr:`~nr_workbench.instrument.header.ReducedHeader.n_segments`) -- only
shapes the reason: "2 of 3 planned segments so far".

A run whose files do not look like one measurement -- a segment missing or
there twice, a subrun that does not follow, headers that disagree or name
another experiment -- *needs a look*. Its files are copied all the same, and
the reason says what is wrong: whether they are one measurement is a person's
call, and a run held back is only hidden from them.
"""

from __future__ import annotations

from dataclasses import dataclass

from nr_workbench.experiment.inventory import SourceRun

#: The state of a run whose files do not look like one measurement.
NEEDS_LOOK = "needs a look"

#: Every state a run can be in, in the order the page lists them.
STATES = (
    "awaiting",
    "complete",
    NEEDS_LOOK,
)


@dataclass(frozen=True)
class RunStatus:
    """What can be said about a run right now.

    Attributes:
        state: One of :data:`STATES`.
        reason: Why, in a sentence for the page.
        complete: Whether its files may be copied.
    """

    state: str
    reason: str
    complete: bool = False

    def as_dict(self) -> dict[str, object]:
        """Return the JSON form."""
        return {
            "state": self.state,
            "reason": self.reason,
            "complete": self.complete,
        }


def judge(run: SourceRun | None, *, planned: int | None = None) -> RunStatus:
    """Judge one run.

    Args:
        run: What the source lists for it, or ``None`` if only a feed has
            announced it.
        planned: How many segments the catalog says it has; the header's plan
            when ``None``.

    Returns:
        The status.
    """
    if run is None:
        return RunStatus(
            "awaiting",
            "announced, but no reduced files have appeared yet",
        )
    if run.problems:
        return RunStatus(NEEDS_LOOK, run.problems[0], complete=True)

    if planned is None:
        planned = run.n_segments
    if planned is not None and run.segments != tuple(range(1, planned + 1)):
        reason = (
            f"{len(run.segments)} of {planned} planned segments so far; the rest "
            "are added when they arrive"
        )
    elif planned is not None:
        reason = f"all {planned} planned segment(s)"
    else:
        reason = "reduced"
    return RunStatus("complete", reason, complete=True)
