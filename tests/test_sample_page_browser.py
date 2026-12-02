"""The sample page in a real browser: the Measurements list drives the R(Q) plot;
and what the legends of the sample and fit pages call each curve.

Skipped where there is no Chrome, as the other browser tests are.
"""

# The browser fixtures are imported and requested by name, which ruff reads
# as unused imports and then as redefinitions.
# ruff: noqa: F811

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from .test_fits_page_browser import serving
from .test_settings_page_browser import (  # noqa: F401 - fixtures
    Page,
    Site,
    browser,
    page,
)
from .test_web import (  # noqa: F401
    _assess_with_evidence,
    fit_record_of_a_combined_curve,
    fit_record_reading,
    two_fits,
    write_exports,
    write_reduced,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def site(project: Path) -> Iterator[Site]:
    """The scaffolded project, with two steady runs in Sample1, served."""
    from nr_workbench.web.app import create_app

    steady = project / "samples" / "Sample1" / "data" / "steady"
    steady.mkdir(parents=True, exist_ok=True)
    for segment in (1, 2):
        write_reduced(steady / f"REFL_100001_{segment}_10000{segment}_partial.txt")
    write_reduced(steady / "REFL_100002_combined_data_auto.txt")
    with serving(create_app(project, autostart=False)) as served:
        yield served


def shown(page: Page) -> list[str]:
    return page.js(
        "document.getElementById('plot-refl').data"
        ".filter(t => t.visible !== 'legendonly').map(t => t.name)"
    )


def test_unticking_a_run_takes_it_off_the_plot_and_ticking_puts_it_back(
    page: Page, site: Site
) -> None:
    # The sample page loads nrw.js alone, not the nrwpage.js that `goto` waits
    # for, so the wait here is for the plot itself.
    page.send("Page.navigate", url=f"{site.url}/s/Sample1")
    page.wait_for(
        "document.readyState === 'complete' && "
        "(document.getElementById('plot-refl') || {}).data !== undefined",
        what="the plot",
    )
    everything = ["100001 · segment 1", "100001 · segment 2", "100002 · combined"]
    assert shown(page) == everything

    page.js("document.querySelector('[data-run=\"100001\"]').click()")
    page.wait_for(
        "document.getElementById('plot-refl').data.some(t => t.visible === 'legendonly')",
        what="the run to be hidden",
    )
    assert shown(page) == ["100002 · combined"]
    # The remaining run keeps its colour: every trace is still built.
    assert page.js("document.getElementById('plot-refl').data.length") == 3

    page.js("document.querySelector('[data-run=\"100001\"]').click()")
    page.wait_for(
        "!document.getElementById('plot-refl').data.some(t => t.visible === 'legendonly')",
        what="the run to be back",
    )
    assert shown(page) == everything


@pytest.fixture
def measured_site(project: Path) -> Iterator[Site]:
    """Sample1 holding the reference runs, whose headers record each angle."""
    from nr_workbench.web.app import create_app

    from .experiment_fixtures import copy_reference

    copy_reference(project / "samples" / "Sample1" / "data" / "steady")
    with serving(create_app(project, autostart=False)) as served:
        yield served


def test_the_legend_names_each_curve_by_its_run_and_angle(
    page: Page, measured_site: Site
) -> None:
    page.send("Page.navigate", url=f"{measured_site.url}/s/Sample1")
    page.wait_for(
        "document.readyState === 'complete' && "
        "(document.getElementById('plot-refl') || {}).data !== undefined",
        what="the plot",
    )

    assert shown(page) == [
        f"{run} · {angle}°"
        for run in (218386, 218393)
        for angle in ("0.45", "1.20", "3.50")
    ]
    assert (
        page.js("document.getElementById('plot-refl').layout.legend.title.text")
        == "run · angle"
    )


FIT = "20260101-000000Z-0000aaaa"


@contextmanager
def serving_a_fit(
    project: Path,
    rhos: list[float],
    unreadable: tuple[int, ...] = (),
    *,
    combined: bool = False,
) -> Iterator[Site]:
    """A fit of run 218386, served: of its three angles, or with *combined*
    of its combined curve. The *i*-th model's profile is a step up to
    ``rhos[i - 1]``, and the curve files of the models *unreadable* names are
    not curves at all."""
    import json

    from nr_workbench.provenance.index import FitIndex
    from nr_workbench.web.app import create_app

    directory = (
        fit_record_of_a_combined_curve(project, FIT)
        if combined
        else fit_record_reading(project, (1, 2, 3), FIT)
    )
    names = [f"ocv1#{i}" for i in range(len(rhos))]
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "status": "ok",
                "info": {
                    "chisq": 1.1,
                    "n_free": 1,
                    "n_points": 30,
                    "models": [{"index": i, "name": n} for i, n in enumerate(names, 1)],
                },
            }
        ),
        encoding="utf-8",
    )
    write_exports(directory / "fit", rhos)
    for index in unreadable:
        (directory / "fit" / f"m-{index}-refl.dat").write_text("not a curve\n")
    FitIndex(project / ".nrw" / "index.jsonl").append(
        {"fit_id": FIT, "sample": "Sample1", "model": "m", "status": "ok"}
    )
    with serving(create_app(project, autostart=False)) as served:
        yield served


@pytest.fixture
def fit_site(project: Path) -> Iterator[Site]:
    """A fit of run 218386's three angles, whose exported profiles are one."""
    with serving_a_fit(project, [4.0, 4.0, 4.0]) as served:
        yield served


def open_fit(page: Page, site: Site) -> None:
    page.send("Page.navigate", url=f"{site.url}/f/{FIT}")
    page.wait_for(
        "document.readyState === 'complete' && "
        "(document.getElementById('plot-sld') || {}).data !== undefined",
        what="the plots",
    )


def test_a_fits_legends_name_each_angle_and_draw_the_states_profile_once(
    page: Page, fit_site: Site
) -> None:
    open_fit(page, fit_site)

    in_legend = page.js(
        "document.getElementById('plot-fit').data"
        ".filter(t => t.showlegend !== false).map(t => t.name)"
    )
    assert in_legend == ["ocv1 · 0.45°", "ocv1 · 1.20°", "ocv1 · 3.50°"]
    assert page.js("document.getElementById('plot-sld').data.map(t => t.name)") == [
        "ocv1"
    ]
    titles = page.js(
        "['plot-fit', 'plot-sld'].map(id => "
        "document.getElementById(id).layout.legend.title.text)"
    )
    assert titles == ["state · angle", "state"]
    widths = page.js(
        "document.getElementById('plot-fit').data"
        ".filter(t => t.mode === 'lines').map(t => t.line.width)"
    )
    assert widths == [2.2, 2.2, 2.2], "each model curve, drawn over its data"
    assert page.js(
        "document.getElementById('plot-sld').data.map(t => t.line.width)"
    ) == [2.2]


def test_a_profile_keeps_its_curves_colour_when_another_curve_is_unreadable(
    page: Page, project: Path
) -> None:
    """Model 1's curve file cannot be read, so the reflectivity panel shows
    two curves and the SLD panel three profiles: each profile is still
    drawn in the colour of its own curve."""
    with serving_a_fit(project, [4.0, 4.1, 4.2], unreadable=(1,)) as site:
        open_fit(page, site)
        curves = page.js(
            "Object.fromEntries(document.getElementById('plot-fit').data"
            ".filter(t => t.showlegend !== false).map(t => [t.name, t.marker.color]))"
        )
        profiles = page.js(
            "Object.fromEntries(document.getElementById('plot-sld').data"
            ".map(t => [t.name, t.line.color]))"
        )

    assert sorted(curves) == ["ocv1 · 1.20°", "ocv1 · 3.50°"]
    assert len(profiles) == 3
    for name, colour in curves.items():
        assert profiles[name] == colour, name


def test_a_fit_of_a_combined_curve_is_named_combined_not_by_one_angle(
    page: Page, project: Path
) -> None:
    with serving_a_fit(project, [4.0], combined=True) as site:
        open_fit(page, site)
        named = page.js(
            "(() => { const d = document.getElementById('plot-fit');"
            " return [d.data.filter(t => t.showlegend !== false).map(t => t.name),"
            " d.layout.legend.title.text]; })()"
        )

    assert named == [["ocv1 · combined"], "state · combined"]


def _drag(page: Page, dx: float, *, clicks: int = 1) -> None:
    """Press on the rail handle's middle, move by *dx* pixels, release."""
    box = page.js(
        "(() => { const r = document.querySelector('.rail-handle')"
        ".getBoundingClientRect(); return [r.left + r.width / 2, r.top + 40]; })()"
    )
    x, y = box
    common = {"button": "left", "clickCount": clicks}
    page.send("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, **common)
    if dx:
        page.send(
            "Input.dispatchMouseEvent", type="mouseMoved", x=x + dx, y=y, **common
        )
    page.send("Input.dispatchMouseEvent", type="mouseReleased", x=x + dx, y=y, **common)


def _rail_width(page: Page) -> float:
    return page.js("document.querySelector('aside.rail').getBoundingClientRect().width")


def test_dragging_the_rail_handle_resizes_the_rail_and_the_width_is_kept(
    page: Page, site: Site
) -> None:
    """Dragged left by 120 px the rail is 120 px wider, on this page and the
    next sample page opened; a double-click puts the default back."""
    page.send("Page.navigate", url=f"{site.url}/s/Sample1")
    page.wait_for(
        "document.readyState === 'complete' && "
        "(document.getElementById('plot-refl') || {}).data !== undefined",
        what="the plot",
    )
    default = _rail_width(page)

    _drag(page, -120)

    assert _rail_width(page) == pytest.approx(default + 120, abs=2)
    assert float(page.js("localStorage.getItem('nrw.rail.sample')")) == pytest.approx(
        default + 120, abs=2
    )

    page.send("Page.reload")
    page.wait_for("document.readyState === 'complete'", what="the reload")
    page.wait_for(
        f"Math.abs(document.querySelector('aside.rail').getBoundingClientRect().width"
        f" - {default + 120}) < 3",
        what="the kept width",
    )

    _drag(page, 0, clicks=1)
    _drag(page, 0, clicks=2)

    page.wait_for(
        f"Math.abs(document.querySelector('aside.rail').getBoundingClientRect().width"
        f" - {default}) < 3",
        what="the default width",
    )
    assert page.js("localStorage.getItem('nrw.rail.sample')") is None
    assert page.errors == []


def test_the_rail_cannot_be_dragged_wider_than_most_of_the_page(
    page: Page, site: Site
) -> None:
    """The plots keep at least 30% of the landscape."""
    page.send("Page.navigate", url=f"{site.url}/s/Sample1")
    page.wait_for("document.readyState === 'complete'", what="the page")
    whole = page.js(
        "document.querySelector('.landscape').getBoundingClientRect().width"
    )

    _drag(page, -5000)

    assert _rail_width(page) == pytest.approx(0.7 * whole, abs=2)


def test_the_question_mark_by_the_evidence_columns_opens_and_closes_the_note(
    page: Page, two_fits: Path
) -> None:
    """Hidden until asked for, so the table stays a table."""
    from nr_workbench.web.app import create_app

    from .test_web import ProjectData

    _assess_with_evidence(two_fits, ProjectData(two_fits).fits("Sample1")[0]["fit_id"])
    with serving(create_app(two_fits, autostart=False)) as served:
        page.send("Page.navigate", url=f"{served.url}/s/Sample1")
        page.wait_for("document.readyState === 'complete'", what="the page")
        note = "document.getElementById('evidence-help')"
        button = "document.querySelector('[data-toggles=\"evidence-help\"]')"
        assert page.js(f"{note}.hidden") is True
        assert page.js(f"{button}.getAttribute('aria-expanded')") == "false"

        page.js(f"{button}.click()")

        assert page.js(f"{note}.hidden") is False
        assert page.js(f"{note}.getBoundingClientRect().height") > 0
        assert page.js(f"{button}.getAttribute('aria-expanded')") == "true"

        page.js(f"{button}.click()")

        assert page.js(f"{note}.hidden") is True
        assert page.errors == []


def test_the_fit_page_rail_opens_at_half_the_width_and_resets_to_it(
    page: Page, two_fits: Path
) -> None:
    """Half the landscape until dragged; a double-click goes back to half."""
    from nr_workbench.web.app import create_app

    from .test_web import ProjectData

    fit_id = ProjectData(two_fits).fits("Sample1")[0]["fit_id"]
    with serving(create_app(two_fits, autostart=False)) as served:
        page.send("Page.navigate", url=f"{served.url}/f/{fit_id}")
        page.wait_for("document.readyState === 'complete'", what="the fit page")
        whole = page.js(
            "document.querySelector('.landscape').getBoundingClientRect().width"
        )
        assert _rail_width(page) == pytest.approx(whole / 2, abs=2)

        _drag(page, 100)
        assert _rail_width(page) == pytest.approx(whole / 2 - 100, abs=2)

        _drag(page, 0, clicks=1)
        _drag(page, 0, clicks=2)
        page.wait_for(
            "Math.abs(document.querySelector('aside.rail').getBoundingClientRect()"
            f".width - {whole / 2}) < 3",
            what="half the width again",
        )
        assert page.errors == []
