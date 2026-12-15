"""The schemas of what nrw writes on Tiled: one per spec it writes, each a
JSON Schema that what a push writes keeps."""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from nr_workbench.tiled.analysis import ANALYSIS_SAMPLE_SPEC, ANALYSIS_SPEC, FIT_SPEC
from nr_workbench.tiled.context import CONTEXT_SPEC, RUN_SPEC, SAMPLE_SPEC
from nr_workbench.tiled.schema import ISAAC, SCHEMAS, problems, schema_of

from .test_tiled_analysis import (  # noqa: F401 - fixtures
    experiment,
    fitted,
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

#: Every spec a push writes.
SPECS = [
    CONTEXT_SPEC,
    RUN_SPEC,
    SAMPLE_SPEC,
    ANALYSIS_SPEC,
    ANALYSIS_SAMPLE_SPEC,
    FIT_SPEC,
]


@pytest.mark.parametrize("spec", SPECS, ids=lambda spec: "-".join(spec))
def test_every_spec_nrw_writes_has_a_valid_schema_that_says_how_to_write_it(
    spec: tuple[str, str],
) -> None:
    schema = schema_of(spec)

    Draft202012Validator.check_schema(schema)
    assert schema["title"] == " ".join(spec)
    assert schema["$id"] == f"urn:nr-workbench:{ISAAC}:{spec[0]}:{spec[1]}"
    assert "keeps every other field" in schema["description"]
    assert schema["additionalProperties"] is True


def test_the_isaac_set_holds_the_schemas_of_what_nrw_writes_and_no_other() -> None:
    held = sorted(path.stem for path in (SCHEMAS / ISAAC).glob("*.json"))

    assert held == sorted(f"{name}-{version}" for name, version in SPECS)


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


def a_whole_push(project: Path) -> None:
    """A catalog, the experiment's context and a starred fit, pushed."""
    catalogued(project)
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

    for path, spec, metadata in written(experiment):
        assert problems(tuple(spec), metadata) == [], path


def test_what_breaks_a_schema_is_said_field_by_field() -> None:
    said = problems(RUN_SPEC, {"run": "234277", "kind": "steady"})

    assert "run: '234277' is not of type 'integer'" in said
    assert "the node: 'ipts' is a required property" in said
