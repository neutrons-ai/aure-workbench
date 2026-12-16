"""What a REF_L reduced file is called, in one place.

Filename conventions used to be spelled out in five modules -- ``project/scan``,
``spec/resolve``, ``commands/model``, ``instrument/header`` and AuRE's own
instrument registry -- none of which knew the others existed. When
``_autoreduction.dat`` arrived, ``scan`` was taught about it first, which made
the files visible and let them flow straight into a ``nrw model new`` that
wrote ``dq_is_fwhm: true`` for a file whose header says ``sigma``. **Making one
layer smarter made the failure less visible, not more.** This module is the
remedy: one place that knows what these files are called, and one place that
decides what they are.

Two questions, answered differently on purpose:

**What is this file called?** Local, from the patterns below. The run, segment
and subrun come out of the name, and nothing else on disk carries the segment
number for the ``new_reduction`` dialect -- its header describes the whole run
and is byte-identical in every one of that run's files.

**What is this file?** :func:`role` asks **AuRE**, which is the tool that will
actually build the fit. If AuRE says a state's files are one complete curve
and nrw says they are angle segments, AuRE's view is the one the fit obeys, so
a setup written on nrw's view is wrong whatever nrw believes. That is not
hypothetical: before AuRE learned this dialect, nrw called
``_autoreduction.dat`` files partials and AuRE called them combined, and the
mismatch cost a beamtime. :func:`disagreement` exists to surface exactly that,
rather than let one side win quietly.

AuRE is a hard dependency, but every import of it in this package is guarded
(see ``aure_adapter``) because a broken or absent install must degrade rather
than crash. The fallback here is the local patterns, which is what nrw used
before it could ask.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: The complete curve: every segment spliced into one file.
COMBINED_RE = re.compile(r"^REFL_(?P<run>\d+)_combined_data_auto\.txt$")

#: Per-segment files, in both reduction dialects.
#:
#: ``_partial.txt`` is the established reduction (REF_L v1 upstream);
#: ``_autoreduction.dat`` comes from the ``new_reduction`` pipeline (REF_L v2).
#: Same ``run / seg / subrun`` scheme, different suffix *and* extension -- and
#: the two disagree about what the fourth column means (FWHM vs sigma), which
#: is why that is read from each file's header and never inferred from a name.
PARTIAL_RE = re.compile(
    r"^REFL_(?P<run>\d+)_(?P<seg>\d+)_(?P<subrun>\d+)"
    r"_(?P<dialect>partial\.txt|autoreduction\.dat)$"
)

#: Per-dialect suffixes, in the order a glob should try them.
_SEGMENT_SUFFIXES: tuple[str, ...] = ("_partial.txt", "_autoreduction.dat")

#: Extensions a reduced steady-state file may have.
#:
#: Checked before the patterns, so anything else is skipped without reaching
#: them and without being reported as unreadable. That is how a directory of
#: three valid ``.dat`` files came to look like an empty one: the extension
#: filter dropped them silently and the scan said "no data found", naming
#: neither the files nor the extension as the reason.
STEADY_SUFFIXES = frozenset({".txt", ".dat"})

#: Dialect names, matching the instrument names AuRE registers.
PARTIAL_DIALECT = "partial"
AUTOREDUCTION_DIALECT = "autoreduction"


@dataclass(frozen=True)
class ReducedName:
    """What a per-segment filename says about itself.

    Attributes:
        run: The measurement the segment belongs to.
        segment: 1-based segment index, and the only place it is recorded for
            the ``new_reduction`` dialect.
        subrun: The run that produced this particular segment. Usually but not
            always ``run + segment - 1``.
        dialect: :data:`PARTIAL_DIALECT` or :data:`AUTOREDUCTION_DIALECT`.
    """

    run: int
    segment: int
    subrun: int
    dialect: str


def parse_segment_name(name: str) -> ReducedName | None:
    """Read a per-segment filename, or ``None`` if it is not one."""
    match = PARTIAL_RE.match(Path(name).name)
    if match is None:
        return None
    return ReducedName(
        run=int(match.group("run")),
        segment=int(match.group("seg")),
        subrun=int(match.group("subrun")),
        dialect=(
            AUTOREDUCTION_DIALECT
            if match.group("dialect").endswith(".dat")
            else PARTIAL_DIALECT
        ),
    )


def parse_combined_name(name: str) -> int | None:
    """The run a combined-curve filename names, or ``None``."""
    match = COMBINED_RE.match(Path(name).name)
    return int(match.group("run")) if match else None


# ---------------------------------------------------------------------------
# Names about to be *written* -- stricter than names being read
# ---------------------------------------------------------------------------

#: The longest filename most filesystems accept, in bytes.
MAX_NAME_BYTES = 255


def segment_filename(run: int, segment: int, subrun: int, dialect: str) -> str:
    """The exact filename the reduction writes for one segment.

    Args:
        run: The measurement.
        segment: 1-based segment index.
        subrun: The run that produced this segment.
        dialect: :data:`PARTIAL_DIALECT` or :data:`AUTOREDUCTION_DIALECT`.

    Returns:
        The canonical name, e.g. ``REFL_218386_2_218387_partial.txt``.

    Raises:
        ValueError: If the dialect is not one this module knows.
    """
    suffixes = {
        PARTIAL_DIALECT: _SEGMENT_SUFFIXES[0],
        AUTOREDUCTION_DIALECT: _SEGMENT_SUFFIXES[1],
    }
    if dialect not in suffixes:
        raise ValueError(f"unknown reduction dialect {dialect!r}")
    return f"REFL_{run}_{segment}_{subrun}{suffixes[dialect]}"


def combined_filename(run: int) -> str:
    """The exact filename the reduction writes for a combined curve."""
    return f"REFL_{run}_combined_data_auto.txt"


#: The combined curve the ``new_reduction`` pipeline registers on Tiled beside
#: its ``_autoreduction.dat`` segments. The folder scan lists it as its
#: measurement's combined curve, and a pull from Tiled copies one in only when
#: asked; nothing fits it (:func:`fitting_names`), because AuRE calls every
#: ``_autoreduction.dat`` file a segment.
COMBINED_AUTOREDUCTION_RE = re.compile(
    r"^REFL_(?P<run>\d+)_combined_autoreduction\.dat$"
)


def combined_autoreduction_filename(run: int) -> str:
    """The exact filename the ``new_reduction`` pipeline gives a combined curve."""
    return f"REFL_{run}_combined_autoreduction.dat"


def canonical_combined_autoreduction(name: str) -> int | None:
    """The run of a combined ``_autoreduction.dat`` curve, only if *name* is
    exactly the one its pipeline writes (as :func:`canonical_name` holds the
    others); ``None`` otherwise."""
    match = COMBINED_AUTOREDUCTION_RE.match(name)
    if match is None:
        return None
    run = int(match.group("run"))
    return run if combined_autoreduction_filename(run) == name else None


def canonical_name(name: str) -> ReducedName | int | None:
    """Parse *name* only if it is exactly a name the reduction would write.

    The patterns above are for *reading* and are deliberately forgiving: `$`
    also matches before a trailing newline, and ``\\d`` accepts any Unicode
    digit, which ``int()`` then quietly converts. That is harmless when
    classifying files already on disk. It is not harmless for a name that is
    about to become a path inside a project -- copied from a shared facility
    folder that anyone on the team can write to, or later from a remote
    source. So a name is accepted here only if rebuilding it from the parsed
    integers reproduces it byte for byte, which rules out trailing newlines,
    non-ASCII digits, leading zeros, separators, and anything else a pattern
    match would let through.

    Args:
        name: A bare filename. A path is rejected rather than reduced to its
            final component, because the caller is about to write it.

    Returns:
        The parsed segment, the run of a combined curve, or ``None`` when the
        name is not exactly canonical.
    """
    if not name or "\x00" in name or len(name.encode("utf-8")) > MAX_NAME_BYTES:
        return None
    if Path(name).name != name or "/" in name or "\\" in name:
        return None

    segment = parse_segment_name(name)
    if segment is not None:
        rebuilt = segment_filename(
            segment.run, segment.segment, segment.subrun, segment.dialect
        )
        return segment if rebuilt == name else None

    run = parse_combined_name(name)
    if run is not None:
        return run if combined_filename(run) == name else None
    return None


#: What a reduced file is to its measurement, in nrw's words. A measurement
#: (keyed by its first run number) is N angle segments -- the curves a fit
#: co-refines -- plus other artifacts, of which the combined curve, every
#: segment stitched into one, is the one nrw reads today. :func:`role` speaks
#: AuRE's words, "partial" for a segment, to compare the two tools; nrw says
#: "segment" because "partial" is also the name of one reduction dialect.
SEGMENT = "segment"
COMBINED = "combined"


def fitting_names(names: Iterable[str]) -> list[str]:
    """Which of one measurement's reduced files a fit uses.

    Its angle segments; or its combined curve when it has no segments at all.
    The combined curve is a stitched convenience, fitted only when nothing
    else exists -- the rule ``nrw model new`` follows. A combined
    ``_autoreduction.dat`` curve is never fitted: AuRE would read it as a
    segment. Here so that the files apply copies into a sample are the files a
    fit of it will read.

    Args:
        names: File names of one measurement.

    Returns:
        The names to fit, in the order given.
    """
    names = list(names)
    segments = [name for name in names if parse_segment_name(name) is not None]
    if segments:
        return segments
    return [name for name in names if parse_combined_name(name) is not None]


def segment_globs(run: int | str, segment: int | str = "*") -> list[str]:
    """Glob patterns matching one run's segment files, in both dialects.

    Enumeration is the one thing AuRE cannot be asked for -- it classifies a
    path it is given, it does not search a directory -- so the patterns live
    here and every caller that searches uses this rather than writing its own.

    Args:
        run: The measurement.
        segment: A specific segment, or ``"*"`` for all of them.

    Returns:
        Patterns to try, in order. Callers should report **all** of them when
        nothing matches: naming only one sends someone looking for a file
        under a name their reduction never writes.
    """
    return [f"REFL_{run}_{segment}_*{suffix}" for suffix in _SEGMENT_SUFFIXES]


def find_segments(
    directory: Path, run: int | str, segment: int | str = "*"
) -> list[Path]:
    """Every segment file for *run* in *directory*, both dialects, sorted."""
    return sorted(
        match
        for pattern in segment_globs(run, segment)
        for match in Path(directory).glob(pattern)
    )


# ---------------------------------------------------------------------------
# What a file *is* -- asked of AuRE, which is what builds the fit
# ---------------------------------------------------------------------------


def _aure_roles() -> tuple | None:
    """AuRE's ``(instruments, PARTIAL, COMBINED)``, or ``None`` if unavailable."""
    try:
        from aure import instruments

        return (instruments, instruments.PARTIAL, instruments.COMBINED)
    except Exception:
        return None


def role(path: str | Path) -> str:
    """``"partial"``, ``"combined"`` or ``"unknown"`` for *path*.

    Asks AuRE, falling back to the local patterns when it cannot be imported.
    The names match AuRE's own role constants so the two can be compared
    directly.
    """
    resolved = _aure_roles()
    if resolved is not None:
        instruments, partial, combined = resolved
        try:
            answer = instruments.file_role(str(path))
            if answer in (partial, combined):
                return answer
        except Exception:
            pass
    return _local_role(path)


def _local_role(path: str | Path) -> str:
    """The answer from the patterns in this module alone."""
    name = Path(path).name
    if parse_segment_name(name) is not None:
        return "partial"
    if parse_combined_name(name) is not None:
        return "combined"
    return "unknown"


def disagreement(path: str | Path) -> str | None:
    """How AuRE and nrw differ about *path*, or ``None`` if they agree.

    Worth checking wherever a setup is about to be written. Two tools reading
    the same directory and reaching different conclusions about what is in it
    is the failure this module exists to prevent, and it is invisible from
    either side alone: each is internally consistent and simply wrong about
    what the other will do.

    Returns ``None`` when AuRE is unavailable -- an absent dependency is not a
    disagreement, and reporting one would send the reader after a phantom.
    """
    resolved = _aure_roles()
    if resolved is None:
        return None
    instruments, _, _ = resolved
    try:
        theirs = instruments.file_role(str(path))
        instrument = instruments.resolve_by_name(str(path)).name
    except Exception:
        return None
    ours = _local_role(path)
    if theirs == ours:
        return None
    return (
        f"{Path(path).name}: nrw reads this as {ours!r}, AuRE as {theirs!r} "
        f"(instrument {instrument!r}). AuRE's view is the one a fit obeys, so a "
        f"setup written on nrw's view would be wrong. Check that the installed "
        f"AuRE knows this format -- `aure formats` lists what it reads."
    )


def disagreements(paths: Iterable[str | Path]) -> list[str]:
    """:func:`disagreement` over several paths, empty when all agree."""
    return [msg for msg in (disagreement(p) for p in paths) if msg]


class ReducedDataError(ValueError):
    """Bytes that are not a reduced reflectivity file, whatever they are named."""


def reduced_table(data: bytes) -> Any:
    """Parse a reduced file's bytes into its table: Q, R, dR, and dQ if present.

    One parser for everything that is handed bytes rather than a path -- the
    Experiment page's quick look and apply's check before it copies -- so a
    file the page can plot is exactly a file apply will copy, and the reverse.

    Args:
        data: The file's content.

    Returns:
        A two-dimensional ``numpy`` array, one row per point.

    Raises:
        ReducedDataError: The bytes contain NUL, do not parse as a numeric
            table, or have fewer than three columns. The message reads as a
            predicate of the file: ``f"{name} {exc}"``.
    """
    import io

    import numpy as np

    if b"\x00" in data:
        raise ReducedDataError("contains NUL bytes, so it is not a reduced text file")
    # Said here rather than left to numpy, which warns on stderr for an empty
    # table -- and silencing a warning is process-wide, in a threaded server.
    if not any(
        line.strip() and not line.lstrip().startswith(b"#")
        for line in data.splitlines()
    ):
        raise ReducedDataError("has no data rows")
    try:
        table = np.loadtxt(io.BytesIO(data), ndmin=2)
    except ValueError as exc:
        raise ReducedDataError(f"is not reduced data ({exc})") from exc
    if table.size == 0 or table.shape[1] < 3:
        columns = table.shape[1] if table.size else 0
        raise ReducedDataError(
            f"has {columns} column(s); reduced data has at least Q, R and dR"
        )
    return table
