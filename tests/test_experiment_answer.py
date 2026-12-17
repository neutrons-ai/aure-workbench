"""`nrw experiment answer`: taking what an assessment session wrote.

The rules come from nr-watcher, whose tests of them moved here: the answer is
held to the catalog's rules, merged with the assessment as last taken, written
into the catalog with people's edits winning, and applied.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from nr_workbench.agent import answer as answer_module
from nr_workbench.agent.answer import (
    EXPERIMENT_CHARS,
    AnswerError,
    Assessment,
    Measurement,
    SampleAssessment,
    check_usable,
    keep_placements,
    placements_to_keep,
    released_after,
    repair_line,
    repair_prose,
    shortened,
    validate_answer,
)
from nr_workbench.cli import main
from nr_workbench.experiment.changelog import HOW_ASSESSMENT, HOW_PAGE

from .experiment_fixtures import write_autoreduced

KNOWN = {235251, 235253, 235268}

ANSWER = {
    "experiment": {
        "title": "Cu and Ag/Cu films",
        "summary": "s",
        "science_goal": "g",
        "techniques_and_environment": "t",
    },
    "samples": [
        {
            "sample_id": "cu75",
            "title": "Cu | 75 nm",
            "description": "## Heading\nCu film, ~75 nm (inferred from the run title).\n"
            "| Run | x |\n|---|---|\n| 1 | 2 |",
            "mounting": "once",
            "measurement_conditions": "- Run 235253: realigned",
            "fits_to_perform": "Fit 235253.\n```\nunclosed",
            "rationale": "title",
            "measurements": [
                {
                    "sequence_id": 235253,
                    "type": "full Q",
                    "condition": "air | dry",
                    "note": "",
                },
                {"sequence_id": 999, "type": "full Q", "condition": "x", "note": ""},
            ],
        },
        {
            "sample_id": "agcu",
            "title": "Ag/Cu",
            "description": "Ag 50 nm / Cu 10 nm.",
            "mounting": "unknown",
            "measurement_conditions": "",
            "fits_to_perform": "Fit it.",
            "rationale": "",
            "measurements": [
                {
                    "sequence_id": 235253,
                    "type": "full Q",
                    "condition": "air",
                    "note": "",
                }
            ],
        },
    ],
    "unassigned": [{"sequence_id": 235251, "reason": "test run"}],
    "open_questions": ["What is the substrate?"],
    "confidence": "medium",
}


def _answer(**changes) -> dict:
    answer = json.loads(json.dumps(ANSWER))
    answer.update(changes)
    return answer


def _agcu(*seqs: int) -> list[dict]:
    return [
        {"sequence_id": s, "type": "full Q", "condition": "air", "note": ""}
        for s in seqs
    ]


# ---------------------------------------------------------------------------
# Holding the answer to the rules


def test_the_answer_is_held_to_nrws_rules() -> None:
    from nr_workbench.experiment.model import clean_line, clean_prose

    result = validate_answer(_answer(), known=KNOWN, sticky={})
    cu = result.sample("cu75")
    assert cu is not None
    assert "|" not in cu.title
    for text in (cu.description, cu.fits_to_perform, cu.measurement_conditions):
        clean_prose("x", text)  # raises if a rule is broken
    assert "**Heading**" in cu.description
    assert "- Note on run 235253:" in cu.measurement_conditions
    assert [m.sequence_id for m in cu.measurements] == [235253]
    clean_line("c", cu.measurements[0].condition)
    # 235253 is claimed twice: the first sample keeps it.
    assert any("235253 was placed in cu75 and agcu" in p for p in result.problems)
    # 235268 was never mentioned nor placed: it stays unplaced.
    assignment = result.assignment()
    assert 235268 not in assignment and 999 not in assignment
    assert "235268 was not mentioned and was never placed; left unplaced" in (
        result.problems
    )
    assert result.unassigned == [{"sequence_id": 235251, "reason": "test run"}]


def test_sticky_assignments_win() -> None:
    result = validate_answer(_answer(), known=KNOWN, sticky={235253: "agcu"})
    assert result.assignment()[235253][0] == "agcu"


def test_round_trip() -> None:
    result = validate_answer(_answer(), known=KNOWN, sticky={})
    again = Assessment.from_dict(json.loads(json.dumps(result.to_dict())))
    assert again == result


def _previous() -> Assessment:
    # agcu, left with no measurement, is kept as a sample a person made.
    return validate_answer(_answer(), known=KNOWN, sticky={}, keep={"agcu"})


def test_an_answer_that_places_nothing_is_refused() -> None:
    empty = _answer(samples=[], unassigned=[])
    empty["experiment"]["summary"] = "The measurements were not delivered."
    with pytest.raises(AnswerError, match="places none of the 3 measurements"):
        check_usable(empty, KNOWN, previous=None)
    with pytest.raises(AnswerError, match="were not delivered"):
        check_usable(empty, KNOWN, previous=_previous())


def test_left_out_measurements_stay_where_they_were() -> None:
    previous = Assessment(
        samples=[
            SampleAssessment(
                "cu75",
                description="Cu film.",
                measurements=[
                    Measurement(235253),
                    Measurement(235268, condition="air"),
                ],
            )
        ],
        unassigned=[{"sequence_id": 235251, "reason": "test run"}],
    )
    answer = _answer(unassigned=[])
    answer["samples"] = [answer["samples"][0]]
    answer["samples"][0]["measurements"] = answer["samples"][0]["measurements"][:1]
    result = validate_answer(answer, known=KNOWN, sticky={}, previous=previous)
    assert result.assignment()[235268] == ("cu75", Measurement(235268, condition="air"))
    # 235251 was left out too; it was unassigned before and stays so.
    assert [u["sequence_id"] for u in result.unassigned] == [235251]
    assert any("235268 was not mentioned; kept in cu75" in p for p in result.problems)


def test_a_fitted_sample_the_answer_left_out_keeps_its_description() -> None:
    previous = validate_answer(_answer(), known=KNOWN, sticky={})
    answer = _answer()
    answer["samples"] = [answer["samples"][1]]  # cu75 left out; agcu claims 235253
    result = validate_answer(
        answer, known=KNOWN, sticky={235253: "cu75"}, previous=previous
    )
    cu75 = result.sample("cu75")
    assert cu75 is not None and not cu75.placeholder
    assert cu75.description == previous.sample("cu75").description
    assert cu75.fits_to_perform == previous.sample("cu75").fits_to_perform
    assert [m.sequence_id for m in cu75.measurements] == [235253]
    assert cu75.measurements[0].condition == "air"  # as the answer described it


def test_a_sample_known_by_its_id_alone_is_a_placeholder() -> None:
    result = validate_answer(_answer(), known=KNOWN, sticky={235268: "mine"})
    mine = result.sample("mine")
    assert mine is not None and mine.placeholder and not mine.description
    again = Assessment.from_dict(json.loads(json.dumps(result.to_dict())))
    assert again.sample("mine").placeholder


def test_the_fitting_plan_is_held_to_the_samples() -> None:
    answer = _answer()
    answer["samples"][1]["sample_id"] = "Ag/Cu film"  # becomes ag-cu-film
    answer["samples"][1]["measurements"] = _agcu(235268)
    answer["fit_plan"] = {
        "approach": "The Cu film first: it pins the layer both samples share.",
        "next": [
            {"sample_id": "Ag/Cu film", "why": "after the Cu"},
            {"sample_id": "nope", "why": "?"},
            {"sample_id": "CU75", "why": "then | this one"},
            {"sample_id": "cu75", "why": "again"},
        ],
    }
    result = validate_answer(answer, known=KNOWN, sticky={})
    assert result.planned
    assert result.plan == [
        {"sample_id": "ag-cu-film", "why": "after the Cu"},
        {"sample_id": "cu75", "why": "then / this one"},
    ]
    assert any("names 'nope', which is not a sample" in p for p in result.problems)
    assert any("names cu75 twice" in p for p in result.problems)


def test_an_answer_without_a_plan_plans_nothing() -> None:
    result = validate_answer(_answer(), known=KNOWN, sticky={})
    assert (result.planned, result.plan) == (False, [])
    text = answer_module.render_markdown(result, ipts="IPTS-1", rows=[])
    assert "## Fitting plan" not in text
    result.planned = True  # a plan that lists nothing
    text = answer_module.render_markdown(result, ipts="IPTS-1", rows=[])
    assert "Nothing more to fit for now" in text


def test_an_answer_returns_only_the_samples_it_changes() -> None:
    previous = _previous()
    previous.planned = True
    answer = _answer(unassigned=[])
    changed = answer["samples"][1]  # agcu, which has no measurement left
    changed["fits_to_perform"] = "Now co-refine with cu75."
    changed["measurements"] = []
    answer["samples"] = [changed]
    answer["fit_plan"] = {"approach": "a", "next": [{"sample_id": "agcu", "why": "w"}]}
    with pytest.raises(AnswerError):
        check_usable(
            answer, KNOWN, previous=None
        )  # nothing to revise: it places nothing
    check_usable(answer, KNOWN, previous=previous)

    result = validate_answer(
        answer, known=KNOWN, sticky={235253: "cu75"}, previous=previous, keep={"agcu"}
    )

    assert result.sample("agcu").fits_to_perform == "Now co-refine with cu75."
    for sample in previous.samples:
        if sample.sample_id != "agcu":
            assert result.sample(sample.sample_id) == sample  # word for word
    others = [s.sample_id for s in previous.samples if s.sample_id != "agcu"]
    assert f"not in this answer, so kept as they were: {', '.join(others)}" in (
        result.problems
    )
    assert not any("kept in" in p for p in result.problems)  # no line per measurement
    assert [s.sample_id for s in result.samples] == [
        s.sample_id for s in previous.samples
    ]
    assert result.plan == [{"sample_id": "agcu", "why": "w"}]


def test_text_is_cut_only_when_it_runs_away() -> None:
    """Summaries grow as an analysis goes on: one reached 4,611 characters."""
    answer = _answer()
    summary = "The ionomer swells under current and does not recover. " * 84
    answer["experiment"]["summary"] = summary
    answer["experiment"]["science_goal"] = (
        "Measure the swelling at each current. " * 600
    )
    answer["open_questions"] = ["Was 234517 " + "re-reduced " * 60 + "by hand?"]
    result = validate_answer(answer, known=KNOWN, sticky={})
    assert result.experiment["summary"] == summary.strip()
    assert result.open_questions[0].endswith("by hand?")
    goal = result.experiment["science_goal"]
    assert len(goal) <= EXPERIMENT_CHARS
    assert goal.endswith("at each current. [...]")
    assert any(
        p.startswith("the experiment's science_goal was ")
        and p.endswith(f"cut to {EXPERIMENT_CHARS}")
        for p in result.problems
    )


def test_a_cut_falls_after_a_sentence_or_else_a_word() -> None:
    assert shortened("short", 10) == "short"
    assert (
        shortened("First sentence. Second part goes on", 26) == "First sentence. [...]"
    )
    assert shortened("alpha beta gamma delta", 15) == "alpha [...]"
    assert shortened("x" * 30, 12) == "xxxxxx [...]"  # no word to cut after
    assert repair_line("word " * 100, 23) == "word word word [...]"
    assert len(repair_prose("A sentence. " * 3000)) <= 20_000


def test_unusual_line_breaks_are_evened_out() -> None:
    # Built with chr(): an editor offering to remove "unusual line terminators"
    # deletes them from a source file.
    line, paragraph = chr(0x2028), chr(0x2029)
    assert repair_line(f"a{line}b{paragraph}c") == "a b c"
    assert repair_prose(f"a{line}b") == "a\nb"


# ---------------------------------------------------------------------------
# Where a measurement stays


def test_a_measurement_fitted_in_one_sample_stays_there() -> None:
    fitted = {"ag50-cu10-1c": [235268, 235274], "ag50-cu50-1b": [235265]}
    keep = placements_to_keep(fitted, {235268: "ag50-cu50-1b"}, {})
    assert keep == {
        235268: "ag50-cu10-1c",
        235274: "ag50-cu10-1c",
        235265: "ag50-cu50-1b",
    }


def test_fitted_in_two_samples_it_stays_where_it_is() -> None:
    fitted = {"a": [1], "b": [1]}
    assert placements_to_keep(fitted, {1: "a"}, {}) == {1: "a"}
    assert placements_to_keep(fitted, {1: "b"}, {}) == {1: "b"}
    assert placements_to_keep(fitted, {1: "c"}, {}) == {}  # the answer decides


def test_a_persons_placement_wins() -> None:
    assert placements_to_keep({"a": [1]}, {1: "a"}, {1: "z"}) == {1: "z"}


def test_a_misplaced_measurement_moves_back_with_its_details() -> None:
    current = Assessment(
        samples=[
            SampleAssessment("ag50-cu10-1c", measurements=[Measurement(235274)]),
            SampleAssessment(
                "ag50-cu50-1b",
                measurements=[
                    Measurement(235265),
                    Measurement(235268, condition="air"),
                ],
            ),
        ]
    )
    known = {235265, 235268, 235274}
    moved = keep_placements(current, {235268: "ag50-cu10-1c"}, known=known)
    assert moved == [
        "235268 kept in ag50-cu10-1c (fitted there, or placed there by a person)"
    ]
    where = {seq: sid for seq, (sid, _) in current.assignment().items()}
    assert where == {
        235268: "ag50-cu10-1c",
        235274: "ag50-cu10-1c",
        235265: "ag50-cu50-1b",
    }
    assert current.assignment()[235268][1].condition == "air"
    assert keep_placements(current, {235268: "ag50-cu10-1c"}, known={235268}) == []


def test_a_fitted_measurement_moves_when_the_answer_says_why() -> None:
    answer = _answer()
    answer["samples"][0]["measurements"] = []  # 235253 leaves cu75 ...
    answer["samples"][1]["measurements"] = _agcu(235253)  # ... for agcu
    answer["moves"] = [{"sequence_id": 235253, "why": "Its title is the Ag/Cu film's."}]
    result = validate_answer(answer, known=KNOWN, sticky={235253: "cu75"})
    assert result.assignment()[235253][0] == "agcu"
    assert result.moves == [
        {
            "sequence_id": 235253,
            "from": "cu75",
            "to": "agcu",
            "why": "Its title is the Ag/Cu film's.",
        }
    ]
    assert (
        "235253 moved from cu75, where it was fitted, to agcu: "
        "Its title is the Ag/Cu film's." in result.problems
    )
    # cu75 has no measurement left, so it goes.
    assert result.sample("cu75") is None
    assert "no measurement left in cu75, so removed" in result.problems


def test_without_a_reason_a_fitted_measurement_stays() -> None:
    answer = _answer()
    answer["samples"][0]["measurements"] = []
    answer["samples"][1]["measurements"] = _agcu(235253)
    result = validate_answer(answer, known=KNOWN, sticky={235253: "cu75"})
    assert result.assignment()[235253][0] == "cu75"
    assert result.moves == []
    assert any("235253 kept in cu75" in p for p in result.problems)


def test_no_move_takes_a_measurement_from_where_a_person_put_it() -> None:
    answer = _answer()
    answer["samples"][0]["measurements"] = []
    answer["samples"][1]["measurements"] = _agcu(235253)
    answer["moves"] = [{"sequence_id": 235253, "why": "It looks like Ag/Cu."}]
    result = validate_answer(
        answer, known=KNOWN, sticky={235253: "cu75"}, scientist={235253}, keep={"cu75"}
    )
    assert result.assignment()[235253][0] == "cu75"
    assert result.moves == []


def test_a_sample_left_with_no_measurement_is_removed_unless_it_is_peoples() -> None:
    # In ANSWER, agcu claims 235253 after cu75 has: nothing is left in it.
    result = validate_answer(_answer(), known=KNOWN, sticky={})
    assert result.sample("agcu") is None
    assert "no measurement left in agcu, so removed" in result.problems
    kept = validate_answer(_answer(), known=KNOWN, sticky={}, keep={"agcu"})
    assert kept.sample("agcu") is not None and not kept.sample("agcu").measurements


def test_a_planned_sample_known_by_its_id_alone_gets_a_task() -> None:
    answer = _answer(
        fit_plan={"approach": "a", "next": [{"sample_id": "mine", "why": "a person's"}]}
    )
    result = validate_answer(answer, known=KNOWN, sticky={235268: "mine"})
    mine = result.sample("mine")
    assert mine.placeholder
    assert mine.fits_to_perform.startswith("Planned next because: a person's. ")
    assert "Fit measurement(s) 235268" in mine.fits_to_perform


def test_a_moved_measurement_is_not_pulled_back_by_its_old_fits() -> None:
    fitted = {"cu75": [235253]}
    assert placements_to_keep(fitted, {235253: "agcu"}, {}) == {235253: "cu75"}
    released = {235253: {"cu75"}}
    assert placements_to_keep(fitted, {235253: "agcu"}, {}, released) == {}
    # Fitted where it went, it stays there.
    fitted["agcu"] = [235253]
    assert placements_to_keep(fitted, {235253: "agcu"}, {}, released) == {
        235253: "agcu"
    }


def test_a_move_is_remembered_and_forgotten_when_it_moves_back() -> None:
    moved = released_after({}, [{"sequence_id": 1, "from": "a", "to": "b", "why": "w"}])
    assert moved == {"1": ["a"]}
    back = released_after(
        moved, [{"sequence_id": 1, "from": "b", "to": "a", "why": "w"}]
    )
    assert back == {"1": ["b"]}


# ---------------------------------------------------------------------------
# Taking it, in a project

RUNS = (234277, 234280, 234283)


@pytest.fixture
def expt(project: Path, tmp_path: Path) -> Path:
    """The scaffolded project, watching a folder of three runs; 234283 has one
    of its three planned segments so far."""
    folder = tmp_path / "facility" / "new_reduction"
    for run in (234277, 234280):
        write_autoreduced(folder, run, [1, 2, 3], planned=3, mtime=time.time() - 3600)
    write_autoreduced(folder, 234283, [1], planned=3, mtime=time.time() - 3600)
    with (project / "nrw.toml").open("a", encoding="utf-8") as handle:
        handle.write(f'\n[experiment.source]\nlocation = "{folder}"\n')
    return project


def _sample(sid: str, *seqs: int, **fields) -> dict:
    return {
        "sample_id": sid,
        "title": fields.get("title", sid.upper()),
        "description": fields.get("description", f"The {sid} film."),
        "mounting": fields.get("mounting", "once"),
        "measurement_conditions": fields.get("measurement_conditions", ""),
        "fits_to_perform": fields.get("fits_to_perform", f"Fit {sid}."),
        "rationale": "",
        "measurements": [
            {"sequence_id": s, "type": "full Q", "condition": "air", "note": ""}
            for s in seqs
        ],
    }


def _write_answer(root: Path, *samples: dict, unassigned=(), plan=None) -> Path:
    answer = {
        "experiment": {
            "title": "Films",
            "summary": "s",
            "science_goal": "g",
            "techniques_and_environment": "t",
        },
        "samples": list(samples),
        "unassigned": [{"sequence_id": s, "reason": "r"} for s in unassigned],
        "open_questions": [],
        "confidence": "medium",
        "fit_plan": plan or {"approach": "a", "next": []},
        "moves": [],
    }
    folder = root / ".nrw" / "assessment"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"answer-{len(list(folder.glob('answer-*')))}.json"
    path.write_text(json.dumps(answer), encoding="utf-8")
    return path


def _take(root: Path, path: Path, *, write: bool = True, code: int = 0) -> str:
    args = ["experiment", "answer", str(path), "--root", str(root)]
    result = CliRunner().invoke(main, args + (["--write"] if write else []))
    assert result.exit_code == code, result.output
    return result.output


def _awaiting(monkeypatch: pytest.MonkeyPatch, run: int) -> None:
    """*run* as a feed announces it before its files may be copied: the take
    leaves it unassigned, so nothing of it is copied into a sample."""
    real = answer_module.measurements

    def rows(workspace, *args, **kwargs):
        found, reachable = real(workspace, *args, **kwargs)
        return [
            {**row, "state": "awaiting", "complete": False}
            if row["run"] == run
            else row
            for row in found
        ], reachable

    monkeypatch.setattr(answer_module, "measurements", rows)


def _catalog(root: Path):
    from nr_workbench.experiment.workspace import Workspace

    return Workspace(root).store.load()


def _edit(root: Path, sid: str, **changes) -> None:
    from nr_workbench.experiment.model import SampleChange
    from nr_workbench.experiment.workspace import Workspace

    store = Workspace(root).store
    current = store.load().samples.get(sid)
    store.update(
        samples=[SampleChange(sid, current.rev if current else 0, changes)],
        how=HOW_PAGE,
    )


def test_without_write_it_says_what_it_would_change_and_writes_nothing(
    expt: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "facility" / "new_reduction"
    write_autoreduced(folder, 234290, [1], mtime=time.time() - 3600)
    _awaiting(monkeypatch, 234290)
    path = _write_answer(expt, _sample("cu", *RUNS, 234290))

    output = _take(expt, path, write=False)

    assert "+ cu: new (234277, 234280, 234283, 234290)" in output
    assert "234277 -> cu" in output and "234283 -> cu" in output
    assert "234290: assigned once its files may be copied" in output
    assert "Nothing was written" in output
    assert not _catalog(expt).samples
    assert not answer_module.current_path(expt).exists()
    assert not (expt / "ASSESSMENT.md").exists()


def test_with_write_it_is_written_applied_and_kept(expt: Path) -> None:
    from nr_workbench.experiment import changelog
    from nr_workbench.experiment.model import RunKey

    path = _write_answer(
        expt,
        _sample("cu", *RUNS),
        plan={"approach": "a", "next": [{"sample_id": "cu", "why": "first"}]},
    )

    _take(expt, path)

    catalog = _catalog(expt)
    assert catalog.samples["cu"].description == "The cu film."
    # 234283 has one segment of three: what is there is used.
    assert {catalog.runs[RunKey(run)].sample_id for run in RUNS} == {"cu"}
    lines, _ = changelog.read(expt / "experiment")
    assert lines and {line["how"] for line in lines} == {HOW_ASSESSMENT}
    assert "Fit cu." in (expt / "samples" / "cu" / "sample.md").read_text()
    assert list((expt / "samples" / "cu" / "data" / "steady").glob("*234277*"))
    kept = json.loads(answer_module.current_path(expt).read_text())
    assert kept["answer"] == path.relative_to(expt).as_posix()
    assert kept["plan"] == [{"sample_id": "cu", "why": "first"}]
    assert kept["taken_at"]
    text = (expt / "ASSESSMENT.md").read_text()
    assert text.startswith("# ")
    assert "## Fitting plan\n\na\n\n1. **cu**: first\n" in text
    assert "- Measurements: 234277 (air, complete)" in text
    assert f"from `{path.relative_to(expt).as_posix()}`" in text


def test_a_second_answer_revises_the_first(expt: Path) -> None:
    _take(expt, _write_answer(expt, _sample("a", 234277), _sample("b", 234280)))
    changed = _sample("b", 234280, fits_to_perform="Now with a.")

    _take(expt, _write_answer(expt, changed))

    catalog = _catalog(expt)
    assert catalog.samples["a"].fits_to_perform == "Fit a."  # left out: kept
    assert catalog.samples["b"].fits_to_perform == "Now with a."
    kept = Assessment.from_dict(
        json.loads(answer_module.current_path(expt).read_text())
    )
    assert [s.sample_id for s in kept.samples] == ["a", "b"]


def test_peoples_edits_win(expt: Path) -> None:
    from nr_workbench.experiment.model import RunChange, RunKey
    from nr_workbench.experiment.workspace import Workspace

    _take(expt, _write_answer(expt, _sample("a", 234277), _sample("b", 234280)))
    _edit(expt, "a", description="Measured by hand: 80 nm.", fits_to_perform="")
    store = Workspace(expt).store
    run = store.load().runs[RunKey(234280)]
    store.update(
        runs=[RunChange(RunKey(234280), run.rev, {"sample_id": "a"})], how=HOW_PAGE
    )

    output = _take(
        expt,
        _write_answer(
            expt,
            _sample("a", 234277, description="Ours.", fits_to_perform="Next."),
            _sample("b", 234280, description="Ours too."),
        ),
    )

    catalog = _catalog(expt)
    # Their description stands; the task they emptied is written again.
    assert catalog.samples["a"].description == "Measured by hand: 80 nm."
    assert catalog.samples["a"].fits_to_perform == "Next."
    assert "kept as people wrote: description" in output
    # Their placement stands: it is kept in the assessment, and b, emptied, is
    # removed.
    assert catalog.runs[RunKey(234280)].sample_id == "a"
    assert "b" not in catalog.samples
    kept = Assessment.from_dict(
        json.loads(answer_module.current_path(expt).read_text())
    )
    assert kept.assignment()[234280][0] == "a"


@pytest.mark.parametrize(
    "fields", [{"segments": 3}, {"name": "Cu, OCV"}, {"include": False}]
)
def test_a_run_whose_count_or_name_a_program_set_is_still_placed(
    expt: Path, fields: dict
) -> None:
    """Only a run's sample, type, condition or note make it a person's: a count
    the watcher records before any assessment, or a name, does not keep it out
    of a sample."""
    from nr_workbench.experiment.changelog import HOW_ASSIGN
    from nr_workbench.experiment.model import RunChange, RunKey
    from nr_workbench.experiment.workspace import Workspace

    Workspace(expt).store.update(
        runs=[RunChange(RunKey(234277), 0, fields)], how=HOW_ASSIGN
    )

    output = _take(expt, _write_answer(expt, _sample("a", 234277, 234280)))

    run = _catalog(expt).runs[RunKey(234277)]
    assert run.sample_id == "a", output
    assert all(getattr(run, name) == value for name, value in fields.items())
    assert "left as a person set it" not in output


def test_a_run_a_person_typed_is_left_as_they_set_it(expt: Path) -> None:
    from nr_workbench.experiment.changelog import HOW_ASSIGN
    from nr_workbench.experiment.model import RunChange, RunKey
    from nr_workbench.experiment.workspace import Workspace

    Workspace(expt).store.update(
        runs=[RunChange(RunKey(234277), 0, {"condition": "OCV"})], how=HOW_ASSIGN
    )

    output = _take(expt, _write_answer(expt, _sample("a", 234277, 234280)))

    run = _catalog(expt).runs[RunKey(234277)]
    assert run.sample_id is None and run.condition == "OCV"
    assert "234277: left as a person set it" in output


def test_a_sample_a_person_made_gets_what_they_left_empty_and_stays(
    expt: Path,
) -> None:
    _edit(expt, "theirs", title="Their film")

    _take(
        expt,
        _write_answer(
            expt,
            _sample("theirs", 234277, title="Our title"),
            _sample("other", 234280),
        ),
    )
    record = _catalog(expt).samples["theirs"]
    assert (record.title, record.description) == ("Their film", "The theirs film.")

    # Emptied, it is theirs, so it stays.
    _take(expt, _write_answer(expt, _sample("other", 234277, 234280)))
    assert "theirs" in _catalog(expt).samples


def test_a_sample_known_by_its_id_alone_keeps_its_catalog_record(expt: Path) -> None:
    from nr_workbench.experiment.model import RunChange, RunKey
    from nr_workbench.experiment.workspace import Workspace

    _edit(expt, "held", title="Held", description="Written before.")
    store = Workspace(expt).store
    store.update(
        runs=[RunChange(RunKey(234277), 0, {"sample_id": "held"})], how=HOW_PAGE
    )

    _take(expt, _write_answer(expt, _sample("other", 234280), unassigned=[234277]))

    catalog = _catalog(expt)
    assert catalog.samples["held"].title == "Held"
    assert catalog.samples["held"].description == "Written before."
    assert catalog.runs[RunKey(234277)].sample_id == "held"


def test_an_emptied_sample_goes_with_its_untouched_folder(
    expt: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # e's one measurement is not copied yet, so nothing was ever copied into it.
    folder = tmp_path / "facility" / "new_reduction"
    write_autoreduced(folder, 234290, [1], mtime=time.time() - 3600)
    _awaiting(monkeypatch, 234290)
    _take(expt, _write_answer(expt, _sample("a", 234277), _sample("e", 234290)))
    assert (expt / "samples" / "e" / "sample.md").is_file()

    output = _take(expt, _write_answer(expt, _sample("a", 234277, 234290)))

    assert "- e: no measurement left" in output
    assert "e" not in _catalog(expt).samples
    assert not (expt / "samples" / "e").exists()
    lock = json.loads((expt / ".nrw" / "scaffold.lock.json").read_text())["files"]
    assert not [k for k in lock if k.startswith("samples/e/")]


def test_an_emptied_sample_goes_and_a_folder_with_work_in_it_is_kept(
    expt: Path,
) -> None:
    _take(expt, _write_answer(expt, _sample("a", 234277), _sample("b", 234280)))
    (expt / "samples" / "b" / "models").mkdir(exist_ok=True)
    (expt / "samples" / "b" / "models" / "two-layer.md").write_text("A model of b.")

    output = _take(expt, _write_answer(expt, _sample("a", 234277, 234280)))

    assert "b" not in _catalog(expt).samples
    assert list((expt / "samples" / "b" / "data" / "excluded").iterdir())
    assert (expt / "samples" / "b" / "models" / "two-layer.md").is_file()
    assert "samples/b/ is kept, released to you: it holds" in output
    assert "models/ (1 file)" in output
    lock = json.loads((expt / ".nrw" / "scaffold.lock.json").read_text())["files"]
    assert "samples/b/sample.md" not in lock


def test_an_answer_that_places_nothing_is_not_taken(expt: Path) -> None:
    output = _take(expt, _write_answer(expt), code=1)

    assert "places none of the 3 measurements" in output
    assert not answer_module.current_path(expt).exists()


def test_no_answer_is_taken_when_the_data_source_cannot_be_listed(
    project: Path, tmp_path: Path
) -> None:
    with (project / "nrw.toml").open("a", encoding="utf-8") as handle:
        handle.write(f'\n[experiment.source]\nlocation = "{tmp_path / "gone"}"\n')

    output = _take(project, _write_answer(project, _sample("a", 1)), code=1)

    assert "cannot be listed" in output


# ---------------------------------------------------------------------------
# What a session could have left in the project
#
# The take runs with the person's rights, after a session that could write
# anything in the project.


@pytest.fixture
def outside(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder outside the project, with a file the take must not touch."""
    folder = tmp_path_factory.mktemp("outside")
    (folder / "victim.md").write_text("Not the project's.\n", encoding="utf-8")
    return folder


def _untouched(folder: Path) -> None:
    assert sorted(path.name for path in folder.iterdir()) == ["victim.md"]
    assert (folder / "victim.md").read_text() == "Not the project's.\n"


@pytest.mark.parametrize("where", ["samples", "plan"])
@pytest.mark.parametrize("climbs", [True, False], ids=["dotdot", "absolute"])
def test_a_sample_id_nrw_would_not_write_in_current_json_stops_the_take(
    expt: Path, outside: Path, where: str, climbs: bool
) -> None:
    plan = {"approach": "a", "next": [{"sample_id": "cu", "why": "first"}]}
    _take(expt, _write_answer(expt, _sample("cu", *RUNS), plan=plan))
    tasks = answer_module.task_path(expt, "cu").parent
    # Joined into .nrw/assessment/tasks/<id>.md, it names outside/victim.md.
    bad = (
        os.path.relpath(outside / "victim", tasks)
        if climbs
        else str(outside / "victim")
    )
    current = answer_module.current_path(expt)
    kept = json.loads(current.read_text())
    kept[where][0]["sample_id"] = bad
    current.write_text(json.dumps(kept), encoding="utf-8")

    output = _take(expt, _write_answer(expt, _sample("cu", *RUNS)), code=1)

    assert f"{current} was not written by nrw: {bad!r} is not a usable" in output
    _untouched(outside)


@pytest.mark.parametrize(
    "link",
    [
        ".nrw/assessment/tasks",
        "samples",
        "experiment/changes.jsonl",
        "ASSESSMENT.md",
    ],
)
def test_no_answer_is_taken_into_a_project_with_a_link_where_it_writes(
    expt: Path, outside: Path, link: str
) -> None:
    path = _write_answer(expt, _sample("cu", *RUNS))
    planted = expt / link
    if planted.is_dir():
        shutil.rmtree(planted)
    planted.parent.mkdir(parents=True, exist_ok=True)
    planted.symlink_to(outside / "victim.md" if planted.suffix else outside)

    output = _take(expt, path, code=1)

    assert f"Nothing was taken: {planted} is a link" in output
    _untouched(outside)
    assert not _catalog(expt).samples
    assert not answer_module.current_path(expt).exists()


def test_apply_writes_nothing_through_a_link_in_a_samples_folder(
    expt: Path, outside: Path
) -> None:
    (expt / "samples" / "cu").mkdir()
    (expt / "samples" / "cu" / "data").symlink_to(outside)

    output = _take(expt, _write_answer(expt, _sample("cu", *RUNS)), code=1)

    assert "apply could not run: Nothing was applied:" in output
    assert f"{expt / 'samples' / 'cu' / 'data'} is a link" in output
    _untouched(outside)
