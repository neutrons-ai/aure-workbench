"""Whether a run's reduced files belong together, and a digest of their listing.

The Experiment page asks before it copies a run out of the facility's folder,
and resolving a model spec asks of the files in a sample. Both answer by the
same rule and in the same words.

Only the files' names, sizes and times are read here.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any


def segment_problems(measurement: Any) -> str:
    """Why a measurement's segments do not look like one run, or ``""``.

    Needs nothing but the files' names, so a check made against a facility
    folder -- before any file has been copied into a sample -- uses the same
    rule and the same words as one made in the sample afterwards.

    Args:
        measurement: A :class:`nr_workbench.project.scan.SteadyMeasurement`.
            Its paths may be absolute; only the names are read.

    Returns:
        The reason, or an empty string when the segments look like one run.
    """
    run = measurement.run
    gap = segment_gap(run, measurement.partials)
    if gap:
        return gap

    mismatched = _subrun_mismatches(measurement)
    if mismatched:
        return (
            f"run {run}: segment {mismatched[0][0]} names subrun "
            f"{mismatched[0][1]}, but consecutive segments of run {run} should "
            f"be subrun {mismatched[0][2]}. These files are probably not all "
            "the same measurement."
        )

    return ""


def segment_gap(run: int, segments: Iterable[int]) -> str:
    """Why a run's segment numbers are not one whole measurement, or ``""``.

    Only the numbering: 1, 2, 3 with none missing. Split out because resolving
    a model spec needs this and not the subrun check beside it -- the subrun
    usually, but not always, follows from the run number.

    Args:
        run: The run number, for the message.
        segments: The segment numbers present.
    """
    numbers = sorted(segments)
    if numbers and numbers != list(range(1, len(numbers) + 1)):
        return (
            f"run {run} has angle segments {numbers}, which are not "
            "contiguous from 1. A segment is missing, or a file from another "
            "run landed here."
        )
    return ""


def _subrun_mismatches(measurement: Any) -> list[tuple[int, int, int]]:
    """Segments whose subrun does not follow from the run number.

    Returns:
        ``(segment, found_subrun, expected_subrun)`` for each mismatch.
    """
    from nr_workbench.instrument.reduced import parse_segment_name

    found: list[tuple[int, int, int]] = []
    for segment, path in sorted(measurement.partials.items()):
        parsed = parse_segment_name(Path(path).name)
        if parsed is None:
            continue
        subrun = parsed.subrun
        expected = measurement.run + segment - 1
        if subrun != expected:
            found.append((segment, subrun, expected))
    return found


def fingerprint_entries(entries: Any) -> str:
    """A digest of a run's file listing, over files already stat'ed.

    A caller that has just listed a directory has every size and mtime in hand;
    stat'ing each file again to fingerprint it would double the traffic to an
    NFS server that is being polled every minute.

    Args:
        entries: ``(name, size, mtime_ns)`` per file, with ``size`` and
            ``mtime_ns`` both ``None`` for a file that could not be read.

    Returns:
        A hex digest that changes when any file is added, removed, resized or
        rewritten.
    """
    import hashlib

    digest = hashlib.sha256()
    for name, size, mtime_ns in sorted(entries, key=lambda entry: entry[0]):
        if size is None:
            digest.update(f"{name}:missing".encode())
            continue
        digest.update(f"{name}:{size}:{mtime_ns}".encode())
    return digest.hexdigest()
