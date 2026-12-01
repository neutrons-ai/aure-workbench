"""`nrw assess`'s model-selection evidence: AuRE's ln Z from a fit's DREAM chain.

No test here samples. The draws are taken from posteriors whose evidence is
known in closed form, and handed to AuRE as a DREAM state would hold them, so
what is tested is that nrw passes AuRE the right problem and draw and reports
what comes back.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from nr_workbench.fitting.assess import (
    EvidenceError,
    as_markdown,
    check,
    describe_evidence,
    read_evidence,
)

#: A one-parameter straight line through three exact points, ``y = 2x`` with
#: unit errors, and ``a`` uniform on [0, 5]. Then ``chi2(a) = 14 (a - 2)**2``
#: and ``ln Z = ln(sqrt(2 pi / 14)) - ln 5``.
LINE_SCRIPT = """\
import numpy as np
from bumps.names import Curve, FitProblem

x = np.array([1.0, 2.0, 3.0])


def line(x, a=1.0):
    return a * x


M = Curve(line, x, 2 * x, np.ones(3), a=1.0)
M.a.range(0, 5)
problem = FitProblem(M)
"""
LINE_LN_Z = 0.5 * math.log(2 * math.pi / 14) - math.log(5)


class _State:
    """The parts of a bumps DREAM state AuRE's summary and nrw's trim read.

    ``trim_portion`` answers *trim*, and ``mark_outliers`` sets aside the
    chains in *outliers*, as bumps' would on a state with that burn-in and
    those stuck chains. Both record that they were called, in order.
    """

    def __init__(
        self,
        chains: np.ndarray,
        logp: np.ndarray,
        labels: list[str],
        *,
        trim: float = 1.0,
        outliers: tuple[int, ...] = (),
    ):
        self._chains, self._logp, self.labels = chains, logp, labels
        self._trim, self._outliers = trim, outliers
        self.portion = 1.0
        self._good_chains = slice(None)
        self.calls: list[str] = []

    def trim_portion(self) -> float:
        self.calls.append("trim_portion")
        return self._trim

    def mark_outliers(self) -> None:
        self.calls.append(f"mark_outliers at portion {self.portion}")
        kept = [i for i in range(self._chains.shape[1]) if i not in self._outliers]
        self._good_chains = np.array(kept)

    def chains(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return np.arange(len(self._chains)), self._chains, self._logp

    def best(self) -> tuple[np.ndarray, float]:
        index = np.unravel_index(np.argmax(self._logp), self._logp.shape)
        return self._chains[index], float(self._logp[index])


def gaussian_state(
    mean: list[float], sigma: list[float], labels: list[str], *, chains: int = 8
) -> _State:
    """Independent draws from ``N(mean, sigma**2)`` in DREAM's chain layout,
    each with its log-likelihood ``-chi2/2``."""
    rng = np.random.default_rng(1)
    mu, sd = np.asarray(mean), np.asarray(sigma)
    draws = mu + sd * rng.standard_normal((500, chains, len(mu)))
    logp = -0.5 * np.sum(((draws - mu) / sd) ** 2, axis=2)
    return _State(draws, logp, labels)


def write_line_fit(fit_dir: Path) -> None:
    """A result directory holding the line's frozen script and a chain file.

    The chain's contents are never read: the tests replace bumps' loader.
    """
    (fit_dir / "fit").mkdir(parents=True)
    (fit_dir / "fit" / "line-chain.mc.gz").write_bytes(b"")
    (fit_dir / "model.py").write_text(LINE_SCRIPT, encoding="utf-8")


def use_state(monkeypatch: pytest.MonkeyPatch, state: Any) -> list[str]:
    """Have bumps' ``load_state`` return *state*, recording what it was asked."""
    asked: list[str] = []

    def load_state(filename: str) -> Any:
        asked.append(filename)
        return state

    monkeypatch.setattr("bumps.dream.state.load_state", load_state)
    return asked


def evidence_block(**overrides: Any) -> dict[str, Any]:
    """An evidence block shaped like :func:`aure_adapter.posterior_evidence`'s."""
    block: dict[str, Any] = {
        "formula": "box-prior-bridge-v1",
        "method": "bridge",
        "log_evidence": -482.9,
        "error": 0.18,
        "laplace": -476.16,
        "bridge": -482.9,
        "bridge_error": 0.18,
        "laplace_bridge_gap": 6.74,
        "gaussian": False,
        "trusted": False,
        "converged": False,
        "rhat_max": 1.30,
        "truncated": [],
        "p_d": 15.0,
        "k": 18,
        "n_data": 742,
        "concerns": ["The chains did not mix."],
    }
    block.update(overrides)
    return block


def manifest() -> dict[str, Any]:
    return {
        "info": {"chisq": 1.2, "n_free": 2, "models": [{"n_points": 100}]},
        "provenance": {"fit_id": "f"},
    }


# --------------------------------------------------------------------------
# The adapter, through AuRE
# --------------------------------------------------------------------------


def test_posterior_evidence_recovers_a_gaussian_evidence_known_in_closed_form() -> None:
    """Two parameters, sigma 0.5 and 2, inside a [-10, 10] box: ln Z is
    ln(2 pi * 0.5 * 2) - ln(400), and the box cuts off nothing measurable."""
    pytest.importorskip("aure.tools.posterior_tools")
    from nr_workbench.aure_adapter import posterior_evidence

    sigma = np.array([0.5, 2.0])

    class Box:
        """A two-parameter problem with a Gaussian likelihood."""

        _parameters = [
            SimpleNamespace(name=n, prior=type("Bounded", (), {})()) for n in "pq"
        ]

        def __init__(self) -> None:
            self.p = np.array([0.3, -1.0])

        def bounds(self) -> np.ndarray:
            return np.array([[-10.0, -10.0], [10.0, 10.0]])

        def model_points(self) -> int:
            return 50

        def getp(self) -> np.ndarray:
            return self.p.copy()

        def setp(self, p: np.ndarray) -> None:
            self.p = np.asarray(p, float)

        def nllf(self) -> float:
            return float(0.5 * np.sum((self.p / sigma) ** 2))

    problem = Box()
    expected = math.log(2 * math.pi * 0.5 * 2.0) - math.log(400.0)

    evidence = posterior_evidence(
        problem, gaussian_state([0, 0], [0.5, 2.0], ["p", "q"])
    )

    assert evidence is not None
    assert evidence["method"] == "bridge"
    assert evidence["log_evidence"] == pytest.approx(expected, abs=0.1)
    assert evidence["laplace"] == pytest.approx(expected, abs=0.1)
    assert evidence["trusted"] is True
    assert evidence["gaussian"] is True
    assert evidence["rhat_limit"] == 1.2
    assert evidence["n_unique_min"] == 50 and evidence["n_unique"] > 50
    assert problem.getp().tolist() == [0.3, -1.0], "bridge sampling moved the fit"
    json.dumps(evidence)  # it goes straight into assessment.json


def test_posterior_evidence_is_none_for_a_state_with_no_draw() -> None:
    pytest.importorskip("aure.tools.posterior_tools")
    from nr_workbench.aure_adapter import posterior_evidence

    assert posterior_evidence(SimpleNamespace(), SimpleNamespace()) is None


# --------------------------------------------------------------------------
# Reading a fit's chain
# --------------------------------------------------------------------------


def test_read_evidence_is_none_for_a_fit_without_a_dream_chain(tmp_path: Path) -> None:
    """An optimiser run has no posterior, so it has no evidence -- and that is
    not a problem worth reporting: the no-uncertainty finding already says it."""
    (tmp_path / "fit").mkdir()

    assert read_evidence(tmp_path) is None
    assert not any("evidence" in p for p in check(tmp_path, manifest()).problems)


def test_read_evidence_scores_the_chain_on_the_fits_frozen_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No problem file, so the frozen model.py supplies the likelihood; the
    draw is the line's exact posterior, so ln Z is known."""
    pytest.importorskip("aure.tools.posterior_tools")
    write_line_fit(tmp_path)
    asked = use_state(monkeypatch, gaussian_state([2.0], [1 / math.sqrt(14)], ["a"]))

    evidence = read_evidence(tmp_path)

    assert [str(Path(a).with_suffix("")) for a in asked] == [
        str(tmp_path / "fit" / "line")
    ]
    assert evidence is not None
    assert evidence["log_evidence"] == pytest.approx(LINE_LN_Z, abs=0.05)
    assert evidence["k"] == 1
    assert evidence["n_data"] == 3


def test_read_evidence_scores_the_draw_the_fit_reported_not_the_whole_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reloaded chain still holds the burn-in and the stuck chains bumps set
    aside before writing -err.json. Scored with them, the first half of this
    chain (still at a = 3) and its one stuck chain (at a = 1) pull ln Z far
    from the line's; trimmed as DreamFit did -- the trim first, then the
    outlier test over what is left -- it is the line's again."""
    pytest.importorskip("aure.tools.posterior_tools")
    write_line_fit(tmp_path)
    sigma = 1 / math.sqrt(14)
    settled = gaussian_state([2.0], [sigma], ["a"], chains=9)
    draws = settled._chains.copy()
    draws[:250] = 3.0 + sigma * np.random.default_rng(2).standard_normal(
        draws[:250].shape
    )
    draws[:, 8] = 1.0 + 0.01 * np.random.default_rng(3).standard_normal(
        draws[:, 8].shape
    )
    logp = -7.0 * np.sum((draws - 2.0) ** 2, axis=2)
    state = _State(draws, logp, ["a"], trim=0.5, outliers=(8,))
    use_state(monkeypatch, state)

    evidence = read_evidence(tmp_path)

    assert state.calls == ["trim_portion", "mark_outliers at portion 0.5"]
    assert evidence is not None
    assert evidence["log_evidence"] == pytest.approx(LINE_LN_Z, abs=0.05)


def test_read_evidence_refuses_a_problem_that_no_longer_gives_the_chains_likelihood(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chain sampled y = 2x; the script now reads data 5% higher. The
    names still match, so only the likelihood at the chain's best point can
    tell -- and an ln Z of the old chain on the new data is about neither."""
    write_line_fit(tmp_path)
    script = tmp_path / "model.py"
    script.write_text(
        script.read_text(encoding="utf-8").replace("2 * x", "2.1 * x"), encoding="utf-8"
    )
    use_state(monkeypatch, gaussian_state([2.0], [1 / math.sqrt(14)], ["a"]))

    with pytest.raises(EvidenceError, match="model or data changed since the fit"):
        read_evidence(tmp_path)


def test_read_evidence_finds_the_chain_of_a_model_with_a_dot_in_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """bumps' loader drops the last suffix of the name it is given, so
    `cu_1.5nm` must not be handed over bare: bumps would look for `cu_1`."""
    pytest.importorskip("aure.tools.posterior_tools")
    write_line_fit(tmp_path)
    (tmp_path / "fit" / "line-chain.mc.gz").rename(
        tmp_path / "fit" / "cu_1.5nm-chain.mc.gz"
    )
    asked = use_state(monkeypatch, gaussian_state([2.0], [1 / math.sqrt(14)], ["a"]))

    assert read_evidence(tmp_path) is not None
    assert [str(Path(a).with_suffix("")) for a in asked] == [
        str(tmp_path / "fit" / "cu_1.5nm")
    ]


def test_read_evidence_refuses_a_chain_of_other_parameters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The draw's columns are the problem's parameters in order. Scored against
    a problem that names others, every draw lands at the wrong point and ln Z
    is a number about nothing."""
    write_line_fit(tmp_path)
    use_state(monkeypatch, gaussian_state([2.0], [0.3], ["b"]))

    with pytest.raises(EvidenceError, match="different parameters"):
        read_evidence(tmp_path)


def test_read_evidence_says_when_the_fit_left_no_problem_to_score_against(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_line_fit(tmp_path)
    (tmp_path / "model.py").unlink()
    use_state(monkeypatch, gaussian_state([2.0], [0.3], ["a"]))

    with pytest.raises(EvidenceError, match="neither fit/<model>.json nor model.py"):
        read_evidence(tmp_path)


@pytest.mark.filterwarnings("ignore:loadtxt")
def test_read_evidence_reports_a_chain_bumps_cannot_read(tmp_path: Path) -> None:
    write_line_fit(tmp_path)

    with pytest.raises(EvidenceError, match="line-chain.mc.gz could not be read"):
        read_evidence(tmp_path)


# --------------------------------------------------------------------------
# What the assessment says
# --------------------------------------------------------------------------


def test_check_warns_when_laplace_and_bridge_disagree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gap above 1 nat is AuRE's test that the posterior is not Gaussian, and
    then neither BIC nor the Laplace estimate should decide."""
    (tmp_path / "fit").mkdir()
    monkeypatch.setattr(
        "nr_workbench.fitting.assess.read_evidence", lambda _: evidence_block()
    )

    result = check(tmp_path, manifest())

    found = [f for f in result.findings if f.kind == "evidence-not-gaussian"]
    assert len(found) == 1
    assert found[0].severity == "warn"
    assert "6.7 nats" in found[0].message
    assert result.as_dict()["evidence"]["log_evidence"] == -482.9


def test_check_does_not_warn_for_a_gaussian_posterior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "fit").mkdir()
    block = evidence_block(laplace_bridge_gap=0.2, gaussian=True)
    monkeypatch.setattr("nr_workbench.fitting.assess.read_evidence", lambda _: block)

    kinds = [f.kind for f in check(tmp_path, manifest()).findings]

    assert "evidence-not-gaussian" not in kinds


def test_check_carries_on_when_the_evidence_cannot_be_computed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rest of the assessment does not depend on it."""
    (tmp_path / "fit").mkdir()

    def broken(_: Path) -> None:
        raise EvidenceError("line-chain.mc.gz could not be read: truncated")

    monkeypatch.setattr("nr_workbench.fitting.assess.read_evidence", broken)

    result = check(tmp_path, manifest())

    assert result.evidence is None
    assert result.bic is not None
    assert any(
        "No evidence was computed" in p and "truncated" in p for p in result.problems
    )


def test_the_note_records_the_evidence_with_its_trust() -> None:
    from nr_workbench.fitting.assess import Assessment

    text = as_markdown(
        Assessment(
            fit_id="f", chisq=1.2, n_free=2, n_points=100, evidence=evidence_block()
        )
    )

    assert "ln Z -482.90 +- 0.18 (bridge), Laplace -476.16" in text
    assert "provisional: the chains did not mix (split-R-hat 1.30)" in text


@pytest.mark.parametrize(
    ("overrides", "trust"),
    [
        ({"trusted": True, "converged": True}, "trusted"),
        ({}, "provisional: the chains did not mix (split-R-hat 1.30)"),
        (
            {"rhat_max": 1.05, "rhat_limit": 1.2, "n_unique": 120, "n_unique_min": 310},
            "provisional: too few distinct draws (120 of the 310 needed)",
        ),
        (
            {"rhat_max": 1.3, "rhat_limit": 1.2, "n_unique": 120, "n_unique_min": 310},
            "provisional: the chains did not mix (split-R-hat 1.30)",
        ),
        (
            {"converged": None, "rhat_max": None},
            "provisional: no convergence diagnostic for this draw",
        ),
        (
            {"converged": True, "error": 0.8},
            "provisional: the bridge error is +-0.80 nats",
        ),
        (
            {"converged": True, "method": "laplace", "error": None},
            "provisional: no bridge-sampling estimate",
        ),
    ],
)
def test_describe_evidence_says_why_an_estimate_is_provisional(
    overrides: dict[str, Any], trust: str
) -> None:
    """ "Provisional" alone does not tell a reader what to fix."""
    assert describe_evidence(evidence_block(**overrides))[1] == trust
