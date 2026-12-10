"""When is a run's data ready to use?

A run is reduced one angle segment at a time, as each angle finishes being
measured: in the reference corpus, 218386's three segments landed 15 and then
52 minutes apart. A run with reduced files and nothing wrong with them is
*complete*, and what is there is used.

A segment that lands later is more data for the same run, and the new file is
copied beside the others (see :mod:`~nr_workbench.experiment.apply`). A fit
made before it landed is not flagged, so it is fitted again once the new data
is there.

The header's plan (:attr:`~nr_workbench.instrument.header.ReducedHeader.
n_segments`), when it has one, only shapes the reason: "2 of 3 planned
segments so far".
"""

from __future__ import annotations

from dataclasses import dataclass

from nr_workbench.experiment.inventory import SourceRun

#: Every state a run can be in, in the order the page lists them.
STATES = (
    "awaiting",
    "complete",
    "quarantined",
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


def judge(run: SourceRun | None) -> RunStatus:
    """Judge one run.

    Args:
        run: What the source lists for it, or ``None`` if only a feed has
            announced it.

    Returns:
        The status.
    """
    if run is None:
        return RunStatus(
            "awaiting",
            "announced, but no reduced files have appeared yet",
        )
    if run.problems:
        return RunStatus("quarantined", run.problems[0])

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
