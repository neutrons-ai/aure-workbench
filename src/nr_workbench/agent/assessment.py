"""The brief for an experiment's assessment: a session that plans the fitting.

An assessment says what the experiment is, which measurement belongs to which
sample, what each sample is, what the next fitting session on it does, and in
which order the samples are fitted. It is judgement, so a coding-agent session
makes it, as it makes the fits; the session reads the project for itself and
writes one answer file, and changes nothing else. ``nrw experiment brief
--json`` gives the brief a program that runs sessions (agent-launcher) runs.

What the prompt carries is what the session cannot work out reliably for
itself: the measurements it must place (from the data source, which a
sandboxed session may not reach), the measurements already fitted in each
sample, and the catalog changes people made. The rest -- documents in
``context/``, the samples' notes, fits, reports and ``ESCALATIONS.md`` -- it is
told where to find.

The prompt, the answer's schema and the guidance on each field come from
nr-watcher's assessment call (``nr_watcher/assess.py`` at ``f55a3c7``), which
asked the same question of a model with no tools.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nr_workbench.agent.brief import RESULT_MARK, frame, nrw_command
from nr_workbench.experiment.changelog import HOW_ASSESSMENT

#: Where answers are written, relative to the project.
ASSESSMENT_DIR = Path(".nrw") / "assessment"

#: The experiment's assessment as last applied, in ``ASSESSMENT_DIR``: what an
#: answer revises.
CURRENT_FILE = "current.json"

#: The session's name. Not a sample id, which cannot hold a dot, so it never
#: shares a name -- and the one-at-a-time rule -- with a sample's session.
SESSION_NAME = "experiment.assessment"

#: Turns allowed: enough to read the notes, fits and reports of a large
#: experiment, and far fewer than a fitting session's.
DEFAULT_TURNS = 60

#: How assessments record their catalog changes: as ``nrw experiment answer``
#: takes them, and as nr-watcher wrote them before it. A change made any other
#: way is a person's decision.
ASSESSMENT_HOWS = frozenset({HOW_ASSESSMENT, "nr-watcher assessment"})

#: The answer, as a JSON schema.
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "experiment",
        "samples",
        "unassigned",
        "open_questions",
        "confidence",
        "fit_plan",
        "moves",
    ],
    "properties": {
        "experiment": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "title",
                "summary",
                "science_goal",
                "techniques_and_environment",
            ],
            "properties": {
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "science_goal": {"type": "string"},
                "techniques_and_environment": {"type": "string"},
            },
        },
        "samples": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "sample_id",
                    "title",
                    "description",
                    "mounting",
                    "measurement_conditions",
                    "fits_to_perform",
                    "rationale",
                    "measurements",
                ],
                "properties": {
                    "sample_id": {
                        "type": "string",
                        "pattern": "^[a-z0-9][a-z0-9_-]{0,47}$",
                    },
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "mounting": {
                        "type": "string",
                        "enum": ["unknown", "once", "remounted"],
                    },
                    "measurement_conditions": {"type": "string"},
                    "fits_to_perform": {"type": "string"},
                    "rationale": {"type": "string"},
                    "measurements": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["sequence_id", "type", "condition", "note"],
                            "properties": {
                                "sequence_id": {"type": "integer"},
                                "type": {"type": "string"},
                                "condition": {"type": "string"},
                                "note": {"type": "string"},
                            },
                        },
                    },
                },
            },
        },
        "unassigned": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["sequence_id", "reason"],
                "properties": {
                    "sequence_id": {"type": "integer"},
                    "reason": {"type": "string"},
                },
            },
        },
        "open_questions": {"type": "array", "items": {"type": "string"}},
        "moves": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["sequence_id", "why"],
                "properties": {
                    "sequence_id": {"type": "integer"},
                    "why": {"type": "string"},
                },
            },
        },
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "fit_plan": {
            "type": "object",
            "additionalProperties": False,
            "required": ["approach", "next"],
            "properties": {
                "approach": {"type": "string"},
                "next": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["sample_id", "why"],
                        "properties": {
                            "sample_id": {"type": "string"},
                            "why": {"type": "string"},
                        },
                    },
                },
            },
        },
    },
}

ROLE = """\
You are assessing an experiment on the Liquids Reflectometer (REF_L, beamline \
BL-4B) at the Spallation Neutron Source, unattended, in its nr-workbench \
project. Nobody will answer a question until the scientist is back. You write \
one file, the answer described at the end, and change nothing else: no fit, \
no model, no sample.md, no report, no catalog. Read whatever helps.

Your answer is used in three ways. It is shown to the scientist as the \
experiment's assessment. Each sample you describe becomes a sample in this \
project: its title, description, measurement conditions and fits to perform \
are written into that sample's sample.md, which an unattended fitting agent \
(with nr-workbench's reflectometry skills and refl1d) reads as the \
scientist's instructions before it builds a model and fits the data. And your \
fitting plan decides which sample is fitted next.

Fitting sessions run one at a time, each on one sample, and each takes up to \
an hour or two of the fitting agent's time. A session does what its sample's \
fits to perform says, and nothing else. When it ends the experiment is \
assessed again, with what it found: its fits are part of what you know, and \
you decide what is fitted next. Plan the experiment, not one sample: the \
scientist is mapping how samples behave across conditions, so a first look \
at every sample and condition that matters comes before finishing any one of \
them. Give each session one step, and come back to a sample when results \
elsewhere bear on it.

A first look is not the end of a sample's analysis. Keep at a sample until its \
fit is good -- a reduced chi-squared near 1, residuals without structure, \
parameters inside their ranges and physically sensible -- or until you can say \
what stops it. When a fit is poor, plan another attempt that changes \
something: the stack, the starting values, a constraint, or what fits of other \
samples have established. After a few attempts at one sample without \
progress, work on other samples, and come back with what they teach. The \
fitting stops only when your plan lists no sample.

Write as a careful instrument scientist briefing a colleague:
- Be concrete: the layer stack from the substrate to the ambient side, nominal \
thicknesses, materials, the ambient medium, and which side the beam enters from.
- Separate knowledge from inference. Mark inferences, e.g. "(inferred from the \
run title)", "(from the proposal)", "(assumed)". Never present a guess as a fact.
- The scientist's own words -- documents, notes, sample.md files they wrote, \
decisions they made in the catalog -- override anything you infer. Keep their \
decisions.
- Keep sample ids stable between assessments: reuse previous ids for the same \
physical samples.
- Plain text or simple Markdown lists only: no headings, no tables, no HTML \
comments, and no "|" characters in titles, types or conditions.
"""

ORGANISATION = """\
A measurement is a set of runs at increasing incident angles (usually 3), \
identified by its sequence id (the first run's number). Run titles end in \
'-<sequence id>-<segment>.', added by the instrument; the rest of the title \
is the scientist's description. Direct-beam runs (titles often containing \
'DB') are normalisation runs, not samples. Thin films on solid substrates are \
usually measured in air with the beam entering from the air side; solid/\
liquid interfaces are measured through the substrate (e.g. a Si block) with \
the liquid as the ambient medium.\
"""

#: Where the experiment stands.
NOW = {
    False: (
        "It is being measured now: more measurements may still come, and the team can "
        "still act on what the fits show."
    ),
    True: "It was measured in the past: all of its data is in, and nothing more will come.",
}

#: When there is an assessment to revise.
PARTIAL = (
    "Return only the samples you change, each in full: a sample you leave out is kept "
    "exactly as it is in that file, with its measurements and its fits to perform. Place "
    "every measurement it does not place yet. Always return the fitting plan."
)

FIELD_GUIDE = """\
How to fill the experiment:
- title: one line.
- summary: what the experiment is, its samples and conditions, and where the \
analysis stands, in a few paragraphs (under about 4000 characters). As results \
come in, rewrite it to say what is known now; do not add to it.
- science_goal and techniques_and_environment: a paragraph or two each.

How to fill each sample (these become sections of nr-workbench's sample.md):
- sample_id: short, lower-case, letters/digits/'-'/'_' (e.g. "ag50-cu10-1a").
- title: one line naming the sample.
- description: what the sample is, what it is in and what is expected (e.g. \
"~30 nm ionomer on 20 nm Cu with a Cr adhesion layer, in D2O"), then anything \
that constrains the model: composition, substrate, ambient/solvent, \
environment, nominal thicknesses and SLD-relevant composition.
- mounting: "once" if the sample stayed mounted for all its measurements, \
"remounted" if it was moved/realigned between them, else "unknown".
- measurement_conditions: alignment, flatness/bowing, background, \
normalisation issues, anything about the measurement rather than the sample. \
Leave empty if nothing is known. Never start a line with "- Run <n>:".
- fits_to_perform: the task of the next fitting session on this sample, which \
does this and nothing else. Make it one step of the analysis, and say so (e.g. \
"A first look at the air measurement; the electrolyte measurements come in a \
later session"). Name the measurements it fits (by sequence id) and which to \
co-refine, the starting layer stack (with the values that fits of other \
samples have established, saying which), what to bring back and where to \
stop, and ask for a brief report. A first look fits the measurement(s) that \
say the most with one sensible model and its obvious variant. Keep it under \
about 1500 characters. After a session, write the next step from what it \
found: start from its best model and its values (naming the model), and say \
what to change and why. A sample in the fitting plan gets a session with this \
task, so a task kept word for word runs again as it is: keep it only when \
another attempt at the same step could end differently. Every sample in the \
plan must have a task; leave it empty only for a sample not to be fitted. The \
angle segments of one measurement are always co-refined automatically; do not \
ask for stitching. Never ask for an AuRE first look: the fitting agent cannot \
run AuRE, so ask the session for the first look itself (a sensible stack from \
the description, and its obvious variant). What earlier AuRE looks found is \
still worth building on.
- measurements: every measurement (sequence id) of this sample, with \
type (e.g. "full Q"), condition (one line, e.g. "air", "D2O", "after anneal"), \
and an optional note about that measurement.
- rationale: one or two sentences on why these measurements form this sample.

Put a measurement in "unassigned" only when it is clearly not a sample \
measurement (alignment, test, calibration) or when it cannot be placed at all; \
give the reason. Every measurement listed above must be placed exactly once, \
in one sample or in unassigned. A sample left with no measurement is removed. \
List open questions the scientist could answer to improve the analysis.

Keep each physical sample one sample, its conditions (dry, humidity steps, \
contrasts, states under current) as its measurements: a measurement whose run \
title differs only by its condition belongs with the others. When an earlier \
assessment placed a measurement wrongly, place it where it belongs: one \
listed under "Measurements already fitted" moves only if you also list it in \
moves, with why; without that it stays where it was fitted. moves is empty \
otherwise. What was found about a measurement where it was before follows it: \
the next task of the sample it moves to can start from it.

When the scientist reorganized samples themselves -- made a sample, or moved \
runs into it ("Decisions people made") -- take it as the plan of the \
experiment now: keep their samples and placements, write what they left empty \
(the description and fits_to_perform of a sample they made), and \
plan from there.

The fitting plan (fit_plan):
- next: the next fitting sessions, most valuable first, each naming a sample \
(sample_id) and why it comes now. Only the first starts now; the experiment \
is assessed again when it ends, with its results. Only samples listed here are \
fitted, and each appears at most once. A sample listed here gets a session \
even when it has had some already: list it again for as long as its fit can \
be improved. Order them:
  1. as the scientist asked: their notes about order win;
  2. wide before deep: a first look at every sample and condition that \
matters before any of them is refined; a sample that has just had a session \
goes behind samples not looked at yet;
  3. what constrains the most first: reference states (dry or air, a single \
contrast) that pin layers shared with other measurements, not whatever was \
measured last;
  4. with what the fits found: when a fit has established a layer, put its \
values in the tasks of the samples that share it, and come back to a sample \
when results elsewhere change what its fit should be;
  5. while the experiment is being measured, a quick first look at the \
measurement that just finished is often the most useful step, since the team \
can still act on it;
  6. when the scientist's context changed, plan again the samples it bears \
on, with tasks that use what they said.
  A sample whose fits to perform the scientist edited is a request: plan it \
next unless they say otherwise. An empty list stops the fitting until the \
scientist adds to context/: leave it empty only when every sample's fits are \
good, or when what is left needs something only the scientist can give. Say \
which in the approach, and ask for it in open_questions.
- approach: a short paragraph for the scientist: how the analysis maps the \
science (which samples and conditions are compared, and why in this order), \
what has been learned so far, and what the next steps add.
"""


def measurements(
    workspace: Any, snapshot: Any = None
) -> tuple[list[dict[str, Any]], bool]:
    """The steady measurements the data source, the catalog or a sample knows.

    Args:
        workspace: The project's :class:`~nr_workbench.experiment.workspace.Workspace`.
        snapshot: What ``workspace.observe()`` returned, if it was called
            already; else it is called.

    Returns:
        ``(rows, reachable)``: one row per measurement, as ``nrw experiment
        status --json`` gives it, and whether the source could be listed.
    """
    from nr_workbench.experiment.held import HeaderCache, held_runs
    from nr_workbench.experiment.model import STEADY
    from nr_workbench.experiment.views import run_rows

    snapshot = snapshot if snapshot is not None else workspace.observe()
    catalog = workspace.store.load()
    rows = run_rows(
        snapshot.runs, catalog, held_runs(workspace.root, headers=HeaderCache())
    )
    return [row for row in rows if row["kind"] == STEADY], snapshot.inventory.reachable


def _table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| sequence id | segments | angles (deg) | title | state | sample |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        segments = f"{len(row['segments'])}/{row['n_segments'] or '?'}"
        angles = ", ".join("?" if t is None else f"{t:g}" for t in row["thetas"]) or "?"
        sample = row["sample"] or ", ".join(row["held_by"]) or "-"
        title = (row["title"] or "").replace("|", "/")
        lines.append(
            f"| {row['run']} | {segments} | {angles} | {title} | {row['state']} | {sample} |"
        )
    return "\n".join(lines)


def fitted(root: Path) -> dict[str, list[int]]:
    """The measurements each sample's recorded fits used from its own data.

    Read from each fit's ``inputs.json``. A file a fit took from another
    sample's folder does not count: a comparison fit that reads a neighbour's
    measurement has not fitted that measurement in this sample.

    Args:
        root: The project.

    Returns:
        Sample to sequence ids, for samples with at least one.
    """
    from nr_workbench.instrument.reduced import parse_combined_name, parse_segment_name
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.project.scan import SLICE_RE
    from nr_workbench.provenance.index import FitIndex
    from nr_workbench.provenance.lookup import fit_dir
    from nr_workbench.provenance.record import FitDirectory

    layout = ProjectLayout(Path(root))
    found: dict[str, set[int]] = {}
    for entry in FitIndex(layout.index_file).fits():
        sample = entry.get("sample")
        directory = fit_dir(layout, entry)
        if not sample or directory is None or not directory.is_dir():
            continue
        try:
            inputs = FitDirectory(directory).read_inputs()
        except (OSError, ValueError):
            continue
        for item in inputs:
            path = Path(str(item.get("path", "")))
            if _borrowed(path, sample):
                continue
            name = path.name
            combined = parse_combined_name(name)
            segment = parse_segment_name(name)
            slice_match = SLICE_RE.match(name)
            if combined is not None:
                run = combined
            elif segment is not None:
                run = segment.run
            elif slice_match:
                run = int(slice_match.group("run"))
            else:
                continue
            found.setdefault(sample, set()).add(run)
    return {sample: sorted(runs) for sample, runs in sorted(found.items())}


def _borrowed(path: Path, sample: str) -> bool:
    """Whether a fit input lies in another sample's folder (``samples/<other>/...``).

    An input whose path names no sample folder counts as the sample's own, so
    that a path written some other way never makes finished work look undone.
    """
    parts = path.parts
    for i in range(len(parts) - 2, -1, -1):
        if parts[i] == "samples":
            return parts[i + 1] != sample
    return False


def decisions(directory: Path) -> dict[str, dict[str, Any]]:
    """The catalog fields people set, with the value each holds now.

    A field counts when the last change to it was not an assessment's
    (:data:`ASSESSMENT_HOWS`); a record deleted since is left out.

    Args:
        directory: The catalog's directory, ``experiment/``.

    Returns:
        Record name (``samples/<id>``, ``runs/<run>-<kind>``) to field to value.
    """
    return authorship(directory)[0]


def authorship(directory: Path) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Who wrote the catalog, as ``experiment/changes.jsonl`` tells it.

    Args:
        directory: The catalog's directory, ``experiment/``.

    Returns:
        ``(decided, made)``: what :func:`decisions` returns, and the records
        an assessment made, as last made.
    """
    from nr_workbench.experiment import changelog

    lines, _ = changelog.read(directory)
    last: dict[tuple[str, str], tuple[str, Any]] = {}
    made: set[str] = set()
    for line in lines:
        record = line["record"]
        how = str(line.get("how", ""))
        rev = line.get("rev") or {}
        if rev.get("now") == 0:
            # Deleted: what was set in it went with it.
            last = {key: value for key, value in last.items() if key[0] != record}
            made.discard(record)
            continue
        if rev.get("was") == 0:
            if how in ASSESSMENT_HOWS:
                made.add(record)
            else:
                made.discard(record)
        for name, change in (line.get("fields") or {}).items():
            now = change.get("now") if isinstance(change, dict) else None
            last[(record, name)] = (how, now)
    decided: dict[str, dict[str, Any]] = {}
    for (record, name), (how, now) in sorted(last.items()):
        if how in ASSESSMENT_HOWS:
            continue
        decided.setdefault(record, {})[name] = now
    return decided, made


def context_paths(root: Path) -> list[Path]:
    """The documents in ``context/``, hidden files aside, in name order."""
    folder = Path(root) / "context"
    if not folder.is_dir():
        return []
    return sorted(
        path
        for path in folder.rglob("*")
        if path.is_file() and not path.name.startswith(".")
    )


def _context_files(root: Path) -> list[str]:
    return [
        f"{path.relative_to(root).as_posix()} ({path.stat().st_size} bytes)"
        for path in context_paths(root)
    ]


def compose(workspace: Any, *, answer: str, finished: bool = False) -> str:
    """The prompt of an assessment of *workspace*'s experiment.

    Args:
        workspace: The project's :class:`~nr_workbench.experiment.workspace.Workspace`.
        answer: Where the session writes its answer, relative to the project.
        finished: Whether all of the experiment's data is in.

    Returns:
        The prompt.

    Raises:
        SessionError: The data source cannot be listed, so the measurements to
            place are not known; or the catalog cannot be read.
    """
    from nr_workbench.agent.session import SessionError
    from nr_workbench.experiment.store import CatalogError

    root = workspace.root
    try:
        rows, reachable = measurements(workspace)
    except CatalogError as exc:
        raise SessionError(f"The catalog cannot be read: {exc}") from exc
    if not reachable:
        raise SessionError(
            "The data source cannot be listed, so the measurements to place are not "
            "known. `nrw experiment status` says why."
        )
    ipts = workspace.config.ipts or "(no IPTS in nrw.toml)"
    current = ASSESSMENT_DIR / CURRENT_FILE

    parts = [
        f"# Assessing experiment {ipts} on REF_L",
        "",
        ROLE,
        "## How REF_L measurements are organised",
        ORGANISATION,
        "",
        "## Measurements so far",
        "From the data source, the catalog and the samples' data folders; the sample "
        "column is where the catalog or a sample's folder has it now.",
        "",
        _table(rows) if rows else "(none yet)",
        "",
    ]
    unusual = [row for row in rows if row["state"] != "complete" and row["reason"]]
    if unusual:
        parts += ["Why some are not marked complete:", ""]
        parts += [f"- {row['run']}: {row['state']}: {row['reason']}" for row in unusual]
        parts.append("")
    parts += [
        "## This experiment now",
        NOW[finished],
        "",
    ]

    done = fitted(root)
    if done:
        parts += [
            "## Measurements already fitted (they stay in these samples unless you list "
            "them in moves)",
            "",
        ]
        parts += [
            f"- {sample}: {', '.join(map(str, seqs))}" for sample, seqs in done.items()
        ]
        parts.append("")

    made = decisions(workspace.store.directory)
    if made:
        parts += [
            "## Decisions people made in the catalog (keep them)",
            "",
            "Each record shows only the fields a person set, with their value now. The "
            "others, and any they left empty, are written from your answer.",
            "",
            "```json",
            json.dumps(made, indent=1, default=str),
            "```",
            "",
        ]

    context = _context_files(root)
    parts += ["## Where to look", ""]
    if context:
        parts += [
            "Documents the scientist provided, in context/ (notes.md first: it is short "
            "and their latest word; read a .docx's text from its word/document.xml):",
            "",
            *[f"- {name}" for name in context],
            "",
        ]
    else:
        parts += ["Documents the scientist provided: none yet (context/ is empty).", ""]
    parts += [
        "- `samples/<id>/sample.md`: each sample's notes. One the catalog does not "
        "manage, or one released, is the scientist's own: what it says stands.",
        "- `nrw experiment status --json`: the catalog's samples and runs.",
        "- `experiment/changes.jsonl`: who changed the catalog, when and how.",
        "- `nrw ls`, `nrw ls --sample <id>`: every fit, newest first, with what changed "
        "between them; `nrw whence <fit-id>` and `nrw assess <fit-id>` for one fit.",
        "- `samples/<id>/reports/*-technical.md`: what each session concluded.",
        "- `ESCALATIONS.md`: what sessions could not decide.",
        "",
    ]

    if (root / current).is_file():
        parts += [
            "## Your previous assessment",
            f"`{current.as_posix()}` is the assessment as last applied. Read it first, "
            "and what has happened since it was made (fits, reports, context/, catalog "
            "changes). Revise it with the new information; keep what is still right, "
            "keep the sample ids.",
            PARTIAL,
            "",
        ]
    else:
        parts += [
            "## Your previous assessment",
            "There is none: return every sample, each with the task of its next session, "
            "and a fitting plan.",
            "",
        ]

    parts += [
        "## What to return",
        "",
        f"Write one file, `{answer}`: a JSON object matching this schema, and nothing "
        "else in it.",
        "",
        "```json",
        json.dumps(SCHEMA, indent=1),
        "```",
        "",
        FIELD_GUIDE,
    ]
    return "\n".join(parts)


def answer_command(root: Path) -> list[str]:
    """The command line that takes a session's answer for the experiment in *root*.

    :data:`~nr_workbench.agent.brief.RESULT_MARK` stands for the answer file.
    """
    return [
        nrw_command(),
        "experiment",
        "answer",
        RESULT_MARK,
        "--root",
        str(root),
        "--write",
    ]


def brief(root: Path, *, finished: bool = False) -> dict[str, Any]:
    """The brief for a session that assesses the experiment in *root*.

    Args:
        root: The project.
        finished: Whether all of the experiment's data is in.

    Returns:
        The brief, as JSON-ready data: its result is the one answer file,
        taken with :func:`answer_command`.

    Raises:
        SessionError: As :func:`compose` does.
    """
    from nr_workbench.experiment.workspace import Workspace
    from nr_workbench.provenance.record import utc_now

    workspace = Workspace(Path(root))
    answer = (ASSESSMENT_DIR / f"answer-{utc_now():%Y%m%d-%H%M%SZ}.json").as_posix()
    ipts = workspace.config.ipts or "this experiment"
    return frame(
        workspace.root,
        name=SESSION_NAME,
        task=(
            f"Assess {ipts}: place every measurement in a sample, describe each "
            f"sample, and plan the next fitting sessions. Write the answer to {answer}."
        ),
        prompt=compose(workspace, answer=answer, finished=finished),
        turns=DEFAULT_TURNS,
        result={"written": [answer], "what": f"assessment answer {answer}"},
        take=answer_command(workspace.root),
    )
