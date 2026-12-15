"""`nrw check`: a fit of a run that has gained a segment since.

A run is copied into its sample as its segments are reduced, so a fit can be
made of segment 1 before 2 and 3 land. The files it read are unchanged, so
nothing else in `nrw check` sees that the run is no longer what it fitted.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from nr_workbench.cli import main
from nr_workbench.commands.provenance_cmd import collect_problems
from nr_workbench.project.layout import ProjectLayout
from nr_workbench.provenance.index import FitIndex

pytestmark = pytest.mark.integration

STEADY = "samples/Sample1/data/steady"
FIT = "20261215-120000Z-0a1b2c3d"


def segment(project: Path, run: int, number: int) -> str:
    """Write one segment of *run* into the sample; its path in the project."""
    relative = f"{STEADY}/REFL_{run}_{number}_{run + number - 1}_partial.txt"
    path = project / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# segment {number}\n0.01 0.9 0.01 0.001\n", encoding="utf-8")
    return relative


def fit(project: Path, inputs: list[str], spec: str | None = None) -> None:
    """Record a fit of *inputs*, as `nrw fit run` would."""
    directory = project / "samples" / "Sample1" / "results" / FIT
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(json.dumps({"status": "ok"}))
    listed = [
        {
            "role": "data",
            "path": relative,
            "sha256": hashlib.sha256((project / relative).read_bytes()).hexdigest(),
        }
        for relative in inputs
    ]
    (directory / "inputs.json").write_text(json.dumps({"inputs": listed}))
    if spec is not None:
        (directory / "spec.yaml").write_text(spec, encoding="utf-8")
    FitIndex(project / ".nrw" / "index.jsonl").append(
        {"fit_id": FIT, "sample": "Sample1", "model": "film", "started_at": FIT[:15]}
    )


def gained(project: Path) -> list[dict[str, str]]:
    layout = ProjectLayout(root=project)
    _, problems = collect_problems(layout, FitIndex(layout.index_file))
    return [p for p in problems if p["kind"] == "run-gained-data"]


def spec(segments: str) -> str:
    return f"""\
schema: nrw-model/1
name: film
sample: Sample1
materials:
  Air: {{rho: 0.0}}
  Film: {{rho: 4.0}}
  Si: {{rho: 2.07}}
stack:
  - {{name: Air, material: Air, thickness: 0, roughness: 5}}
  - {{name: Film, material: Film, thickness: 100, roughness: 5}}
  - {{name: Si, material: Si}}
states:
  - name: run218386
    run: 218386
{segments}
"""


def test_a_fit_of_the_first_segment_is_flagged_once_the_rest_arrive(project) -> None:
    first = segment(project, 218386, 1)
    fit(project, [first])
    segment(project, 218386, 2)
    segment(project, 218386, 3)

    [problem] = gained(project)

    assert problem["fit_id"] == FIT
    assert problem["detail"] == (
        f"run 218386 has segment(s) 2, 3 in {STEADY}/ that this fit did not read "
        "(it read 1); fit again to use them"
    )


def test_a_fit_of_every_segment_is_not_flagged(project) -> None:
    fit(project, [segment(project, 218386, n) for n in (1, 2, 3)])

    assert gained(project) == []


def test_a_fit_made_before_nothing_new_arrived_is_not_flagged(project) -> None:
    fit(project, [segment(project, 218386, 1)])

    assert gained(project) == []


def test_another_runs_segments_do_not_count(project) -> None:
    fit(project, [segment(project, 218386, 1)])
    segment(project, 218390, 1)
    segment(project, 218390, 2)

    assert gained(project) == []


def test_segments_the_spec_listed_by_name_were_chosen(project) -> None:
    """Fitting only some segments, listed under `segments`, is deliberate."""
    first = segment(project, 218386, 1)
    fit(project, [first], spec=spec(f"    segments:\n      - file: {first}"))
    segment(project, 218386, 2)

    assert gained(project) == []


def test_a_spec_that_reads_every_segment_is_still_checked(project) -> None:
    """`segments: auto` read what was there; it did not choose to leave any out."""
    fit(project, [segment(project, 218386, 1)], spec=spec("    segments: auto"))
    segment(project, 218386, 2)

    assert [p["detail"][:30] for p in gained(project)] == [
        "run 218386 has segment(s) 2 in"
    ]


def test_a_spec_that_no_longer_loads_says_nothing_and_is_checked(project) -> None:
    fit(project, [segment(project, 218386, 1)], spec="not: [a, spec")
    segment(project, 218386, 2)

    assert len(gained(project)) == 1


def test_nrw_check_fails_on_it(project, monkeypatch) -> None:
    fit(project, [segment(project, 218386, 1)])
    segment(project, 218386, 2)
    monkeypatch.chdir(project)

    result = CliRunner().invoke(main, ["check", "--json"])

    assert result.exit_code == 1
    problems = json.loads(result.stdout)["problems"]
    assert {"fit_id": FIT, "kind": "run-gained-data"} in [
        {"fit_id": p["fit_id"], "kind": p["kind"]} for p in problems
    ]
