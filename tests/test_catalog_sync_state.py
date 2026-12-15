"""Where each catalog record stands against Tiled: here, on Tiled, and as
both last agreed (the base), which a push and a pull keep.

The states are worked out on records made here; the push and the pull run on
the fake client of `tests/test_tiled_sync.py`.
"""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nr_workbench.experiment.model import (
    Catalog,
    ExperimentChange,
    RunChange,
    RunKey,
    SampleChange,
    apply_changes,
)
from nr_workbench.experiment.store import ParquetCatalogStore
from nr_workbench.tiled.context import Remote, read_remote
from nr_workbench.tiled.schema import ISAAC, NEUTRONS
from nr_workbench.tiled.sync import (
    BASE_FILE,
    BOTH,
    CONFLICT,
    DELETED,
    GONE,
    SAME,
    THEIRS,
    YOURS,
    SyncBase,
    agreed,
    states,
)

from .test_tiled_analysis import experiment, pushed  # noqa: F401 - fixtures
from .test_tiled_pull import colleague, pulled  # noqa: F401 - fixtures
from .test_tiled_sync import (  # noqa: F401 - fixtures
    FakeNode,
    FakeTiled,
    catalogued,
    described,
    tiled,
)

CU = {
    "title": "Cu",
    "description": "Cu on Si.",
    "mounting": "unknown",
    "measurement_conditions": "",
    "fits_to_perform": "",
}


def catalog(**sample: Any) -> Catalog:
    return apply_changes(
        Catalog(), samples=[SampleChange("S1", 0, {**CU, **sample})], now="t"
    )


def remote(**sample: Any) -> Remote:
    return Remote(
        node=SimpleNamespace(metadata={}),
        records={("samples", "S1"): {"sample_id": "S1", **CU, **sample}},
    )


def state_of(here: Catalog, there: Remote, base: Any = None):
    (found,) = states(here, there, {"samples/S1": base} if base else {})
    return found


# --------------------------------------------------------------------------
# The states
# --------------------------------------------------------------------------


def test_a_record_the_two_sides_hold_alike_is_the_same_and_agreed() -> None:
    found = state_of(catalog(), remote())

    assert found.state == SAME
    assert agreed([found]) == {"samples/S1": CU}


def test_a_change_here_since_the_base_is_yours() -> None:
    found = state_of(catalog(title="Cu/Pt"), remote(), CU)

    assert (found.state, found.changed_here) == (YOURS, ("title",))


def test_a_change_on_tiled_since_the_base_is_theirs() -> None:
    found = state_of(catalog(), remote(title="Cu/Pt"), CU)

    assert (found.state, found.changed_tiled) == (THEIRS, ("title",))


def test_changes_to_different_fields_on_each_side_merge() -> None:
    found = state_of(catalog(title="Cu/Pt"), remote(description="Pt on Si."), CU)

    assert found.state == BOTH
    assert found.merged == {**CU, "title": "Cu/Pt", "description": "Pt on Si."}


def test_one_field_changed_on_both_sides_differently_is_a_conflict() -> None:
    found = state_of(
        catalog(title="Cu/Pt", mounting="once"), remote(title="Pt", mounting="once"), CU
    )

    assert found.state == CONFLICT
    assert found.conflicts == ("title",), "both set mounting alike: no conflict there"


def test_without_a_base_a_difference_is_a_conflict_and_one_side_alone_is_its() -> None:
    differ = state_of(catalog(title="Cu/Pt"), remote())
    only_here = states(catalog(), Remote(node=SimpleNamespace(metadata={})), {})
    only_there = states(Catalog(), remote(), {})

    assert (differ.state, differ.conflicts) == (CONFLICT, ("title",))
    assert [s.state for s in only_here] == [YOURS]
    assert [s.state for s in only_there] == [THEIRS]


def test_a_record_gone_here_since_both_held_it_is_deleted_not_theirs() -> None:
    (found,) = states(Catalog(), remote(), {"samples/S1": CU})

    assert found.state == DELETED


def test_a_field_tileds_copy_lacks_is_not_compared() -> None:
    there = remote()
    del there.records[("samples", "S1")]["mounting"]

    assert state_of(catalog(mounting="once"), there).state == SAME


def test_runs_and_the_experiment_are_named_as_the_log_names_them() -> None:
    here = apply_changes(
        Catalog(),
        runs=[RunChange(RunKey(234277), 0, {"condition": "OCV"})],
        experiment=ExperimentChange(0, {"summary": "Why"}),
        now="t",
    )

    names = [s.name for s in states(here, Remote(), {})]

    assert names == ["experiment", "runs/234277-steady"]


# --------------------------------------------------------------------------
# The base
# --------------------------------------------------------------------------


def test_the_base_is_kept_for_one_address_and_read_back(tmp_path: Path) -> None:
    SyncBase(tmp_path, "server/IPTS-1/context").record({"samples/S1": CU})

    assert SyncBase(tmp_path, "server/IPTS-1/context").load() == {"samples/S1": CU}
    assert SyncBase(tmp_path, "server/IPTS-2/context").load() == {}


def test_a_base_that_cannot_be_read_is_no_base(tmp_path: Path) -> None:
    base = SyncBase(tmp_path, "w")
    base.path.parent.mkdir(parents=True)
    base.path.write_text("{ not json")

    assert base.load() == {}


# --------------------------------------------------------------------------
# A push and a pull keep it
# --------------------------------------------------------------------------


def kept(root: Path) -> tuple[str, dict[str, Any]]:
    data = json.loads((root / ".nrw" / "cache" / BASE_FILE).read_text())
    return data["where"], data["records"]


def where_now(root: Path, experiment: FakeNode) -> dict[str, str]:
    where, _ = kept(root)
    catalog_here = ParquetCatalogStore.for_project(root).load()
    remote = read_remote(experiment, path="projects/isaac/IPTS-00001")
    found = states(catalog_here, remote, SyncBase(root, where).load())
    return {s.name: s.state for s in found}


def test_after_a_push_each_record_is_agreed_and_later_changes_have_a_side(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    described(project, summary="Why")
    pushed(project)

    where, records = kept(project)

    assert where.endswith("/context")
    assert set(records) == {
        "experiment",
        "samples/S1",
        "runs/234277-steady",
        "runs/234280-steady",
    }
    assert set(where_now(project, experiment).values()) == {SAME}

    sample = experiment["context/samples/S1"]
    sample.replace_metadata(metadata={**sample.metadata, "title": "Theirs"})
    ParquetCatalogStore.for_project(project).update(
        runs=[RunChange(RunKey(234277), 1, {"note": "realigned"})], how="test"
    )

    now = where_now(project, experiment)
    assert now["samples/S1"] == THEIRS
    assert now["runs/234277-steady"] == YOURS
    assert now["runs/234280-steady"] == SAME


def test_after_a_pull_each_record_tiled_holds_is_agreed(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    pushed(project)

    pulled(colleague, "--context")

    assert set(where_now(colleague, experiment).values()) == {SAME}


@pytest.mark.parametrize("how", ["push", "pull"])
def test_a_push_or_a_pull_with_nothing_to_write_still_keeps_the_base(
    project: Path, tiled: FakeTiled, experiment: FakeNode, how: str
) -> None:
    catalogued(project)
    pushed(project)
    (project / ".nrw" / "cache" / BASE_FILE).unlink()

    shown = pushed(project) if how == "push" else pulled(project, "--context")

    assert shown.exit_code == 0, shown.output
    assert "samples/S1" in kept(project)[1]


# --------------------------------------------------------------------------
# What a later push or pull must not act on wrongly
# --------------------------------------------------------------------------


def test_a_record_removed_on_tiled_since_both_held_it_is_gone_not_yours() -> None:
    (found,) = states(
        catalog(), Remote(node=SimpleNamespace(metadata={})), {"samples/S1": CU}
    )

    assert found.state == GONE


def test_the_experiment_never_written_here_compares_as_empty() -> None:
    empty = Remote(
        node=SimpleNamespace(), metadata={"experiment": {"summary": "", "notes": ""}}
    )
    said = Remote(
        node=SimpleNamespace(), metadata={"experiment": {"summary": "X", "notes": ""}}
    )
    agreed_empty = {"experiment": {"summary": "", "notes": ""}}

    assert [s.state for s in states(Catalog(), empty, {})] == [SAME]
    assert [s.state for s in states(Catalog(), said, agreed_empty)] == [THEIRS]
    assert [s.state for s in states(Catalog(), said, {})] == [THEIRS]


#: A measurement as nrw keeps it on the facility's node: no title of its own.
MEASURED = {"run": 234277, "kind": "steady", "condition": "OCV"}

#: The facility's record of the measurement's first run.
FIRST_RUN = {"run": 234277, "title": "Cu on Si, OCV", "start_time": "2026-12-10T17:00"}


def measured(title: str, condition: str = "OCV") -> Catalog:
    return apply_changes(
        Catalog(),
        runs=[RunChange(RunKey(234277), 0, {"title": title, "condition": condition})],
        now="t",
    )


def on_the_facility(**facility: Any) -> Remote:
    return Remote(
        node=SimpleNamespace(metadata={}),
        records={("runs", "234277-steady"): dict(MEASURED)},
        schema_set=NEUTRONS,
        theirs={("runs", "234277"): {**FIRST_RUN, **facility}},
    )


@pytest.mark.parametrize(
    "base",
    [None, {"condition": "OCV", "title": "Mine", "start_time": ""}],
    ids=["no-base", "agreed-before"],
)
def test_a_measurements_title_on_the_facility_is_its_first_runs_and_always_theirs(
    base: Any,
) -> None:
    """The facility writes it: a title here is never pushed over it, nor a
    conflict with it."""
    (found,) = states(
        measured("Mine"),
        on_the_facility(),
        {"runs/234277-steady": base} if base else {},
    )

    assert found.state == THEIRS
    assert found.changed_tiled == ("start_time", "title")
    assert found.tiled["title"] == "Cu on Si, OCV"


def test_a_measurement_changed_here_takes_the_facilitys_title_beside_its_change() -> (
    None
):
    base = {"condition": "OCV", "title": "", "start_time": ""}

    (found,) = states(
        measured("", condition="CA"), on_the_facility(), {"runs/234277-steady": base}
    )

    assert found.state == BOTH
    assert found.merged["condition"] == "CA"
    assert found.merged["title"] == "Cu on Si, OCV"


def test_without_a_base_only_the_measurements_own_fields_can_conflict() -> None:
    (found,) = states(measured("Mine", condition="CA"), on_the_facility(), {})

    assert (found.state, found.conflicts) == (CONFLICT, ("condition",))


def test_on_a_projects_node_a_runs_title_is_compared_as_any_field() -> None:
    there = Remote(
        node=SimpleNamespace(metadata={}),
        records={("runs", "234277-steady"): {**MEASURED, "title": "Theirs"}},
        schema_set=ISAAC,
    )

    (found,) = states(measured("Mine"), there, {})

    assert (found.state, found.conflicts) == (CONFLICT, ("title",))


def test_a_run_on_tiled_this_nrw_cannot_name_is_left_out() -> None:
    there = Remote(
        node=SimpleNamespace(metadata={}),
        records={("runs", "234277-later"): {"run": 234277, "kind": "later"}},
    )

    assert states(Catalog(), there, {}) == []


def test_a_kept_record_neither_side_holds_any_longer_is_forgotten(
    tmp_path: Path,
) -> None:
    base = SyncBase(tmp_path, "w")
    base.record({"samples/S1": CU, "samples/S2": CU})

    base.record({"samples/S1": CU}, held={"samples/S1"})

    assert set(base.load()) == {"samples/S1"}


def test_a_pull_keeps_no_base_for_a_value_the_catalog_tidied(
    project: Path, colleague: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    pushed(project)
    sample = experiment["context/samples/S1"]
    sample.replace_metadata(metadata={**sample.metadata, "title": "Cu/Pt "})

    shown = pulled(colleague, "--context")

    assert shown.exit_code == 0, shown.output
    assert (
        ParquetCatalogStore.for_project(colleague).load().samples["S1"].title == "Cu/Pt"
    )
    assert "samples/S1" not in kept(colleague)[1]
    assert where_now(colleague, experiment)["samples/S1"] != YOURS


def test_a_push_with_nothing_to_write_and_a_run_it_cannot_name_succeeds(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    pushed(project)
    experiment["context/runs"].create_container(
        "234277-later", metadata={"run": 234277, "kind": "later"}, specs=[]
    )

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "Tiled already holds this catalog." in shown.output


def test_a_dry_run_keeps_no_base(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    catalogued(project)
    pushed(project)
    (project / ".nrw" / "cache" / BASE_FILE).unlink()

    shown = pushed(project, "--dry-run")

    assert shown.exit_code == 0, shown.output
    assert not (project / ".nrw" / "cache" / BASE_FILE).exists()


def test_a_base_that_cannot_be_kept_is_said_and_the_push_still_succeeds(
    project: Path, tiled: FakeTiled, experiment: FakeNode, monkeypatch
) -> None:
    def refuse(self, agreed, held=None, revs=None):
        raise PermissionError("read-only")

    catalogued(project)
    monkeypatch.setattr(SyncBase, "record", refuse)

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "could not be noted (read-only)" in shown.output


def test_a_push_of_fits_alone_keeps_the_catalogs_base(
    project: Path, tiled: FakeTiled, experiment: FakeNode
) -> None:
    from .test_tiled_analysis import fitted, starred

    catalogued(project)
    fitted(project)
    starred(project)
    pushed(project)
    (project / ".nrw" / "cache" / BASE_FILE).unlink()
    from nr_workbench.project.layout import ProjectLayout
    from nr_workbench.provenance import curation

    from .test_tiled_analysis import A

    curation.star(ProjectLayout(root=project), A, starred=False)

    shown = pushed(project)

    assert shown.exit_code == 0, shown.output
    assert "Pushed 1 fit(s)" in shown.output
    assert "samples/S1" in kept(project)[1]
