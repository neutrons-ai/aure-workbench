"""What Tiled holds of the experiment's reduced files, and a chosen pull of
them: `nrw tiled data`, and `nrw tiled pull --data --run`."""

# The fixtures are imported and requested by name, which ruff reads as
# redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from nr_workbench.project.config import ProjectConfigError
from nr_workbench.tiled.data import PullSettings, read_pull_settings

from .test_tiled_sync import (  # noqa: F401 - fixtures
    FakeNode,
    FakeTiled,
    facility,
    folder_of,
    nrw,
    on_the_facilitys_node,
    reduced,
    tiled,
)

# --------------------------------------------------------------------------
# [tiled.pull]
# --------------------------------------------------------------------------


def test_without_tiled_pull_a_chosen_pull_takes_the_partial_files_alone() -> None:
    assert read_pull_settings({}) == PullSettings("partial", combined=False)


def test_tiled_pull_says_which_reduction_and_whether_its_combined_file() -> None:
    document = {"tiled": {"pull": {"reduction": "autoreduction", "combined": True}}}

    assert read_pull_settings(document) == PullSettings("autoreduction", True)


@pytest.mark.parametrize(
    "document,said",
    [
        ({"tiled": "x"}, r"\[tiled\] must be a table"),
        ({"tiled": {"pull": 1}}, r"\[tiled.pull\] must be a table"),
        ({"tiled": {"pull": {"reduction": "new"}}}, "not 'new'"),
        ({"tiled": {"pull": {"combined": "yes"}}}, "true or false, not 'yes'"),
        ({"tiled": {"pull": {"reductions": "partial"}}}, "not reductions"),
    ],
)
def test_a_tiled_pull_setting_misspelled_is_refused(document: dict, said: str) -> None:
    with pytest.raises(ProjectConfigError, match=said):
        read_pull_settings(document)


# --------------------------------------------------------------------------
# What Tiled holds, by measurement: `nrw tiled data`
# --------------------------------------------------------------------------

S1 = "REFL_234277_1_234277_partial.txt"
S2 = "REFL_234277_2_234278_partial.txt"
S3 = "REFL_234277_3_234279_partial.txt"
COMBINED = "REFL_234277_combined_data_auto.txt"
A1 = "REFL_234277_1_234277_autoreduction.dat"
B1 = "REFL_234280_1_234280_autoreduction.dat"
B_COMBINED = "REFL_234280_combined_autoreduction.dat"
TEMPLATE = "REF_L_234280_auto_template.xml"

#: Two measurements on the facility's node. 234277: three segments under three
#: runs, its combined file registered with the first; the second segment
#: reduced again, the newer kept in a folder; its first segment in both
#: reductions. 234280: one segment, of the second reduction alone.
RUNS: dict[str, dict[str, dict[str, Any]]] = {
    "234277": {"20261210T170000Z": {S1: b"s1", A1: b"a1", COMBINED: b"c1"}},
    "234278": {
        "20261210T171000Z": {S2: b"s2 first"},
        "20261210T180000Z": {"new_reduction": {S2: b"s2 again"}},
    },
    "234279": {"20261210T172000Z": {S3: b"s3"}},
    "234280": {"20261210T190000Z": {B1: b"b1", B_COMBINED: b"bc", TEMPLATE: b"<x/>"}},
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hashed(experiment: FakeNode) -> FakeNode:
    """Each reduction's metadata as the facility writes it: when, and each
    file's sha256, by its path in the reduction."""

    def walk(node: FakeNode, where: tuple[str, ...] = ()):
        for key, child in node.children.items():
            if child.content is None:
                yield from walk(child, (*where, key))
            else:
                yield "/".join((*where, key)), child.content

    for run in experiment["reduced"].children.values():
        for version, node in run.children.items():
            node.metadata = {
                **node.metadata,
                "time": node.metadata.get("version", version),
                "files": {path: sha(content) for path, content in walk(node)},
            }
    return experiment


@pytest.fixture
def held(project: Path, tiled: FakeTiled) -> Path:
    """Logged in, the experiment on the facility's node, and its data folder,
    empty."""
    tiled.context.kept = True
    on_the_facilitys_node(project)
    hashed(facility(tiled, RUNS))
    folder = project / "incoming"
    folder.mkdir(exist_ok=True)
    return folder


def listed(project: Path, *args: str) -> dict[str, Any]:
    shown = nrw("data", "--json", "--root", str(project), *args)
    assert shown.exit_code == 0, shown.output
    return json.loads(shown.output)


def by_run(found: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {m["run"]: m for m in found["measurements"]}


def test_a_measurement_gathers_its_segments_from_every_run_that_measured_them(
    project: Path, held: Path
) -> None:
    found = listed(project)
    first = by_run(found)[234277]

    assert found["tree"] == "reduced" and found["folder"] == str(held)
    assert sorted(by_run(found)) == [234277, 234280], "a template is no measurement"
    assert first["runs"] == [234277, 234278, 234279]
    assert first["reduction"] == "partial" and first["others"] == ["autoreduction"]
    assert {n: s["name"] for n, s in first["segments"].items()} == {
        "1": S1,
        "2": S2,
        "3": S3,
    }
    assert first["segments"]["2"]["version"] == "20261210T180000Z"
    assert first["combined"]["name"] == COMBINED
    assert first["combined"]["stale"] is True, "registered with the first segment"
    assert first["state"] == "new" and first["incomplete"] is False


def test_a_measurement_of_the_second_reduction_alone_is_listed_with_it(
    project: Path, held: Path
) -> None:
    other = by_run(listed(project))[234280]

    assert other["reduction"] == "autoreduction" and other["others"] == []
    assert other["combined"]["name"] == B_COMBINED
    assert other["combined"]["stale"] is False


def rebuilt_file() -> bytes:
    """A segment file as nr-watcher rebuilds it from the monitor's report."""
    return (
        b"# Experiment IPTS-00001 Run 234279\n"
        b"# Reduction nr-watcher 0.1.0 (rebuilt from the monitor's reduction report)\n"
        b'# Meta:{"source": "nr-watcher"}\n'
        b"1.0 1.0 0.1 0.01\n"
    )


def test_each_file_here_is_compared_with_tileds_reductions_of_it(
    project: Path, held: Path
) -> None:
    (held / S1).write_bytes(b"s1")
    (held / S2).write_bytes(b"s2 first")
    (held / S3).write_bytes(rebuilt_file())

    first = by_run(listed(project))[234277]
    states = {n: s["state"] for n, s in first["segments"].items()}

    assert states == {"1": "here", "2": "re-reduced", "3": "rebuilt"}
    assert first["state"] == "rebuilt here"
    assert first["combined"]["state"] == "missing"


@pytest.mark.parametrize(
    "files,expected",
    [
        ({S1: b"s1", S2: b"s2 again", S3: b"s3"}, "here"),
        ({S1: b"s1"}, "partly here"),
        ({S1: b"s1", S2: b"s2 first", S3: b"s3"}, "re-reduced"),
        ({S1: b"edited", S2: b"s2 again", S3: b"s3"}, "differs here"),
    ],
)
def test_a_measurements_state_says_what_a_pull_would_change(
    project: Path, held: Path, files: dict[str, bytes], expected: str
) -> None:
    for name, content in files.items():
        (held / name).write_bytes(content)

    assert by_run(listed(project))[234277]["state"] == expected


def test_the_combined_file_counts_only_when_asked(project: Path, held: Path) -> None:
    for name, content in {S1: b"s1", S2: b"s2 again", S3: b"s3"}.items():
        (held / name).write_bytes(content)
    (project / "nrw.toml").write_text(
        (project / "nrw.toml").read_text() + "\n[tiled.pull]\ncombined = true\n"
    )

    assert by_run(listed(project))[234277]["state"] == "partly here"
    assert by_run(listed(project, "--no-combined"))[234277]["state"] == "here"


def test_the_reduction_here_is_listed_unless_another_is_named(
    project: Path, held: Path
) -> None:
    (held / S1).write_bytes(b"s1")
    (project / "nrw.toml").write_text(
        (project / "nrw.toml").read_text()
        + '\n[tiled.pull]\nreduction = "autoreduction"\n'
    )

    kept = by_run(listed(project))[234277]
    named = by_run(listed(project, "--reduction", "autoreduction"))[234277]

    assert (kept["reduction"], kept["others_here"]) == ("partial", [])
    assert named["reduction"] == "autoreduction"
    assert named["segments"] == {
        "1": {"name": A1, "state": "missing", "version": "20261210T170000Z"}
    }
    assert named["others_here"] == ["partial"]


def test_a_measurement_short_of_the_catalogs_count_is_incomplete(
    project: Path, held: Path
) -> None:
    from nr_workbench.experiment.model import RunChange, RunKey
    from nr_workbench.experiment.store import ParquetCatalogStore

    ParquetCatalogStore.for_project(project).update(
        runs=[RunChange(RunKey(234277), 0, {"segments": 4})], how="test"
    )

    first = by_run(listed(project))[234277]

    assert (first["planned"], first["incomplete"]) == (4, True)


def test_without_a_count_a_gap_in_the_segments_is_incomplete(
    project: Path, tiled: FakeTiled, held: Path
) -> None:
    del tiled.root["neutrons/REF_L/IPTS-00001/reduced"].children["234278"]

    assert by_run(listed(project))[234277]["incomplete"] is True


def test_what_was_read_is_kept_and_only_a_run_that_changed_is_read_again(
    project: Path, tiled: FakeTiled, held: Path
) -> None:
    listed(project)
    reduced = tiled.root["neutrons/REF_L/IPTS-00001/reduced"]
    # Bytes changed under a reduction already read: not read again.
    reduced["234279/latest"].metadata["files"][S3] = sha(b"unseen")
    # A run reduced again: read again.
    again = {S1: b"s1 again", A1: b"a1", COMBINED: b"c1"}
    run = reduced.children["234277"]
    run.children["20261211T090000Z"] = folder_of(again)
    run.children["latest"] = folder_of(again)
    run.children["latest"].metadata = {"version": "20261211T090000Z"}
    hashed(tiled.root["neutrons/REF_L/IPTS-00001"])
    (held / S1).write_bytes(b"s1")

    first = by_run(listed(project))[234277]
    kept = json.loads((project / ".nrw" / "cache" / "tiled-reduced.json").read_text())

    assert first["segments"]["1"]["state"] == "re-reduced"
    assert first["segments"]["1"]["version"] == "20261211T090000Z"
    assert kept["runs"]["234279"]["files"][S3]["sha256"] == sha(b"s3")
    assert kept["runs"]["234277"]["files"][S1]["earlier"] == [sha(b"s1")]
    assert kept["place"].endswith("neutrons/REF_L/IPTS-00001")
    assert [m["run"] for m in kept["measurements"]] == [234277, 234280]


def test_a_manifest_of_another_experiment_is_not_this_ones(
    project: Path, held: Path
) -> None:
    cache = project / ".nrw" / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "tiled-reduced.json").write_text(
        json.dumps(
            {
                "place": "https://elsewhere/neutrons/REF_L/IPTS-2",
                "runs": {
                    "234279": {
                        "version": "20261210T172000Z",
                        "versions": ["20261210T172000Z"],
                        "time": None,
                        "files": {S3: {"path": "x", "sha256": "0", "earlier": []}},
                    }
                },
            }
        )
    )

    first = by_run(listed(project))[234277]

    assert first["segments"]["3"]["name"] == S3
    kept = json.loads((cache / "tiled-reduced.json").read_text())
    assert kept["runs"]["234279"]["files"][S3]["sha256"] == sha(b"s3")


def test_a_projects_node_keeps_no_hashes_and_its_files_are_here_or_missing(
    project: Path, tiled: FakeTiled
) -> None:
    tiled.context.kept = True
    reduced(tiled, {S1: b"s1", S2: b"s2", TEMPLATE: b"<x/>"})
    folder = project / "incoming"
    folder.mkdir(exist_ok=True)
    (folder / S1).write_bytes(b"anything")

    found = listed(project)
    first = by_run(found)[234277]

    assert found["tree"] == "autoreduction"
    assert first["runs"] == [234277, 234278]
    assert {n: s["state"] for n, s in first["segments"].items()} == {
        "1": "here",
        "2": "missing",
    }
    assert first["state"] == "partly here"


def test_the_listing_says_each_measurements_state_for_a_person(
    project: Path, held: Path
) -> None:
    (held / S2).write_bytes(b"s2 first")

    shown = nrw("data", "--root", str(project))

    assert shown.exit_code == 0, shown.output
    lines = shown.output.splitlines()
    assert "neutrons/REF_L/IPTS-00001/reduced: 2 measurement(s)" in lines[0]
    first = next(line for line in lines if line.strip().startswith("234277"))
    assert "_partial.txt" in first and "3 segment(s)" in first
    assert "re-reduced" in first and "also _autoreduction.dat" in first
    assert "nrw tiled pull --data --run RUN" in shown.output


def test_an_experiment_not_on_tiled_is_said(project: Path, tiled: FakeTiled) -> None:
    tiled.context.kept = True
    on_the_facilitys_node(project)

    shown = nrw("data", "--root", str(project))

    assert shown.exit_code != 0
    assert "is not on" in shown.output


# --------------------------------------------------------------------------
# A chosen pull: `nrw tiled pull --data --run`
# --------------------------------------------------------------------------


def pull_runs(project: Path, *args: str, answer: str | None = None):
    from click.testing import CliRunner

    from nr_workbench.cli import main

    return CliRunner().invoke(
        main,
        ["tiled", "pull", "--data", "--root", str(project), *args],
        input=answer,
    )


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if not p.name.startswith("."))


def test_any_run_of_a_measurement_pulls_its_segments_of_one_reduction(
    project: Path, held: Path
) -> None:
    shown = pull_runs(project, "--runs", "234278")

    assert shown.exit_code == 0, shown.output
    assert names(held) == [S1, S2, S3], "no combined file, no second reduction"
    assert (held / S2).read_bytes() == b"s2 again", "the newest reduction's"
    assert "measurement 234277 (_partial.txt): 3 file(s) to copy" in shown.output


def test_the_combined_file_comes_when_asked(project: Path, held: Path) -> None:
    shown = pull_runs(project, "--run", "234277", "--combined")

    assert shown.exit_code == 0, shown.output
    assert names(held) == [S1, S2, S3, COMBINED]


def test_tiled_pull_says_to_take_the_combined_file_and_no_combined_overrides_it(
    project: Path, held: Path
) -> None:
    (project / "nrw.toml").write_text(
        (project / "nrw.toml").read_text() + "\n[tiled.pull]\ncombined = true\n"
    )

    refused = pull_runs(project, "--run", "234280", "--no-combined")
    taken = pull_runs(project, "--run", "234277")

    assert refused.exit_code == 0 and taken.exit_code == 0, taken.output
    assert names(held) == sorted([B1, S1, S2, S3, COMBINED])


def test_a_measurement_of_the_second_reduction_alone_pulls_that(
    project: Path, held: Path
) -> None:
    shown = pull_runs(project, "--run", "234280")

    assert shown.exit_code == 0, shown.output
    assert names(held) == [B1]


def test_a_measurements_second_reduction_waits_for_the_persons_word(
    project: Path, held: Path
) -> None:
    (held / S1).write_bytes(b"s1")

    declined = pull_runs(
        project, "--run", "234277", "--reduction", "autoreduction", answer="n\n"
    )
    left = names(held)
    agreed = pull_runs(
        project, "--run", "234277", "--reduction", "autoreduction", "--yes"
    )

    assert declined.exit_code != 0
    assert "its _partial.txt files are here" in declined.output
    assert "asks which to use" in declined.output
    assert left == [S1]
    assert agreed.exit_code == 0, agreed.output
    assert names(held) == [A1, S1]


def test_without_a_reduction_named_a_pull_keeps_to_the_one_here(
    project: Path, held: Path
) -> None:
    (held / S1).write_bytes(b"s1")
    (project / "nrw.toml").write_text(
        (project / "nrw.toml").read_text()
        + '\n[tiled.pull]\nreduction = "autoreduction"\n'
    )

    shown = pull_runs(project, "--run", "234277")

    assert shown.exit_code == 0, shown.output
    assert names(held) == [S1, S2, S3]


def test_a_run_tiled_has_no_file_of_is_said(project: Path, held: Path) -> None:
    alone = pull_runs(project, "--run", "999")
    with_another = pull_runs(project, "--run", "999", "--run", "234280")

    assert alone.exit_code != 0
    assert "Tiled holds no reduced file of run(s) 999" in alone.output
    assert with_another.exit_code == 0, with_another.output
    assert "Tiled holds no reduced file of run(s) 999." in with_another.output
    assert names(held) == [B1]


def test_a_dry_run_of_a_measurement_says_what_it_would_copy(
    project: Path, held: Path
) -> None:
    shown = pull_runs(project, "--run", "234277", "--dry-run")

    assert shown.exit_code == 0, shown.output
    assert f"+ {S2}" in shown.output and "Nothing copied (--dry-run)." in shown.output
    assert names(held) == []


def test_a_reduction_without_a_run_is_refused(project: Path, held: Path) -> None:
    shown = pull_runs(project, "--reduction", "partial")

    assert shown.exit_code != 0
    assert "give --run" in shown.output
    assert names(held) == []


# --------------------------------------------------------------------------
# A file reduced again on Tiled is pulled again
# --------------------------------------------------------------------------


def copied_into(project: Path, sample: str, name: str, content: bytes) -> Path:
    """*name* in *sample*'s data, as apply copies it, with its record."""
    from nr_workbench.experiment.apply import CopyEntry, write_sources

    sample_dir = project / "samples" / sample
    copy = sample_dir / "data" / "steady" / name
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(content)
    write_sources(sample_dir, {name: CopyEntry(run=234277, sha256=sha(content))})
    return copy


def test_a_file_of_an_earlier_reduction_is_replaced_by_the_newest(
    project: Path, held: Path
) -> None:
    (held / S2).write_bytes(b"s2 first")

    shown = pull_runs(project)

    assert shown.exit_code == 0, shown.output
    assert (held / S2).read_bytes() == b"s2 again"
    assert f"~ {S2}  (reduced again on Tiled)" in shown.output
    assert "Replaced 1 file(s) of an earlier reduction" in shown.output
    assert [p.name for p in held.iterdir() if p.name.endswith(".nrw-pull")] == []


def test_a_file_edited_or_rebuilt_here_is_left_and_said(
    project: Path, held: Path
) -> None:
    (held / S2).write_bytes(b"s2 edited")
    (held / S3).write_bytes(rebuilt_file())

    shown = pull_runs(project, "--run", "234277")

    assert shown.exit_code == 0, shown.output
    assert (held / S2).read_bytes() == b"s2 edited"
    assert (held / S3).read_bytes() == rebuilt_file()
    assert f"= {S2}  (like no reduction on Tiled" in shown.output
    assert f"= {S3}  (rebuilt here from the monitor's report: left; " in shown.output
    assert "--replace-rebuilt replaces it" in shown.output


def test_a_samples_copy_follows_when_unchanged_since_nrw_copied_it(
    project: Path, held: Path
) -> None:
    from nr_workbench.experiment.apply import read_sources

    (held / S2).write_bytes(b"s2 first")
    kept = copied_into(project, "Sample1", S2, b"s2 first")
    (project / "samples" / "Sample2" / "data").mkdir(parents=True)
    edited = copied_into(project, "Sample2", S2, b"s2 first")
    edited.write_bytes(b"s2 first, trimmed by hand")

    shown = pull_runs(project, "--run", "234278")

    assert shown.exit_code == 0, shown.output
    assert kept.read_bytes() == b"s2 again"
    assert read_sources(project / "samples" / "Sample1")[S2].sha256 == sha(b"s2 again")
    assert f"samples/Sample1: its copy of {S2} refreshed" in shown.output
    assert edited.read_bytes() == b"s2 first, trimmed by hand"
    assert "Sample2" not in shown.output.split("Replaced")[1]


def test_a_file_written_meanwhile_is_not_replaced(
    project: Path, held: Path, monkeypatch
) -> None:
    from nr_workbench.tiled import data as data_module

    (held / S2).write_bytes(b"s2 first")
    fetch = data_module.content_of

    def meanwhile(node):
        (held / S2).write_bytes(b"reduced just now")
        return fetch(node)

    monkeypatch.setattr(data_module, "content_of", meanwhile)

    shown = pull_runs(project, "--run", "234277")

    assert shown.exit_code == 0, shown.output
    assert (held / S2).read_bytes() == b"reduced just now"
    assert "Replaced 0 file(s)" in shown.output


def test_bytes_other_than_their_reduction_names_replace_nothing(
    project: Path, tiled: FakeTiled, held: Path
) -> None:
    (held / S2).write_bytes(b"s2 first")
    newest = tiled.root["neutrons/REF_L/IPTS-00001/reduced/234278"]
    newest["20261210T180000Z/new_reduction"].children[S2].content = b"changed"

    shown = pull_runs(project, "--run", "234277")

    assert shown.exit_code != 0
    assert "not the bytes its reduction names" in shown.output
    assert (held / S2).read_bytes() == b"s2 first"


# --------------------------------------------------------------------------
# Rebuilt files replaced: `--replace-rebuilt`
# --------------------------------------------------------------------------


def test_a_rebuilt_file_is_moved_aside_and_tileds_copied_in(
    project: Path, held: Path
) -> None:
    (held / S3).write_bytes(rebuilt_file())
    (held / S2).write_bytes(b"s2 edited")

    shown = pull_runs(project, "--replace-rebuilt")

    assert shown.exit_code == 0, shown.output
    assert (held / S3).read_bytes() == b"s3"
    assert (held / ".rebuilt" / S3).read_bytes() == rebuilt_file()
    assert (held / S2).read_bytes() == b"s2 edited", "only a rebuilt file"
    assert f"~ {S3}  (rebuilt here: moved to .rebuilt/)" in shown.output
    assert "Replaced 1 rebuilt file(s) with Tiled's" in shown.output


def test_a_samples_copy_of_a_rebuilt_file_follows_when_unchanged(
    project: Path, held: Path
) -> None:
    (held / S3).write_bytes(rebuilt_file())
    copy = copied_into(project, "Sample1", S3, rebuilt_file())

    shown = pull_runs(project, "--run", "234279", "--replace-rebuilt")

    assert shown.exit_code == 0, shown.output
    assert copy.read_bytes() == b"s3"
    assert f"samples/Sample1: its copy of {S3} refreshed" in shown.output


def test_a_dry_run_moves_no_rebuilt_file(project: Path, held: Path) -> None:
    (held / S3).write_bytes(rebuilt_file())

    shown = pull_runs(project, "--replace-rebuilt", "--dry-run")

    assert shown.exit_code == 0, shown.output
    assert (held / S3).read_bytes() == rebuilt_file()
    assert not (held / ".rebuilt").exists()


def test_replace_rebuilt_without_data_is_refused(project: Path, held: Path) -> None:
    from click.testing import CliRunner

    from nr_workbench.cli import main

    shown = CliRunner().invoke(
        main, ["tiled", "pull", "--fits", "--replace-rebuilt", "--root", str(project)]
    )

    assert shown.exit_code != 0
    assert "give --data" in shown.output


# --------------------------------------------------------------------------
# What the manifest keeps lists files; it never says what is fetched or
# overwritten
# --------------------------------------------------------------------------


def forged(project: Path, run: str, files: dict[str, dict[str, Any]]) -> None:
    """The manifest, as a session in the project could write it: run *run*
    kept as the live one is, its files as given."""
    from nr_workbench.tiled.manifest import manifest_path

    path = manifest_path(project)
    kept = json.loads(path.read_text())
    kept["runs"][run]["files"] = files
    path.write_text(json.dumps(kept))


@pytest.mark.parametrize(
    "path",
    [
        "reduced/234279/20261210T172000Z/../../234280/20261210T190000Z/" + S3,
        "reduced/234279/20261210T172000Z/.." + "/" + S3,
        "reduced/234279/20261210T172000Z/" + B1,
        "../IPTS-2/reduced/234279/20261210T172000Z/" + S3,
    ],
)
def test_a_path_the_manifest_was_given_is_not_requested(
    project: Path, held: Path, path: str
) -> None:
    listed(project)
    forged(project, "234279", {S3: {"path": path, "sha256": None, "earlier": []}})

    shown = pull_runs(project, "--run", "234277")

    assert shown.exit_code == 0, shown.output
    assert (held / S3).read_bytes() == b"s3", "read again from Tiled"


def test_a_hash_the_manifest_was_given_overwrites_nothing(
    project: Path, held: Path
) -> None:
    (held / S3).write_bytes(b"s3 edited")
    listed(project)
    forged(
        project,
        "234279",
        {
            S3: {
                "path": "reduced/234279/20261210T172000Z/" + S3,
                "sha256": sha(b"s3"),
                "earlier": [sha(b"s3 edited")],
            }
        },
    )

    shown = pull_runs(project, "--run", "234277")

    assert shown.exit_code == 0, shown.output
    assert (held / S3).read_bytes() == b"s3 edited"
    assert f"= {S3}  (not replaced: Tiled, read again" in shown.output


def test_a_file_gone_from_tiled_since_it_was_listed_is_said(
    project: Path, held: Path
) -> None:
    listed(project)
    forged(
        project,
        "234279",
        {S3: {"path": "reduced/234279/20261210T172000Z/gone/" + S3, "sha256": None}},
    )

    shown = pull_runs(project, "--run", "234277")

    assert shown.exit_code != 0
    assert "is no longer on Tiled" in shown.output


def test_a_download_is_never_written_through_a_link_at_its_hidden_name(
    project: Path, held: Path, tmp_path: Path, monkeypatch
) -> None:
    from nr_workbench.tiled import data as data_module

    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"keep me")
    monkeypatch.setattr(data_module.secrets, "token_hex", lambda n: "fixed")
    (held / f".{S1}.fixed.nrw-pull").symlink_to(outside)

    shown = pull_runs(project, "--run", "234277")

    assert shown.exit_code != 0
    assert outside.read_bytes() == b"keep me"


def test_rebuilt_files_are_not_moved_into_a_linked_folder(
    project: Path, held: Path, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (held / ".rebuilt").symlink_to(elsewhere)
    (held / S3).write_bytes(rebuilt_file())

    shown = pull_runs(project, "--run", "234277", "--replace-rebuilt")

    assert shown.exit_code != 0
    assert "is a link" in shown.output
    assert (held / S3).read_bytes() == rebuilt_file()
    assert list(elsewhere.iterdir()) == []
