"""Take an assessment's answer: hold it to nrw's rules, write it, apply it.

An assessment session (:mod:`nr_workbench.agent.assessment`) writes one answer
file. ``nrw experiment answer <file>`` shows what taking it would change; with
``--write`` it takes it:

1. **The answer is held to nrw's rules** for the text it writes into
   ``sample.md`` -- sample ids, one-line fields, prose without headings or a
   second run table -- and to the experiment's facts: every sequence id must be
   a measurement the data source, the catalog or a sample knows, and each is in
   one sample at most. Text that breaks a rule is repaired when the repair is
   mechanical (a heading becomes bold text) and dropped otherwise, and every
   repair is recorded in the assessment's checks.
2. **It is merged with the assessment as last taken** (``current.json``): an
   answer returns only the samples it changes. A measurement fitted in a sample
   stays there unless the answer moves it and says why; one a person placed
   stays where they put it; one the answer leaves out stays where it was. A
   sample left with no measurement goes, unless a person made it or wrote in it.
3. **It is written into the catalog**, each change logged as
   :data:`~nr_workbench.experiment.changelog.HOW_ASSESSMENT`. **People's edits
   win**: a sample's field whose last change in ``experiment/changes.jsonl``
   was not an assessment's is a person's, and is written only while it is
   empty; a run a person placed (set its sample, type, condition or note) is
   left as it is, and a segment count, a name or a title set by a person or
   another program does not stop an assessment placing it. A measurement is
   assigned once its files may be copied (``complete`` in ``nrw experiment
   status``). A sample an assessment made, left with no
   measurement and nothing a person wrote, is removed: its folder too when it
   holds only nrw's untouched scaffold, else the folder is kept and its
   ``sample.md`` released, as ``nrw experiment release`` does.
4. **The catalog is applied**, as ``nrw experiment apply --write`` does.
5. **The merged assessment is written to** ``.nrw/assessment/current.json``,
   what the next assessment revises, and for people to read to
   ``ASSESSMENT.md`` at the project's root. Each sample's task is also written
   to ``.nrw/assessment/tasks/<sample>.md``, for a session whose ``sample.md``
   declares none (``nrw experiment tasks``).

An answer that places none of the measurements is refused: the session did not
see them. Nothing is taken into a project with a link where the take writes,
nor with a sample id in ``current.json`` that nrw would not have written: the
take runs with the person's rights, after a session that could write anything
in the project. Ported from nr-watcher's ``assess.py`` and ``catalog.py`` at
``f55a3c7``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import unicodedata
from collections import Counter
from collections.abc import Collection
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from nr_workbench.agent.assessment import (
    ASSESSMENT_DIR,
    CURRENT_FILE,
    authorship,
    context_paths,
    fitted,
    measurements,
)
from nr_workbench.experiment.changelog import HOW_ASSESSMENT, run_record, sample_record


class AnswerError(Exception):
    """An answer that cannot be taken at all, and why."""


# ---------------------------------------------------------------------------
# The assessment
# ---------------------------------------------------------------------------


@dataclass
class Measurement:
    sequence_id: int
    type: str = "full Q"
    condition: str = ""
    note: str = ""


@dataclass
class SampleAssessment:
    sample_id: str
    title: str = ""
    description: str = ""
    mounting: str = "unknown"
    measurement_conditions: str = ""
    fits_to_perform: str = ""
    rationale: str = ""
    measurements: list[Measurement] = field(default_factory=list)
    #: Known by its id alone: the catalog keeps its own record of it.
    placeholder: bool = False

    def context_fields(self) -> dict[str, str]:
        """The fields the catalog keeps for a sample, as it names them."""
        return {name: getattr(self, name) for name in SAMPLE_KEYS}


@dataclass
class Assessment:
    experiment: dict[str, str] = field(default_factory=dict)
    samples: list[SampleAssessment] = field(default_factory=list)
    unassigned: list[dict[str, Any]] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    confidence: str = "low"
    #: Each repair, and each rule that changed the answer: its checks.
    problems: list[str] = field(default_factory=list)
    #: How the analysis maps the science, in the session's words.
    approach: str = ""
    #: The next fitting sessions, most valuable first: ``{"sample_id", "why"}``.
    plan: list[dict[str, str]] = field(default_factory=list)
    #: The answer had a fitting plan: only the samples it lists are fitted.
    planned: bool = False
    #: Fitted measurements this answer moved to another sample, to correct
    #: where they were: ``{"sequence_id", "from", "to", "why"}``.
    moves: list[dict[str, Any]] = field(default_factory=list)
    #: Sequence id -> the samples a move took it out of, whose fits of it no
    #: longer keep it there (:func:`placements_to_keep`).
    released: dict[str, list[str]] = field(default_factory=dict)
    #: The answer file taken, relative to the project when it is in it.
    answer: str = ""
    #: When the session that wrote it was briefed, ISO-8601 UTC: what had
    #: happened by then is what it was made with.
    asked_at: str = ""
    #: When it was taken, ISO-8601 UTC.
    taken_at: str = ""
    #: The measurements known when it was taken, by sequence id.
    measurements: list[int] = field(default_factory=list)
    #: The files in ``context/`` when it was taken, relative to the project.
    context: list[str] = field(default_factory=list)

    def assignment(self) -> dict[int, tuple[str, Measurement]]:
        out: dict[int, tuple[str, Measurement]] = {}
        for sample in self.samples:
            for measurement in sample.measurements:
                out[measurement.sequence_id] = (sample.sample_id, measurement)
        return out

    def sample(self, sample_id: str) -> SampleAssessment | None:
        return next((s for s in self.samples if s.sample_id == sample_id), None)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Assessment:
        samples = [
            SampleAssessment(
                **{
                    **{k: v for k, v in s.items() if k != "measurements"},
                    "measurements": [
                        Measurement(**m) for m in s.get("measurements", [])
                    ],
                }
            )
            for s in data.get("samples", [])
        ]
        known = set(cls.__dataclass_fields__)
        rest = {k: v for k, v in data.items() if k in known and k != "samples"}
        return cls(samples=samples, **rest)


def current_path(root: Path) -> Path:
    """Where the assessment as last taken is kept."""
    return Path(root) / ASSESSMENT_DIR / CURRENT_FILE


def load_current(root: Path) -> Assessment | None:
    """The assessment as last taken, or ``None`` before the first.

    A session can write the file, and its sample ids name files, folders and
    command lines, so each sample's and each step of the plan's is held to the
    catalog's rule for a sample id: nrw writes no other.

    Raises:
        AnswerError: If it cannot be read, since a merge would lose what it
            holds; or it names a sample by an id nrw would not have written.
    """
    from nr_workbench.experiment.model import (
        CatalogValidationError,
        validate_sample_id,
    )

    path = current_path(root)
    if not path.is_file():
        return None
    try:
        current = Assessment.from_dict(json.loads(path.read_text(encoding="utf-8")))
        ids = [s.sample_id for s in current.samples]
        ids += [step["sample_id"] for step in current.plan]
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise AnswerError(f"{path} cannot be read: {exc}") from exc
    for sample_id in ids:
        try:
            validate_sample_id(sample_id)
        except CatalogValidationError as exc:
            raise AnswerError(f"{path} was not written by nrw: {exc}") from exc
    return current


# ---------------------------------------------------------------------------
# Holding the answer to nrw's rules
# ---------------------------------------------------------------------------

_HEADING_LINE_RE = re.compile(r"^[ \t]*(#{1,6})(?:[ \t]+(.*?))?[ \t#]*$", re.MULTILINE)
_FENCE_LINE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,}).*$", re.MULTILINE)
#: A line nrw reads, in a sample's measurement conditions, as the note on that
#: run (``nr_workbench.sample_md.RUN_NOTE_RE``) when it adopts sample.md.
_RUN_NOTE_LINE_RE = re.compile(r"^- Run (\d+):", re.MULTILINE)
#: Characters that break a line somewhere (U+2028 and U+2029 as escapes: an
#: editor offering to remove "unusual line terminators" deletes them literally).
_BREAKS = "\v\f\x1c\x1d\x1e\x85  "
_BIDI = "‪‫‬‭‮⁦⁧⁨⁩"

#: Marks text cut to fit.
CUT_MARK = " [...]"
#: How long each experiment field may be. It only guards against a runaway
#: answer: the summaries of a ten-sample experiment have reached 4,900.
EXPERIMENT_CHARS = 12_000

#: The fields the catalog keeps for a sample.
SAMPLE_KEYS = (
    "title",
    "description",
    "mounting",
    "measurement_conditions",
    "fits_to_perform",
)


def _scrub(text: str, *, keep: str) -> str:
    out = []
    for char in text:
        if char in keep:
            out.append(char)
        elif char in _BREAKS:
            out.append("\n" if "\n" in keep else " ")
        elif char in _BIDI or unicodedata.category(char) == "Cc":
            continue
        else:
            out.append(char)
    return "".join(out)


def shortened(text: str, limit: int) -> str:
    """*text* within *limit* characters: cut after a sentence, else a word, and marked."""
    if len(text) <= limit:
        return text
    room = text[: max(limit - len(CUT_MARK), 0)]
    end = max(room.rfind(". "), room.rfind(".\n"), room.rfind("\n"))
    if end < len(room) // 2:
        end = room.rfind(" ")
    kept = room[: end + 1] if end > 0 else room
    return kept.rstrip() + CUT_MARK


def repair_line(value: Any, limit: int = 200) -> str:
    text = _scrub(str(value or ""), keep="")
    text = " ".join(text.replace("\n", " ").split())
    text = text.replace("|", "/").replace("<!--", "").replace("-->", "")
    return shortened(text.strip(), limit)


def repair_prose(value: Any, limit: int = 20_000) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _scrub(text, keep="\n\t")
    text = text.replace("<!--", "").replace("-->", "")
    text = _HEADING_LINE_RE.sub(
        lambda m: f"**{m.group(2).strip()}**" if m.group(2) else "", text
    )
    text = _FENCE_LINE_RE.sub("", text)
    lines = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            line = " ; ".join(cell.strip() for cell in stripped.strip("|").split("|"))
        lines.append(line)
    return shortened("\n".join(lines).strip(), limit)


def _bounded(
    value: Any, limit: int, what: str, problems: list[str], *, line: bool = False
) -> str:
    """Text the catalog does not keep, within *limit*; a cut is said in the checks."""
    whole = repair_line(value, 10**9) if line else repair_prose(value, limit=10**9)
    if len(whole) > limit:
        problems.append(f"{what} was {len(whole)} characters; cut to {limit}")
    return shortened(whole, limit)


def _reword_run_lines(text: str) -> str:
    """*text* with each ``- Run <n>:`` line opening ``- Note on run <n>:`` instead."""
    return _RUN_NOTE_LINE_RE.sub(lambda m: f"- Note on run {m.group(1)}:", text)


def _checked(kind: str, name: str, value: Any, problems: list[str], where: str) -> Any:
    """*value* as the catalog takes it for *name*: as it is, repaired, or dropped."""
    from nr_workbench.experiment.model import (
        CatalogValidationError,
        _clean_run_field,
        _clean_sample_field,
    )

    validate = _clean_sample_field if kind == "sample" else _clean_run_field
    if name == "measurement_conditions" and isinstance(value, str):
        reworded = _reword_run_lines(value)
        if reworded != value:
            problems.append(
                f"{where}: {name}: a line opening '- Run <n>:' was reworded, which "
                "nrw would read as that run's note"
            )
            value = reworded
    try:
        return validate(name, value)
    except CatalogValidationError:
        pass
    repaired = (
        repair_line(value)
        if name in ("title", "measurement", "condition")
        else repair_prose(value)
    )
    if name == "measurement_conditions":
        repaired = _reword_run_lines(repaired)
    try:
        result = validate(name, repaired)
    except CatalogValidationError as exc:
        problems.append(f"{where}: {name} dropped ({exc})")
        return "" if name != "mounting" else "unknown"
    problems.append(f"{where}: {name} was repaired to meet nrw's rules")
    return result


def _slug(text: str, *, limit: int) -> str:
    """Lower-case letters, digits and single hyphens, at most *limit* long."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(slug) > limit:
        slug = slug[:limit].rsplit("-", 1)[0] or slug[:limit]
    return slug.strip("-")


def _unique_id(wanted: str, taken: set[str]) -> str:
    from nr_workbench.experiment.model import CatalogValidationError, validate_sample_id

    candidate = _slug(wanted, limit=48) or "sample"
    try:
        validate_sample_id(candidate)
    except CatalogValidationError:
        candidate = f"s-{candidate}"[:48]
    base, n = candidate, 2
    while candidate.casefold() in taken:
        candidate = f"{base[:44]}-{n}"
        n += 1
    taken.add(candidate.casefold())
    return candidate


def _sequence_id(item: Any) -> int | None:
    try:
        return int(item.get("sequence_id"))
    except (TypeError, ValueError, AttributeError):
        return None


def check_usable(
    answer: dict[str, Any], known: Collection[int], *, previous: Assessment | None
) -> None:
    """Refuse an answer that places none of the experiment's measurements.

    The session is told to place every measurement, in a sample or in
    ``unassigned``. An answer that places none did not see them, and holding it
    to the rules would turn each gap into a decision. With a previous
    assessment an answer returns only the samples it changes, so one that
    changes none but plans the next sessions is an answer too.

    Raises:
        AnswerError: Saying what the answer said instead.
    """
    if not known:
        return
    mentioned: set[int | None] = set()
    for raw in answer.get("samples") or []:
        if isinstance(raw, dict):
            mentioned.update(_sequence_id(m) for m in raw.get("measurements") or [])
    mentioned.update(_sequence_id(item) for item in answer.get("unassigned") or [])
    if mentioned & set(known):
        return
    plan = answer.get("fit_plan")
    if previous is not None and isinstance(plan, dict) and plan.get("next"):
        return
    experiment = answer.get("experiment")
    said = repair_line(
        experiment.get("summary") if isinstance(experiment, dict) else "", 300
    )
    raise AnswerError(
        f"the answer places none of the {len(known)} measurements"
        + (f"; it says: {said}" if said else "")
    )


def validate_answer(
    answer: dict[str, Any],
    *,
    known: Collection[int],
    sticky: dict[int, str],
    previous: Assessment | None = None,
    scientist: Collection[int] = frozenset(),
    keep: Collection[str] = frozenset(),
) -> Assessment:
    """Hold an answer to the rules. Never raises for content; records problems.

    Args:
        answer: The session's JSON.
        known: Every measurement of the experiment, by sequence id.
        sticky: Sequence id -> sample it must stay in (fitted there, or placed
            there by a person; :func:`placements_to_keep`). A fitted
            measurement the answer places elsewhere and lists in ``moves`` is
            moved: a correction.
        previous: The assessment this one revises, for what the answer left out.
        scientist: Measurements a person placed: no move takes them away.
        keep: Samples a person made or wrote in, kept with no measurement; any
            other such sample is removed.
    """
    known = set(known)
    problems: list[str] = []
    taken: set[str] = set()
    samples: list[SampleAssessment] = []
    placed: dict[int, str] = {}
    renamed: dict[str, str] = {}

    for raw in answer.get("samples") or []:
        if not isinstance(raw, dict):
            continue
        wanted = str(raw.get("sample_id") or raw.get("title") or "sample")
        sid = _unique_id(wanted, taken)
        renamed[wanted] = sid
        if sid != wanted:
            problems.append(f"sample id {wanted!r} became {sid!r}")
        where = f"sample {sid}"
        sample = SampleAssessment(sample_id=sid)
        sample.title = _checked(
            "sample", "title", raw.get("title") or sid, problems, where
        )
        for name in ("description", "measurement_conditions", "fits_to_perform"):
            setattr(
                sample,
                name,
                _checked("sample", name, raw.get(name) or "", problems, where),
            )
        if raw.get("mounting") in ("unknown", "once", "remounted"):
            sample.mounting = raw["mounting"]
        sample.rationale = _bounded(
            raw.get("rationale"), 2000, f"{where}: rationale", problems
        )
        for item in raw.get("measurements") or []:
            if not isinstance(item, dict):
                continue
            seq = _sequence_id(item)
            if seq is None:
                problems.append(
                    f"{where}: a measurement without a usable sequence id was dropped"
                )
                continue
            if seq not in known:
                problems.append(f"{where}: {seq} is not a known measurement; dropped")
                continue
            if seq in placed:
                problems.append(
                    f"{seq} was placed in {placed[seq]} and {sid}; kept in {placed[seq]}"
                )
                continue
            placed[seq] = sid
            sample.measurements.append(
                Measurement(
                    sequence_id=seq,
                    type=_checked(
                        "run",
                        "measurement",
                        item.get("type") or "full Q",
                        problems,
                        where,
                    )
                    or "full Q",
                    condition=_checked(
                        "run", "condition", item.get("condition") or "", problems, where
                    ),
                    note=_checked(
                        "run", "note", item.get("note") or "", problems, where
                    ),
                )
            )
        samples.append(sample)

    unassigned = []
    for item in answer.get("unassigned") or []:
        seq = _sequence_id(item)
        if seq in known and seq not in placed:
            reason = _bounded(
                item.get("reason"),
                1000,
                f"why {seq} is unassigned",
                problems,
                line=True,
            )
            unassigned.append({"sequence_id": seq, "reason": reason})
            placed[seq] = ""

    told = answer.get("experiment")
    told = told if isinstance(told, dict) else {}
    experiment = {
        "title": _bounded(
            told.get("title"), 200, "the experiment's title", problems, line=True
        )
    }
    for key in ("summary", "science_goal", "techniques_and_environment"):
        experiment[key] = _bounded(
            told.get(key), EXPERIMENT_CHARS, f"the experiment's {key}", problems
        )
    confidence = answer.get("confidence")
    result = Assessment(
        experiment=experiment,
        samples=samples,
        unassigned=unassigned,
        open_questions=[
            _bounded(q, 1500, "an open question", problems, line=True)
            for q in answer.get("open_questions") or []
            if str(q).strip()
        ],
        confidence=confidence if confidence in ("low", "medium", "high") else "low",
        problems=problems,
    )
    # Corrections of where fitted measurements were: placed elsewhere, and
    # listed with why. A person's placements are not the session's to move.
    why_moved = {}
    for item in answer.get("moves") or []:
        seq = _sequence_id(item)
        if seq in known and seq not in scientist:
            why_moved[seq] = _bounded(
                item.get("why"), 600, f"why {seq} moves", problems, line=True
            )
    moved = {
        seq: sid
        for seq, sid in sticky.items()
        if seq in why_moved and placed.get(seq) not in (None, "", sid)
    }
    sticky = {seq: sid for seq, sid in sticky.items() if seq not in moved}
    for seq, origin in sorted(moved.items()):
        result.moves.append(
            {
                "sequence_id": seq,
                "from": origin,
                "to": placed[seq],
                "why": why_moved[seq],
            }
        )
        problems.append(
            f"{seq} moved from {origin}, where it was fitted, to {placed[seq]}: "
            f"{why_moved[seq]}"
        )
    # The samples it did not change, then decisions that are not the
    # session's to change, then what it left out.
    carried = _carry_untouched(result, known, previous=previous)
    if carried:
        problems.append(
            f"not in this answer, so kept as they were: {', '.join(carried)}"
        )
    problems += keep_placements(result, sticky, known=known, previous=previous)
    _place_omitted(result, known, previous=previous, problems=problems)
    for sample in result.samples:
        sample.measurements.sort(key=lambda m: m.sequence_id)
    problems += drop_empty_samples(result, keep=keep)
    if previous is not None:
        # In the order people have seen them, new samples last.
        order = {s.sample_id: n for n, s in enumerate(previous.samples)}
        result.samples.sort(key=lambda s: order.get(s.sample_id, len(order)))
    _read_plan(answer, result, renamed=renamed, problems=problems)
    problems += task_every_planned_sample(result)
    return result


def drop_empty_samples(
    result: Assessment, *, keep: Collection[str] = frozenset()
) -> list[str]:
    """Remove, in place, the samples left with no measurement, but people's.

    A sample is a physical sample measured; one whose measurements all went
    elsewhere is a leftover. Its catalog record, and its folder when that holds
    nothing of its own, are removed after it (:func:`plan_sync`).

    Returns:
        One line naming the samples removed, for the checks.
    """
    empty = [
        s.sample_id
        for s in result.samples
        if not s.measurements and s.sample_id not in keep
    ]
    result.samples = [s for s in result.samples if s.sample_id not in empty]
    return [f"no measurement left in {', '.join(empty)}, so removed"] if empty else []


def planned_task(sample: SampleAssessment, why: str = "") -> str:
    """A first step, for a sample the plan names with no task written for it."""
    why = " ".join(str(why or "").split()).rstrip(".")
    seqs = (
        ", ".join(str(m.sequence_id) for m in sample.measurements) or "its measurements"
    )
    return repair_prose(
        (f"Planned next because: {why}. " if why else "")
        + f"Fit measurement(s) {seqs}, co-refining the angle segments of each, starting "
        "from the stack in the description and, where this sample has been "
        "fitted before, from its best fit so far. Bring back the fitted values with "
        "their uncertainties and the chi-squared, say what the fit shows and what it "
        "leaves open, and write a brief report."
    )


def task_every_planned_sample(result: Assessment) -> list[str]:
    """Give each sample in the plan without a fits to perform a task, in place.

    nrw gives no session brief for a sample whose ``sample.md`` declares no
    task, so a planned sample left without one would wait for ever. The task
    written is the plan's own reason for the step, as a first step from the
    sample's description; the next assessment rewrites it. A sample known by
    its id alone gets one too: the catalog takes it where its record has none.

    Returns:
        One line per sample given a task, for the checks.
    """
    said = []
    for step in result.plan:
        sample = result.sample(step["sample_id"])
        if sample is None or sample.fits_to_perform.strip():
            continue
        sample.fits_to_perform = planned_task(sample, step.get("why") or "")
        said.append(
            f"{sample.sample_id} is in the fitting plan with no fits to perform; "
            "one was written from the plan"
        )
    return said


def _carry_untouched(
    result: Assessment, known: set[int], *, previous: Assessment | None
) -> list[str]:
    """Copy in each previous sample the answer leaves alone, as it was.

    An answer returns only the samples it changes. A sample it does not
    describe, and none of whose measurements it places, is kept word for word,
    so that its task stays the one its last session ran.

    Returns:
        The ids of the samples kept.
    """
    if previous is None:
        return []
    answered = {s.sample_id.casefold() for s in result.samples}
    mentioned = set(result.assignment()) | {u["sequence_id"] for u in result.unassigned}
    carried = []
    for old in previous.samples:
        if old.sample_id.casefold() in answered:
            continue
        if any(m.sequence_id in mentioned for m in old.measurements):
            continue
        kept = [replace(m) for m in old.measurements if m.sequence_id in known]
        result.samples.append(replace(old, measurements=kept))
        carried.append(old.sample_id)
    return carried


def _read_plan(
    answer: dict[str, Any],
    result: Assessment,
    *,
    renamed: dict[str, str],
    problems: list[str],
) -> None:
    """The answer's fitting plan, held to the samples the assessment has."""
    raw = answer.get("fit_plan")
    if not isinstance(raw, dict):
        return
    result.planned = True
    result.approach = _bounded(
        raw.get("approach"), 6000, "the plan's approach", problems
    )
    samples = {s.sample_id.casefold(): s.sample_id for s in result.samples}
    for item in raw.get("next") or []:
        if not isinstance(item, dict):
            continue
        wanted = str(item.get("sample_id") or "")
        sid = samples.get(renamed.get(wanted, wanted).casefold())
        if sid is None:
            problems.append(
                f"the fitting plan names {wanted!r}, which is not a sample; left out"
            )
        elif any(step["sample_id"] == sid for step in result.plan):
            problems.append(f"the fitting plan names {sid} twice; the first is kept")
        else:
            why = _bounded(
                item.get("why"), 1000, f"why {sid} is planned", problems, line=True
            )
            result.plan.append({"sample_id": sid, "why": why})


def placements_to_keep(
    fitted: dict[str, list[int]],
    placed: dict[int, str],
    scientist: dict[int, str],
    released: dict[int, set[str]] | None = None,
) -> dict[int, str]:
    """Sequence id -> the sample it must stay in, whatever an answer says.

    A measurement fitted in one sample stays there. One fitted in two (moved
    after a fit, and fitted again) stays where it is now if that is one of the
    two, and is otherwise left to the answer. A person's placements win over
    both.

    Args:
        fitted: Sample -> the measurements its fits used from its own data.
        placed: Sequence id -> its sample in the assessment as last taken.
        scientist: Sequence id -> the sample a person assigned it to.
        released: Sequence id -> samples whose fits of it keep it there no
            more: an answer moved it out of them, saying why.
    """
    released = released or {}
    homes: dict[int, list[str]] = {}
    for sample, seqs in fitted.items():
        for seq in seqs:
            if sample not in released.get(seq, ()):
                homes.setdefault(seq, []).append(sample)
    keep = {}
    for seq, samples in homes.items():
        if len(samples) == 1:
            keep[seq] = samples[0]
        elif placed.get(seq) in samples:
            keep[seq] = placed[seq]
    keep.update(scientist)
    return keep


def released_after(
    released: dict[str, list[str]], moves: list[dict[str, Any]]
) -> dict[str, list[str]]:
    """*released* with *moves* taken into account.

    A measurement moved out of a sample is no longer kept there by its fits;
    moved back into a sample it was fitted in, it is again.
    """
    out = {key: list(value) for key, value in released.items()}
    for move in moves:
        key = str(move["sequence_id"])
        out[key] = sorted((set(out.get(key) or []) | {move["from"]}) - {move["to"]})
    return out


def keep_placements(
    assessment: Assessment,
    sticky: dict[int, str],
    *,
    known: Collection[int],
    previous: Assessment | None = None,
) -> list[str]:
    """Put each measurement that must stay in a sample back into it, in place.

    Args:
        assessment: The assessment to change.
        sticky: Sequence id -> the sample it must stay in.
        known: The experiment's sequence ids; any other is ignored.
        previous: Where a sample missing from *assessment* is copied from.

    Returns:
        One line per measurement moved, for the checks.
    """
    moved = []
    for seq, sid in sorted(sticky.items()):
        if seq not in known:
            continue
        here = assessment.assignment().get(seq)
        if here is not None and here[0] == sid:
            continue
        before = previous.assignment().get(seq) if previous is not None else None
        if here is not None:
            measurement = here[1]
        elif before is not None:
            measurement = replace(before[1])
        else:
            measurement = Measurement(sequence_id=seq)
        for sample in assessment.samples:
            sample.measurements = [
                m for m in sample.measurements if m.sequence_id != seq
            ]
        assessment.unassigned = [
            u for u in assessment.unassigned if u.get("sequence_id") != seq
        ]
        target = assessment.sample(sid) or _carried(assessment, sid, previous)
        target.measurements.append(measurement)
        target.measurements.sort(key=lambda m: m.sequence_id)
        moved.append(f"{seq} kept in {sid} (fitted there, or placed there by a person)")
    return moved


def _carried(
    assessment: Assessment, sample_id: str, previous: Assessment | None
) -> SampleAssessment:
    """Add *sample_id* to *assessment* as the previous assessment described it."""
    old = previous.sample(sample_id) if previous is not None else None
    if old is not None:
        sample = replace(old, measurements=[])
    else:
        # A sample no assessment described (a person made it, say): its id is
        # all there is, and the catalog's record of it stands.
        sample = SampleAssessment(
            sample_id=sample_id, title=sample_id, placeholder=True
        )
    assessment.samples.append(sample)
    return sample


def _place_omitted(
    result: Assessment,
    known: set[int],
    *,
    previous: Assessment | None,
    problems: list[str],
) -> None:
    """Place the measurements an answer left out, as the previous assessment had them.

    Leaving a measurement out is not a decision about it. One placed before
    stays where it was (its sample copied over if the answer left that out
    too), and one left unassigned before stays so. One never placed stays
    unplaced, and the next assessment is shown it again.
    """
    mentioned = set(result.assignment()) | {u["sequence_id"] for u in result.unassigned}
    before = previous.assignment() if previous is not None else {}
    before_unassigned = (
        {u["sequence_id"]: u for u in previous.unassigned}
        if previous is not None
        else {}
    )
    for seq in sorted(known - mentioned):
        if seq in before:
            sid, measurement = before[seq]
            target = result.sample(sid) or _carried(result, sid, previous)
            target.measurements.append(replace(measurement))
            problems.append(f"{seq} was not mentioned; kept in {sid}, as before")
        elif seq in before_unassigned:
            result.unassigned.append(dict(before_unassigned[seq]))
            problems.append(f"{seq} was not mentioned; left unassigned, as before")
        else:
            problems.append(
                f"{seq} was not mentioned and was never placed; left unplaced"
            )


# ---------------------------------------------------------------------------
# Writing it into the catalog
# ---------------------------------------------------------------------------


def _empty(name: str, value: Any) -> bool:
    """Whether a sample field says nothing (a mounting says nothing while unknown)."""
    return value in (None, "") or (name == "mounting" and value == "unknown")


#: The fields of a run's record an assessment writes to place it. A person who
#: set one of them placed the run, and assessments leave the run as it is.
PLACEMENT_FIELDS = frozenset({"sample_id", "measurement", "condition", "note"})


@dataclass
class People:
    """What people decided in the catalog, as its change log tells it.

    Attributes:
        decided: Record name -> field -> value, for the fields whose last
            change was not an assessment's.
        made: The records an assessment made.
    """

    decided: dict[str, dict[str, Any]]
    made: set[str]

    @classmethod
    def read(cls, directory: Path) -> People:
        decided, made = authorship(directory)
        return cls(decided=decided, made=made)

    def fields(self, sample_id: str, record: Any) -> dict[str, Any]:
        """The fields of a sample's record a person wrote, and that say something."""
        theirs = self.decided.get(sample_record(sample_id), {})
        return {
            name: getattr(record, name)
            for name in SAMPLE_KEYS
            if name in theirs and not _empty(name, getattr(record, name))
        }

    def owns_sample(self, sample_id: str, record: Any) -> bool:
        """Whether a person made the sample, or wrote in it."""
        return sample_record(sample_id) not in self.made or bool(
            self.fields(sample_id, record)
        )

    def owns_run(self, key: Any) -> bool:
        """Whether a person placed the run: set one of its
        :data:`PLACEMENT_FIELDS`."""
        return bool(PLACEMENT_FIELDS & set(self.decided.get(run_record(key), {})))


@dataclass
class SyncPlan:
    """What writing an assessment into the catalog changes."""

    sample_changes: list[Any] = field(default_factory=list)
    run_changes: list[Any] = field(default_factory=list)
    #: Sample -> the fields written in it.
    written: dict[str, list[str]] = field(default_factory=dict)
    #: Samples the catalog has no record of yet.
    new_samples: list[str] = field(default_factory=list)
    #: Sample -> the fields a person wrote in it, left as they are.
    people_samples: dict[str, list[str]] = field(default_factory=dict)
    #: Runs a person placed, left as they are.
    people_runs: list[int] = field(default_factory=list)
    #: Run -> the sample it is assigned to; ``None`` when it is taken out of one.
    assigned: dict[int, str | None] = field(default_factory=dict)
    #: Placed measurements whose files may not be copied yet: assigned once
    #: they may.
    waiting: list[int] = field(default_factory=list)
    #: Samples removed: an assessment made them, and none of their runs is left.
    removed: list[str] = field(default_factory=list)
    #: Samples to remove once apply has moved their copies aside.
    removing: list[str] = field(default_factory=list)

    @property
    def changes(self) -> bool:
        return bool(self.sample_changes or self.run_changes)


def plan_sync(
    root: Path,
    catalog: Any,
    assessment: Assessment,
    rows: list[dict[str, Any]],
    people: People,
) -> SyncPlan:
    """What writing *assessment* into *catalog* changes (see the module's docstring).

    Args:
        root: The project.
        catalog: The catalog as it is now.
        assessment: The assessment to write.
        rows: The experiment's steady measurements (:func:`measurements`).
        people: What people decided in the catalog.
    """
    from nr_workbench.experiment.model import RunChange, RunKey, SampleChange

    plan = SyncPlan()
    named = {s.sample_id for s in assessment.samples}
    for sample in assessment.samples:
        sid = sample.sample_id
        current = catalog.samples.get(sid)
        theirs = people.fields(sid, current) if current is not None else {}
        if theirs:
            plan.people_samples[sid] = sorted(theirs)
        wanted = sample.context_fields()
        if sample.placeholder and current is not None:
            # Known here by its id alone: the catalog's record stands, but for
            # what the assessment does know of it (its task), where empty.
            wanted = {
                k: v for k, v in wanted.items() if k != "title" and not _empty(k, v)
            }
        changes = {
            k: v
            for k, v in wanted.items()
            if k not in theirs and (current is None or getattr(current, k) != v)
        }
        if changes:
            plan.sample_changes.append(
                SampleChange(sid, current.rev if current else 0, changes)
            )
            plan.written[sid] = list(changes)
            if current is None:
                plan.new_samples.append(sid)

    placements = assessment.assignment()
    unassigned = {item["sequence_id"] for item in assessment.unassigned}
    for row in rows:
        seq = row["run"]
        if seq not in placements and seq not in unassigned:
            continue
        key = RunKey(seq)
        current = catalog.runs.get(key)
        if current is not None and people.owns_run(key):
            plan.people_runs.append(seq)
            continue
        if seq in placements:
            if not row["complete"]:
                plan.waiting.append(seq)
                continue
            sid, measurement = placements[seq]
            wanted: dict[str, Any] = {
                "sample_id": sid,
                "measurement": measurement.type,
                "condition": measurement.condition,
                "note": measurement.note,
                "title": row["title"],
                "start_time": row["start_time"],
            }
        elif current is not None and current.sample_id:
            wanted = {"sample_id": None}
        else:
            continue
        changes = {
            k: v
            for k, v in wanted.items()
            if current is None or getattr(current, k) != v
        }
        if changes:
            plan.run_changes.append(
                RunChange(key, current.rev if current else 0, changes)
            )
            if "sample_id" in changes:
                plan.assigned[seq] = changes["sample_id"]

    # The samples an assessment made that this one no longer has, with no run
    # left in them once these changes are written.
    after = {key: entry.sample_id for key, entry in catalog.runs.items()}
    for change in plan.run_changes:
        if "sample_id" in change.changes:
            after[change.key] = change.changes["sample_id"]
    occupied = {sid for sid in after.values() if sid}
    for sid, record in sorted(catalog.samples.items()):
        if sid in named or sid in occupied or people.owns_sample(sid, record):
            continue
        if _copies_in_use(root, sid):
            # Moved aside first by apply, which manages only the samples the
            # catalog has, so that no reader takes them for its data.
            plan.removing.append(sid)
            continue
        plan.sample_changes.append(SampleChange(sid, record.rev, delete=True))
        plan.removed.append(sid)
    return plan


def _write(
    workspace: Any, assessment: Assessment, rows: list[dict[str, Any]]
) -> tuple[SyncPlan, list[str]]:
    """Write *assessment* into the catalog; what was planned, and what was refused.

    Planned again once if the catalog changes while it is written. A change
    the catalog refuses is told apart from the others, which are written.
    """
    from nr_workbench.experiment.model import (
        CatalogValidationError,
        RecordConflict,
        SampleChange,
    )

    problems: list[str] = []
    plan = SyncPlan()
    for attempt in (1, 2):
        plan = plan_sync(
            workspace.root,
            workspace.store.load(),
            assessment,
            rows,
            People.read(workspace.store.directory),
        )
        if not plan.changes:
            break
        try:
            workspace.store.update(
                runs=plan.run_changes, samples=plan.sample_changes, how=HOW_ASSESSMENT
            )
            break
        except RecordConflict as exc:
            if attempt == 2:
                problems.append(f"the catalog changed while it was written: {exc}")
        except CatalogValidationError:
            for change in plan.sample_changes + plan.run_changes:
                is_sample = isinstance(change, SampleChange)
                try:
                    workspace.store.update(
                        samples=[change] if is_sample else [],
                        runs=[] if is_sample else [change],
                        how=HOW_ASSESSMENT,
                    )
                except (CatalogValidationError, RecordConflict) as one:
                    name = change.sample_id if is_sample else change.key.run
                    problems.append(f"the catalog refused {name}: {one}")
            break
    return plan, problems


def _settle_removed(root: Path, removed: list[str], catalog: Any) -> dict[str, str]:
    """Remove the folders of the samples removed, or keep and release them.

    Returns:
        Sample -> what its kept folder holds.
    """
    kept = {}
    for sid in removed:
        if sid in catalog.samples:
            continue  # not removed after all
        if (Path(root) / "samples" / sid).exists() and not _remove_scaffold(root, sid):
            kept[sid] = _held_in(root, sid)
            _release(root, sid)
    return kept


def _copies_in_use(root: Path, sample_id: str) -> bool:
    """Whether ``data/steady`` of the sample still holds copies nrw made (or may)."""
    folder = Path(root) / "samples" / sample_id
    if not folder.exists():
        return False
    from nr_workbench.experiment.apply import STEADY_DIR, read_sources

    try:
        record = read_sources(folder)
    except Exception:  # noqa: BLE001 - an unreadable record is not one to act on
        return True
    steady = folder / "data" / STEADY_DIR
    return any(
        e.location == STEADY_DIR and (steady / name).exists()
        for name, e in record.items()
    )


def _leftovers(root: Path, sample_id: str, lock: dict[str, Any]) -> list[str]:
    """What ``samples/<id>/`` holds that nrw's scaffold did not put there as it is."""
    folder = Path(root) / "samples" / sample_id
    out = []
    for path in sorted(folder.rglob("*")):
        if path.is_dir() and not path.is_symlink():
            continue
        entry = lock.get(path.relative_to(root).as_posix())
        try:
            same = (
                not path.is_symlink()
                and isinstance(entry, dict)
                and entry.get("sha256_at_install")
                == hashlib.sha256(path.read_bytes()).hexdigest()
            )
        except OSError:
            same = False
        if not same:
            out.append(path.relative_to(folder).as_posix())
    return out


def _remove_scaffold(root: Path, sample_id: str) -> bool:
    """Remove ``samples/<id>/`` if it holds only nrw's untouched scaffold; whether it did.

    Its entries in the scaffold lock go with it, under the lock every writer
    of it takes.
    """
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.project.scaffold import (
        load_lock,
        lock_problem,
        write_lock,
        writing_scaffold,
    )

    folder = Path(root) / "samples" / sample_id
    if not folder.is_dir() or folder.is_symlink():
        return False
    lock_path = ProjectLayout(root=Path(root)).scaffold_lock
    try:
        with writing_scaffold(Path(root)):
            if lock_problem(lock_path):
                return False
            lock = load_lock(lock_path)
            if _leftovers(root, sample_id, lock):
                return False
            shutil.rmtree(folder)
            prefix = f"samples/{sample_id}/"
            write_lock(
                lock_path, {k: v for k, v in lock.items() if not k.startswith(prefix)}
            )
    except Exception:  # noqa: BLE001 - the folder is kept, and said to be
        return False
    return True


def _held_in(root: Path, sample_id: str) -> str:
    """What a kept folder holds, briefly: ``results/ (12 files), models/ (3 files)``."""
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.project.scaffold import load_lock

    try:
        lock = load_lock(ProjectLayout(root=Path(root)).scaffold_lock)
    except Exception:  # noqa: BLE001 - every file then counts
        lock = {}
    counts = Counter(
        path.split("/", 1)[0] + ("/" if "/" in path else "")
        for path in _leftovers(root, sample_id, lock)
    )
    return (
        ", ".join(
            f"{name} ({n} file{'s' if n != 1 else ''})" if name.endswith("/") else name
            for name, n in sorted(counts.items())
        )
        or "files nrw did not write"
    )


def _release(root: Path, sample_id: str) -> None:
    """Make a kept folder's ``sample.md`` people's, as ``nrw experiment release``."""
    from nr_workbench.experiment.render import sample_md_relpath
    from nr_workbench.project.scaffold import LockProblemError, forget

    # On a lock problem, apply then says the file is not nrw's to write.
    with contextlib.suppress(LockProblemError):
        forget(Path(root), sample_md_relpath(sample_id))


# ---------------------------------------------------------------------------
# Taking it
# ---------------------------------------------------------------------------


@dataclass
class Taken:
    """What taking an answer changed, or would change.

    Attributes:
        assessment: The answer, held to the rules and merged.
        sync: What writing it into the catalog changes.
        written: Whether anything was written.
        refused: What the catalog refused.
        kept: Removed samples whose folder was kept -> what it holds.
        apply_plan: What apply did, once written.
        apply_report: How it went.
        apply_error: Why apply could not run.
    """

    assessment: Assessment
    sync: SyncPlan
    written: bool = False
    refused: list[str] = field(default_factory=list)
    kept: dict[str, str] = field(default_factory=dict)
    apply_plan: Any = None
    apply_report: Any = None
    apply_error: str = ""

    @property
    def failed(self) -> bool:
        """Whether part of it did not happen."""
        report_failed = self.apply_report is not None and bool(self.apply_report.failed)
        return bool(self.refused or self.apply_error or report_failed)


def _read_answer(path: Path) -> dict[str, Any]:
    try:
        answer = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AnswerError(f"{path} cannot be read as JSON: {exc}") from exc
    if not isinstance(answer, dict):
        raise AnswerError(f"{path} holds no JSON object")
    return answer


def _apply(workspace: Any) -> tuple[Any, Any]:
    """``nrw experiment apply --write``: its plan and its report."""
    from nr_workbench.experiment.apply import apply, plan_apply

    catalog = workspace.store.load()
    snapshot = workspace.observe()
    runs = {k: v.source for k, v in snapshot.runs.items() if v.source is not None}
    statuses = {k: v.status for k, v in snapshot.runs.items()}
    context = workspace.render_context()
    plan = plan_apply(
        workspace.root, catalog, runs, statuses, workspace.source, context
    )
    report = apply(
        workspace.root,
        catalog,
        runs,
        statuses,
        workspace.source,
        context,
        expected_plan_id=plan.plan_id,
        confined=True,
    )
    return plan, report


def take(root: Path, answer_file: Path, *, write: bool = False) -> Taken:
    """Hold an answer to the rules and, with *write*, take it.

    Args:
        root: The project.
        answer_file: The answer the session wrote.
        write: Write the catalog, apply it, and keep the assessment.

    Raises:
        AnswerError: If the answer cannot be read or places nothing, or the
            data source cannot be listed or the catalog read.
    """
    from nr_workbench.experiment.apply import ApplyError
    from nr_workbench.experiment.render import SampleRenderError
    from nr_workbench.experiment.store import CatalogError
    from nr_workbench.experiment.workspace import Workspace
    from nr_workbench.project.scaffold import LockProblemError
    from nr_workbench.provenance.record import format_timestamp, utc_now

    workspace = Workspace(Path(root))
    answer = _read_answer(answer_file)
    try:
        catalog = workspace.store.load()
        rows, reachable = measurements(workspace)
    except CatalogError as exc:
        raise AnswerError(f"The catalog cannot be read: {exc}") from exc
    if not reachable:
        # The measurements to place are the answer's whole scope; without
        # them, samples would be removed for want of their runs.
        raise AnswerError(
            "The data source cannot be listed, so the measurements to place are not "
            "known. `nrw experiment status` says why."
        )
    known = {row["run"] for row in rows}
    previous = load_current(workspace.root)
    check_usable(answer, known, previous=previous)

    people = People.read(workspace.store.directory)
    scientist = {
        key.run: entry.sample_id
        for key, entry in catalog.runs.items()
        if entry.sample_id and people.owns_run(key)
    }
    keep = {
        sid
        for sid, record in catalog.samples.items()
        if people.owns_sample(sid, record)
    }
    released = previous.released if previous is not None else {}
    placed = (
        {seq: sid for seq, (sid, _) in previous.assignment().items()}
        if previous
        else {}
    )
    sticky = placements_to_keep(
        fitted(workspace.root),
        placed,
        scientist,
        {int(seq): set(samples) for seq, samples in released.items()},
    )
    result = validate_answer(
        answer,
        known=known,
        sticky=sticky,
        previous=previous,
        scientist=set(scientist),
        keep=keep,
    )
    result.released = released_after(released, result.moves)
    try:
        result.answer = (
            Path(answer_file).resolve().relative_to(workspace.root).as_posix()
        )
    except ValueError:
        result.answer = str(Path(answer_file).resolve())
    result.measurements = sorted(known)

    if not write:
        return Taken(
            assessment=result,
            sync=plan_sync(workspace.root, catalog, result, rows, people),
        )

    _confine(workspace.root, result)
    sync, refused = _write(workspace, result, rows)
    taken = Taken(assessment=result, sync=sync, written=True, refused=refused)
    taken.kept = _settle_removed(workspace.root, sync.removed, workspace.store.load())
    try:
        taken.apply_plan, taken.apply_report = _apply(workspace)
    except (ApplyError, LockProblemError, SampleRenderError) as exc:
        taken.apply_error = str(exc)
    if sync.removing and not taken.apply_error:
        # Apply has moved their copies aside: they go now.
        after, more = _write(workspace, result, rows)
        taken.refused += [problem for problem in more if problem not in taken.refused]
        sync.removed += after.removed
        sync.removing = after.removing
        taken.kept.update(
            _settle_removed(workspace.root, after.removed, workspace.store.load())
        )
    result.taken_at = format_timestamp(utc_now())
    result.asked_at = asked_at(Path(answer_file)) or result.taken_at
    result.context = [
        path.relative_to(workspace.root).as_posix()
        for path in context_paths(workspace.root)
    ]
    _keep(workspace.root, result)
    _keep_tasks(workspace.root, result)
    _write_text(
        workspace.root / ASSESSMENT_MD,
        render_markdown(result, ipts=workspace.config.ipts or "", rows=rows),
    )
    return taken


def _write_text(path: Path, text: str) -> None:
    from nr_workbench.fsutil import atomic_write_bytes

    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, text.encode("utf-8"))


def _keep(root: Path, assessment: Assessment) -> None:
    text = json.dumps(assessment.to_dict(), indent=1, ensure_ascii=False) + "\n"
    _write_text(current_path(root), text)


#: Each sample's task in the assessment as last taken, as a file a session's
#: brief can be given (``nrw agent brief --task-file``), in ``ASSESSMENT_DIR``.
TASKS_DIR = "tasks"


def task_path(root: Path, sample_id: str) -> Path:
    """The file holding *sample_id*'s task in the assessment as last taken."""
    return Path(root) / ASSESSMENT_DIR / TASKS_DIR / f"{sample_id}.md"


def _keep_tasks(root: Path, assessment: Assessment) -> None:
    folder = Path(root) / ASSESSMENT_DIR / TASKS_DIR
    tasks = {
        s.sample_id: s.fits_to_perform for s in assessment.samples if s.fits_to_perform
    }
    if folder.is_dir():
        for path in folder.glob("*.md"):
            if path.stem not in tasks and path.is_file() and not path.is_symlink():
                path.unlink()
    for sample_id, task in tasks.items():
        _write_text(task_path(root, sample_id), task + "\n")


def _confine(root: Path, assessment: Assessment) -> None:
    """Refuse to take *assessment* into a project with a link where it writes.

    The take runs with the person's rights, after a session that could write
    anything in the project: a link it left where the take writes or removes
    would carry that out of the project. Apply checks what it writes in the
    samples' folders itself (``apply(confined=True)``), and a sample's folder
    that is a link is never removed.

    Raises:
        AnswerError: Naming the link, before anything is written.
    """
    from nr_workbench.experiment.changelog import CHANGES_FILE
    from nr_workbench.experiment.store import CATALOG_FILES
    from nr_workbench.fsutil import ConfinementError, confined
    from nr_workbench.project.layout import ProjectLayout

    root = Path(root)
    layout = ProjectLayout(root=root)
    paths = [
        *(layout.experiment_dir / name for name in (*CATALOG_FILES, CHANGES_FILE)),
        layout.experiment_cache_dir,
        layout.scaffold_lock,
        layout.samples_dir,
        current_path(root),
        root / ASSESSMENT_DIR / TASKS_DIR,
        *(
            task_path(root, s.sample_id)
            for s in assessment.samples
            if s.fits_to_perform
        ),
        root / ASSESSMENT_MD,
    ]
    try:
        for path in paths:
            confined(root, path)
    except ConfinementError as exc:
        raise AnswerError(f"Nothing was taken: {exc}") from exc


#: The time stamp ``nrw experiment brief`` puts in an answer's file name.
_ASKED_RE = re.compile(r"answer-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})Z\.json")


def asked_at(answer_file: Path) -> str:
    """When the session that wrote *answer_file* was briefed, from its name; or ``""``."""
    match = _ASKED_RE.fullmatch(Path(answer_file).name)
    if match is None:
        return ""
    y, mo, d, h, mi, sec = match.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:{sec}Z"


# ---------------------------------------------------------------------------
# ASSESSMENT.md
# ---------------------------------------------------------------------------

#: The assessment for people to read, at the project's root.
ASSESSMENT_MD = "ASSESSMENT.md"


def render_markdown(
    assessment: Assessment, *, ipts: str, rows: list[dict[str, Any]]
) -> str:
    """The assessment as people read it: ``ASSESSMENT.md``.

    Args:
        assessment: The assessment as taken.
        ipts: The experiment's IPTS, for the title; may be empty.
        rows: The experiment's steady measurements, for their states.
    """
    state = {row["run"]: row["state"] for row in rows}
    exp = assessment.experiment
    heading = exp.get("title") or "experiment assessment"
    lines = [
        f"# {ipts}: {heading}" if ipts else f"# {heading}",
        "",
        "> Written by `nrw experiment answer`; it is rewritten at every assessment, "
        "so do not edit it.",
        "> To correct it, add notes or the proposal to `context/`, or change the "
        "samples on the",
        "> Experiment page (`nrw serve`); the next assessment reads them and they win.",
        "",
        f"- Assessed: {assessment.taken_at}, from `{assessment.answer}`",
        f"- Confidence: {assessment.confidence}",
        "",
    ]
    for key, label in (
        ("summary", "Summary"),
        ("science_goal", "Science goal"),
        ("techniques_and_environment", "Techniques and environment"),
    ):
        if exp.get(key):
            lines += [f"## {label}", "", exp[key], ""]
    if assessment.planned:
        lines += ["## Fitting plan", ""]
        if assessment.approach:
            lines += [assessment.approach, ""]
        for n, step in enumerate(assessment.plan, 1):
            lines.append(f"{n}. **{step['sample_id']}**: {step.get('why', '')}")
        if not assessment.plan:
            lines.append(
                "Nothing more to fit for now: the next step is yours (see `context/`)."
            )
        lines.append("")
    lines += ["## Samples", ""]
    for sample in assessment.samples:
        seqs = ", ".join(
            f"{m.sequence_id} ({m.condition or m.type}"
            + (f", {state[m.sequence_id]}" if m.sequence_id in state else "")
            + ")"
            for m in sample.measurements
        )
        lines += [
            f"### {sample.sample_id}: {sample.title}",
            "",
            f"- Measurements: {seqs or 'none yet'}",
            f"- Mounting: {sample.mounting}",
            "",
        ]
        for label, text in (
            ("Description", sample.description),
            ("Measurement conditions", sample.measurement_conditions),
            ("Fits to perform", sample.fits_to_perform),
            ("Why these measurements", sample.rationale),
        ):
            if text:
                lines += [f"**{label}.** {text}", ""]
    if assessment.unassigned:
        lines += ["## Not assigned to a sample", ""]
        for item in assessment.unassigned:
            lines.append(f"- {item['sequence_id']}: {item.get('reason', '')}")
        lines.append("")
    if assessment.open_questions:
        lines += ["## Open questions for the scientist", ""]
        lines += [f"- {q}" for q in assessment.open_questions]
        lines.append("")
    if assessment.problems:
        lines += ["## Checks applied to this assessment", ""]
        lines += [f"- {p}" for p in assessment.problems]
        lines.append("")
    return "\n".join(lines)
