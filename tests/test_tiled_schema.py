"""The schemas of what nrw writes on Tiled: one per spec it writes, each a
JSON Schema that what a push writes keeps."""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from nr_workbench.provenance import curation
from nr_workbench.tiled.analysis import ANALYSIS_SAMPLE_SPEC, ANALYSIS_SPEC, FIT_SPEC
from nr_workbench.tiled.context import (
    CONTEXT_SPEC,
    FACILITY_RUN_SPEC,
    RUN_SPEC,
    RUNS,
    SAMPLE_SPEC,
    Planned,
    Record,
    push,
    read_remote,
)
from nr_workbench.tiled.schema import (
    ANY_WRITER,
    FACILITY,
    FIXED,
    ISAAC,
    NEUTRONS,
    NR_WORKBENCH,
    SCHEMAS,
    WRITERS,
    not_nrws,
    problems,
    schema_of,
    schema_set_for,
    spec_in,
    unwritten,
    written_over,
)
from nr_workbench.tiled.server import TiledSyncError

from .test_tiled_analysis import (  # noqa: F401 - fixtures
    A,
    experiment,
    fitted,
    layout,
    pushed,
    starred,
)
from .test_tiled_sync import (  # noqa: F401 - fixtures
    REDUCTIONS,
    FakeNode,
    FakeTiled,
    catalogued,
    described,
    facility,
    on_the_facilitys_node,
    tiled,
)

#: What a push of :func:`a_whole_push` writes on an isaac node, each value
#: that changes from push to push as ``*``, and each tree's ``schemas``, which
#: :func:`test_each_trees_header_carries_the_schemas_of_its_nodes` checks, as
#: ``*`` too. Its records are as they were written before schema sets.
ISAAC_PUSH = Path(__file__).parent / "data" / "tiled" / "isaac-push.json"

#: Every spec a push writes, as nrw keeps its records.
SPECS = [
    CONTEXT_SPEC,
    RUN_SPEC,
    SAMPLE_SPEC,
    ANALYSIS_SPEC,
    ANALYSIS_SAMPLE_SPEC,
    FIT_SPEC,
]


def specs_in(schema_set: str, specs: list[tuple[str, str]] = SPECS) -> list:
    """*specs* as the nodes of *schema_set* name them."""
    return [spec_in(spec, schema_set) for spec in specs]


@pytest.mark.parametrize(
    ("spec", "schema_set"),
    [
        (spec, schema_set)
        for schema_set in (ISAAC, NEUTRONS)
        for spec in specs_in(schema_set)
    ],
    ids=lambda value: "-".join(value) if isinstance(value, tuple) else value,
)
def test_every_spec_nrw_writes_has_a_valid_schema_that_says_how_to_write_it(
    spec: tuple[str, str], schema_set: str
) -> None:
    schema = schema_of(spec, schema_set)

    Draft202012Validator.check_schema(schema)
    assert schema["title"] == " ".join(spec)
    assert schema["$id"] == f"urn:nr-workbench:{schema_set}:{spec[0]}:{spec[1]}"
    assert "keeps every other field" in schema["description"]
    assert schema["additionalProperties"] is True


#: The specs of other programs' records nrw reads, in each set.
THEIRS = {ISAAC: [], NEUTRONS: [FACILITY_RUN_SPEC]}


@pytest.mark.parametrize("schema_set", [ISAAC, NEUTRONS])
def test_each_set_holds_the_schemas_of_what_nrw_writes_or_reads_and_no_other(
    schema_set: str,
) -> None:
    held = sorted(path.stem for path in (SCHEMAS / schema_set).glob("*.json"))

    specs = specs_in(schema_set) + THEIRS[schema_set]
    assert held == sorted(f"{name}-{version}" for name, version in specs)


def test_the_facilitys_set_names_its_own_version_of_each_record_it_writes_otherwise() -> (
    None
):
    assert specs_in(NEUTRONS) == [
        CONTEXT_SPEC,
        ("context-measurement", "1"),
        ("context-sample", "3"),
        ANALYSIS_SPEC,
        ANALYSIS_SAMPLE_SPEC,
        ("analysis-fit", "4"),
    ]
    assert specs_in(ISAAC) == SPECS


@pytest.mark.parametrize("spec", specs_in(NEUTRONS) + THEIRS[NEUTRONS], ids=" ".join)
def test_each_field_of_a_facility_schema_names_who_may_write_it(
    spec: tuple[str, str],
) -> None:
    schema = schema_of(spec, NEUTRONS)

    for name, field in schema["properties"].items():
        writers = field.get(WRITERS)
        assert writers, f"{name} names no writer"
        assert set(writers) <= {"nr-workbench", FACILITY, ANY_WRITER}, name
        assert field.get(FIXED, True) is True, name
    assert WRITERS in schema["description"]
    assert FIXED in schema["description"]


@pytest.mark.parametrize("spec", SPECS, ids=" ".join)
def test_a_projects_schemas_say_nothing_of_writers(spec: tuple[str, str]) -> None:
    fields = schema_of(spec, ISAAC)["properties"].values()

    assert not [field for field in fields if WRITERS in field or FIXED in field]


def test_a_measurement_says_once_and_for_good_which_run_it_is() -> None:
    fields = schema_of(("context-measurement", "1"), NEUTRONS)["properties"]

    assert fields["run"][FIXED] is True
    assert fields["kind"][FIXED] is True


def test_any_app_may_say_which_sample_a_measurement_is_of_and_whether_it_is_used() -> (
    None
):
    """What gives an experiment its context: a note taker may write it."""
    fields = schema_of(("context-measurement", "1"), NEUTRONS)["properties"]

    assert fields["sample_id"][WRITERS] == [ANY_WRITER]
    assert fields["include"][WRITERS] == [ANY_WRITER]


def test_a_measurement_links_the_facilitys_runs_and_leaves_their_title_to_it() -> None:
    measurement = schema_of(("context-measurement", "1"), NEUTRONS)

    assert "title" not in measurement["properties"]
    assert "start_time" not in measurement["properties"]
    assert "runs" in measurement["properties"]["links"]["required"]
    assert unwritten(RUN_SPEC, NEUTRONS) == ("title", "start_time")
    assert unwritten(RUN_SPEC, ISAAC) == ()


def test_any_app_may_name_a_measurement() -> None:
    fields = schema_of(("context-measurement", "1"), NEUTRONS)["properties"]

    assert fields["name"][WRITERS] == [ANY_WRITER]


@pytest.mark.parametrize(
    ("spec", "field", "value", "kept"),
    [
        (("context-measurement", "1"), "condition", "CA | 1 V", False),
        (("context-measurement", "1"), "measurement_type", "full Q\nagain", False),
        (("context-sample", "3"), "title", "Cu | Pt", False),
        (("context-measurement", "1"), "name", "Cu/Ti | first OCV", True),
        (("context-measurement", "1"), "name", "Cu/Ti\nfirst OCV", False),
    ],
)
def test_the_facilitys_schemas_say_what_nrw_refuses_in_a_line_another_app_writes(
    spec: tuple[str, str], field: str, value: str, kept: bool
) -> None:
    """Refused only when read back, it would stop every pull of the
    experiment."""
    fields = schema_of(spec, NEUTRONS)["properties"]

    assert Draft202012Validator(fields[field]).is_valid(value) is kept


def test_any_app_may_say_a_runs_place_in_its_measurement_but_not_which_it_is() -> None:
    """Analysis needs both right, and the facility's programs may write none."""
    measurement = schema_of(FACILITY_RUN_SPEC, NEUTRONS)["properties"]["measurement"]
    fields = measurement["properties"]

    assert fields["first_run"][WRITERS] == [FACILITY]
    assert fields["segment"][WRITERS] == fields["segments"][WRITERS] == [ANY_WRITER]
    held = {"measurement": {"first_run": 234277, "segment": 2, "segments": 3}}
    said = not_nrws(
        FACILITY_RUN_SPEC,
        {"measurement": {"segment": 3, "segments": 4, "first_run": 234278}},
        held,
        NEUTRONS,
    )
    assert said == ["measurement.first_run: written by facility alone"]


def test_a_measurements_segment_count_has_no_place_in_either_set() -> None:
    """Kept in the project: the facility's record of each run is where another
    program reads it."""
    from nr_workbench.tiled.schema import as_kept, never_written

    assert "segments" in never_written(RUN_SPEC, ISAAC)
    assert "segments" in never_written(RUN_SPEC, NEUTRONS)
    assert as_kept([RUN_SPEC], {"run": 234277, "segments": 3}) == {"run": 234277}


def test_a_projects_measurements_have_no_name_there() -> None:
    """The isaac set's schemas came first, and stay as they are: a name
    another program wrote there is not read."""
    from nr_workbench.tiled.schema import as_kept

    assert "name" not in schema_of(RUN_SPEC, ISAAC)["properties"]
    assert as_kept([RUN_SPEC], {"run": 234277, "name": "theirs"}) == {"run": 234277}


@pytest.mark.parametrize("name", ["curation", "labels", "starred"])
def test_only_nrw_curates_a_fit(name: str) -> None:
    fields = schema_of(("analysis-fit", "4"), NEUTRONS)["properties"]

    assert fields[name][WRITERS] == ["nr-workbench"]


@pytest.mark.parametrize(
    ("path", "schema_set"),
    [
        ("projects/isaac/IPTS-00001", ISAAC),
        ("neutrons/REF_L/IPTS-00001", NEUTRONS),
        ("facility/ref_l/IPTS-00001", ISAAC),
        ("neutronsplus/IPTS-00001", ISAAC),
    ],
    ids=["a-project", "the-facility", "another-node", "a-name-that-starts-alike"],
)
def test_the_node_an_experiment_is_under_picks_its_schema_set(
    path: str, schema_set: str
) -> None:
    assert schema_set_for(path) == schema_set


def test_a_spec_with_no_schema_is_said() -> None:
    with pytest.raises(KeyError, match="isaac has no schema of context-run 9"):
        schema_of(("context-run", "9"))


def written(node: FakeNode, path: str = "") -> list[tuple[str, Any, dict]]:
    """Every node under *node* that names a spec: its path, its spec, and its
    metadata."""
    found = [(path, spec, node.metadata) for spec in node.specs]
    for key, child in node.children.items():
        found += written(child, f"{path}/{key}")
    return found


def a_whole_push(project: Path, **sample: Any) -> None:
    """A catalog, its sample with *sample*, the experiment's context and a
    starred fit, pushed."""
    catalogued(project, **sample)
    described(project, summary="Does Li plate on Cu?")
    fitted(project)
    starred(project)
    shown = pushed(project)
    assert shown.exit_code == 0, shown.output


def test_each_node_a_push_writes_keeps_its_specs_schema(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    a_whole_push(project)

    nodes = written(experiment)

    assert {tuple(spec) for _, spec, _ in nodes} == set(SPECS)
    for path, spec, metadata in nodes:
        assert problems(tuple(spec), metadata) == [], path


def test_each_node_a_push_to_the_facilitys_node_writes_keeps_its_schema(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    on_the_facilitys_node(project)
    experiment = facility(tiled, REDUCTIONS)

    a_whole_push(project)

    nodes = written(experiment)

    assert {tuple(spec) for _, spec, _ in nodes} == set(specs_in(NEUTRONS))
    for path, spec, metadata in nodes:
        assert problems(tuple(spec), metadata, NEUTRONS) == [], path


def on_the_facility(project: Path, tiled: FakeTiled) -> FakeNode:
    """*project* under the facility's node, logged in, and the experiment's
    node there."""
    tiled.context.kept = True
    on_the_facilitys_node(project)
    return facility(tiled, REDUCTIONS)


def test_the_facilitys_records_name_shared_fields_and_keep_nrws_own_apart(
    project: Path, tiled: FakeTiled
) -> None:
    experiment = on_the_facility(project, tiled)

    a_whole_push(project, fits_to_perform="Fit the SEI thickness.")

    run = experiment["context"]["measurements"]["234277-steady"].metadata
    assert "measurement" not in run and "measurement_type" in run
    assert run["written_by"] == "nr-workbench"
    assert set(run[NR_WORKBENCH]) == {"rev", "updated_at"}
    assert "rev" not in run and "updated_at" not in run
    sample = experiment["context"]["samples"]["S1"].metadata
    assert sample["analysis_plan"] == "Fit the SEI thickness."
    assert "fits_to_perform" not in sample
    assert sample["written_by"] == "nr-workbench"
    assert set(sample[NR_WORKBENCH]) == {"rev", "updated_at"}
    (fit,) = [node.metadata for node in experiment["analysis"]["S1"].children.values()]
    apart = {
        "index",
        "sample",
        "run_key",
        "inputs_digest",
        "data_digest",
        "script_sha256",
        "stack",
        "changes",
        "manifest",
        "version",
    }
    assert apart <= set(fit[NR_WORKBENCH])
    assert not apart & set(fit), "nrw's own fields are apart, and only there"


def test_a_fits_curation_alone_pushed_to_the_facility_keeps_the_rest_of_it(
    project: Path, tiled: FakeTiled
) -> None:
    experiment = on_the_facility(project, tiled)
    a_whole_push(project)
    (key,) = experiment["analysis"]["S1"].children
    before = experiment["analysis"]["S1"][key].metadata[NR_WORKBENCH]

    curation.star(layout(project), A, starred=False)
    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    after = experiment["analysis"]["S1"][key].metadata
    assert after["starred"] is False
    assert after[NR_WORKBENCH] == before


def test_fields_written_over_a_node_replace_their_own_and_keep_the_rest() -> None:
    there = {"title": "old", "theirs": 1, NR_WORKBENCH: {"rev": 1, "index": {}}}

    out = written_over(there, {"title": "new", NR_WORKBENCH: {"rev": 2}})

    assert out == {"title": "new", "theirs": 1, NR_WORKBENCH: {"rev": 2, "index": {}}}


# --------------------------------------------------------------------------
# Who may write what
# --------------------------------------------------------------------------

#: A measurement on the facility's node.
MEASUREMENT = ("context-measurement", "1")


def test_nrw_may_not_change_a_fixed_field_but_may_write_it_once() -> None:
    assert not_nrws(MEASUREMENT, {"run": 2}, {"run": 1}, NEUTRONS) == [
        "run: fixed at 1, which nrw would change to 2"
    ]
    assert not_nrws(MEASUREMENT, {"run": 1}, {"run": 1}, NEUTRONS) == []
    assert not_nrws(MEASUREMENT, {"run": 1}, {}, NEUTRONS) == [], "made now"


def test_nrw_writes_over_an_open_field_and_one_no_schema_names() -> None:
    held = {"condition": "OCV", "mine": 1}

    said = not_nrws(MEASUREMENT, {"condition": "CA", "mine": 2}, held, NEUTRONS)

    assert said == []


def test_a_field_another_writer_owns_is_not_nrws_to_write_wherever_it_is(
    monkeypatch,
) -> None:
    from nr_workbench.tiled import schema

    theirs = {"type": "string", WRITERS: [FACILITY]}
    monkeypatch.setattr(
        schema,
        "schema_of",
        lambda spec, schema_set: {
            "properties": {
                "title": theirs,
                "experiment": {
                    WRITERS: [ANY_WRITER],
                    "properties": {"summary": {}, "proposal": theirs},
                },
            }
        },
    )

    said = not_nrws(
        MEASUREMENT,
        {"title": "x", "experiment": {"summary": "y", "proposal": "z"}},
        {},
        NEUTRONS,
    )

    assert said == [
        "experiment.proposal: written by facility alone",
        "title: written by facility alone",
    ]


#: The facility's record of a run, as its programs would write it.
FACILITYS_RUN = {
    "run": 234278,
    "title": "Cu/Ti on Si, OCV, angle 2",
    "start_time": "2026-12-10T18:04:11-05:00",
    "measurement": {"first_run": 234277, "segment": 2, "segments": 3},
    "written_by": "the facility's context generator",
}


def test_the_facilitys_record_of_a_run_is_the_facilitys_and_says_its_measurement() -> (
    None
):
    fields = schema_of(FACILITY_RUN_SPEC, NEUTRONS)["properties"]

    assert problems(FACILITY_RUN_SPEC, FACILITYS_RUN, NEUTRONS) == []
    assert fields["run"][FIXED] is True
    assert {name for name, field in fields.items() if field[WRITERS] == [FACILITY]} == {
        "run",
        "title",
        "start_time",
    }
    assert fields["measurement"]["properties"]["first_run"][WRITERS] == [FACILITY]


def test_nrw_may_write_nothing_of_the_facilitys_record_of_a_run() -> None:
    said = not_nrws(FACILITY_RUN_SPEC, {"title": "mine"}, FACILITYS_RUN, NEUTRONS)

    assert said == ["title: written by facility alone"]


def test_a_projects_schemas_hold_nrw_to_nothing() -> None:
    assert not_nrws(RUN_SPEC, {"run": 2}, {"run": 1}, ISAAC) == []


@pytest.mark.parametrize("node", ["isaac", "facility"])
def test_a_push_over_a_run_another_app_renumbered_writes_nothing_on_the_facility(
    project: Path, tiled: FakeTiled, experiment: FakeNode, node: str
) -> None:
    """On a project's node, nrw's push puts it back, as it always has."""
    if node == "facility":
        experiment = on_the_facility(project, tiled)
    catalogued(project)
    assert pushed(project).exit_code == 0
    runs = "measurements" if node == "facility" else "runs"
    renumbered = experiment[f"context/{runs}/234277-steady"]
    renumbered.replace_metadata(metadata={**renumbered.metadata, "run": 999})
    before = list(tiled.root.log)

    shown = pushed(project)

    if node == "isaac":
        assert shown.exit_code == 0, shown.output
        assert renumbered.metadata["run"] == 234277
        return
    assert shown.exit_code != 0
    assert "Nothing was written: what nrw would write is not nrw's to write" in (
        shown.output
    )
    assert (
        "context/measurements/234277-steady (context-measurement 1): run: fixed "
        "at 999, which nrw would change to 234277"
    ) in shown.output
    assert renumbered.metadata["run"] == 999
    assert tiled.root.log == before


def steady(value: Any, key: str = "") -> Any:
    """*value* with what changes from push to push, or from machine to
    machine, as ``*``: when and by whom it was pushed, nrw's version, and
    each logged change's time, id and author; and a tree's schemas."""
    if isinstance(value, dict):
        volatile = ("pushed_at", "pushed_by", "nr_workbench", "schemas")
        return {k: "*" if k in volatile else steady(v, k) for k, v in value.items()}
    if isinstance(value, list):
        if key == "changes":
            return [
                {
                    k: "*" if k in ("at", "id", "who") else steady(v, k)
                    for k, v in item.items()
                }
                for item in value
            ]
        return [steady(item) for item in value]
    return value


def everything(node: FakeNode, path: str = "") -> dict[str, Any]:
    """Every node under *node*, by path: its specs and its metadata."""
    found = {
        path or "/": {
            "specs": [list(spec) for spec in node.specs],
            "metadata": node.metadata,
        }
    }
    for key, child in sorted(node.children.items()):
        found.update(everything(child, f"{path}/{key}"))
    return found


def test_a_push_to_an_isaac_node_writes_its_records_as_before_schema_sets(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    a_whole_push(project)

    pushed_now = json.loads(json.dumps(steady(everything(experiment))))

    assert pushed_now == json.loads(ISAAC_PUSH.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("path", "schema_set", "named"),
    [
        ("projects/isaac/IPTS-00001", ISAAC, "runs/234277-steady (context-run 2)"),
        (
            "neutrons/REF_L/IPTS-00001",
            NEUTRONS,
            "measurements/234277-steady (context-measurement 1)",
        ),
    ],
)
def test_a_push_that_would_break_a_schema_writes_nothing_and_says_why(
    tiled: FakeTiled, experiment: FakeNode, path: str, schema_set: str, named: str
) -> None:
    record = Record(
        RUNS, "234277-steady", {"run": "234277", "kind": "steady"}, RUN_SPEC
    )

    with pytest.raises(TiledSyncError) as raised:
        push(
            experiment,
            read_remote(experiment, path=path),
            [Planned("create", record)],
            ipts="IPTS-00001",
            path=path,
        )

    said = str(raised.value)
    assert said.startswith(
        f"Nothing was written: what nrw would write breaks the {schema_set} schema"
    )
    assert f"context/{named}: run: '234277' is not of type 'integer'" in said
    assert tiled.root.log == []


@pytest.mark.parametrize("node", ["isaac", "facility"])
def test_each_trees_header_carries_the_schemas_of_its_nodes(
    project: Path, tiled: FakeTiled, experiment: FakeNode, node: str
) -> None:
    if node == "facility":
        on_the_facilitys_node(project)
        experiment = facility(tiled, REDUCTIONS)
    schema_set = ISAAC if node == "isaac" else NEUTRONS

    a_whole_push(project)

    for tree, specs in (
        ("context", [CONTEXT_SPEC, RUN_SPEC, SAMPLE_SPEC]),
        ("analysis", [ANALYSIS_SPEC, ANALYSIS_SAMPLE_SPEC, FIT_SPEC]),
    ):
        theirs = THEIRS[schema_set] if tree == "context" else []
        schemas = experiment[tree].metadata["schemas"]
        assert schemas == {
            name: {version: schema_of((name, version), schema_set)}
            for name, version in specs_in(schema_set, specs) + theirs
        }


def test_the_facilitys_guide_names_where_the_facility_keeps_reduced_files(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    on_the_facilitys_node(project)
    experiment = facility(tiled, REDUCTIONS)

    a_whole_push(project)

    trees = experiment["context"].metadata["guide"]["trees"]
    assert "reduced/<run>/<version>/<file>" in trees
    assert "autoreduction/<file>" not in trees


def test_what_breaks_a_schema_is_said_field_by_field() -> None:
    said = problems(RUN_SPEC, {"run": "234277", "kind": "steady"})

    assert "run: '234277' is not of type 'integer'" in said
    assert "the node: 'ipts' is a required property" in said
