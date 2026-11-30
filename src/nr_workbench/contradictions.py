"""Where a spec disagrees with what the data already said.

Four skills carry the same Red Flag in four wordings --- *"a form contradicting
`amplitude.trajectory`"*, *"a freed parameter contradicting
`template.implied_change`"*, *"freeing an SLD when `template.implied_change`
says `thickness`, or vice versa"*, *"choosing a constraint form that
contradicts `template.implied_change`"*. Both sides are machine-readable: the
assessment writes those fields, the spec declares the form and the paths. Until
now nothing compared them.

The same shape recurs elsewhere. Roughness larger than half the layer it bounds
is stated in four skills and checked in none. A fitted SLD outside the range of
anything the sample could be made of is stated in four and checked in none.
Counting the restatements, roughly a dozen distinct rules across the skill set
are the same handful of comparisons written out again for a different context.

Two design rules, both learned from the reconciler:

**Bound it, do not check it.** Roughness coherence is tested on the *declared
ranges*, not the fitted values. The supplementary material for the real
analysis puts it exactly: *"A range permitting sigma > t/4 guarantees the fit
can go there, and it will."* Catching it after the fit is catching it too late.

**Silence on absence.** A missing assessment, an unstated material, a
constraint on a path with no declared range --- none of these is a
contradiction. A checker that fires on incompleteness fires on every project
mid-beamtime, and then nobody reads it.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any

#: Roughness may not exceed this fraction of the thinnest layer it bounds.
#: Half is the conventional rule and the one four skills state; the real
#: analysis derived a stricter sigma_top + sigma_bot <= t and found the
#: conventional form still admitted a layer that vanished into its own
#: interfaces, so both are checked and the pair is the stronger of the two.
ROUGHNESS_FRACTION = 0.5

#: How far outside a material's plausible SLD range a value may sit before it
#: is worth mentioning, in 1e-6 A^-2. Reduction and fitting both wander a
#: little; a real mismatch is a whole unit or more.
SLD_SLACK = 0.15

#: How far a pinned thickness or roughness may sit from the stack's own
#: declaration before the two are describing different structures. Carrying a
#: measured value forward moves a number by a few percent; a factor of two is
#: not a refinement of the stack, it is a disagreement with it.
PIN_DRIFT_FACTOR = 2.0

#: Which constraint forms assert what about a trajectory's shape.
_FORM_SHAPE = {
    "linear_in_time": "monotonic",
    "linear_in_index": "monotonic",
    "exponential": "monotonic",
    "logistic": "sigmoidal",
}

#: Which parameter attribute each implied change corresponds to.
_IMPLIED_ATTRIBUTE = {"thickness": "thickness", "sld_contrast": "rho"}


@dataclass
class Contradiction:
    """One disagreement between a spec and the evidence.

    Attributes:
        kind: A short slug.
        severity: ``info``, ``warn``, or ``blocker``.
        message: What disagrees, in a sentence.
        subject: The path, layer or form it concerns.
        evidence: Where the other side of the disagreement came from.
    """

    kind: str
    severity: str
    message: str
    subject: str | None = None
    evidence: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return the JSON form."""
        return {
            "kind": self.kind,
            "severity": self.severity,
            "subject": self.subject,
            "message": self.message,
            "evidence": self.evidence,
        }


@dataclass
class Report:
    """Everything the comparison found.

    Attributes:
        spec: The spec checked.
        contradictions: What disagrees.
    """

    spec: str
    contradictions: list[Contradiction] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Return the JSON form."""
        return {
            "schema": "nrw-contradictions/1",
            "spec": self.spec,
            "contradictions": [c.as_dict() for c in self.contradictions],
        }

    @property
    def worst(self) -> str:
        """The highest severity present, or ``ok``."""
        for level in ("blocker", "warn"):
            if any(c.severity == level for c in self.contradictions):
                return level
        return "ok"


def check(
    spec: Any,
    *,
    name: str = "",
    tnr: dict[str, Any] | None = None,
    fitted: dict[str, float] | None = None,
) -> Report:
    """Compare a spec against the assessment and, when present, its results.

    Args:
        spec: A validated :class:`ModelSpec`.
        name: What to call it in the report.
        tnr: An ``nrw-tnr-assessment/1`` payload, if one exists.
        fitted: Best-fit values by refl1d parameter name, if the fit has run.

    Returns:
        The contradictions found.
    """
    report = Report(spec=name or getattr(spec, "name", "") or "spec")
    report.contradictions.extend(_form_against_trajectory(spec, tnr))
    report.contradictions.extend(_paths_against_implied_change(spec, tnr))
    report.contradictions.extend(_constraint_on_a_flat_run(spec, tnr))
    report.contradictions.extend(_roughness_coherence(spec))
    report.contradictions.extend(_sld_within_material(spec, fitted))
    report.contradictions.extend(_pins_against_the_stack(spec))
    return report


def _constraints(spec: Any) -> list[Any]:
    """The spec's constraints, or an empty list."""
    return list(getattr(spec, "constraints", None) or [])


def _amplitude(tnr: dict[str, Any] | None) -> dict[str, Any]:
    """The assessment's amplitude block, or an empty mapping."""
    return (tnr or {}).get("amplitude") or {}


def _form_against_trajectory(
    spec: Any, tnr: dict[str, Any] | None
) -> list[Contradiction]:
    """A constraint form that asserts a shape the data does not have."""
    trajectory = _amplitude(tnr).get("trajectory")
    if trajectory not in {"monotonic", "sigmoidal", "non-monotonic"}:
        return []

    found = []
    for constraint in _constraints(spec):
        form = getattr(constraint, "form", None)
        shape = _FORM_SHAPE.get(str(form))
        if shape is None:
            continue
        if trajectory == "non-monotonic":
            found.append(
                Contradiction(
                    kind="form-contradicts-trajectory",
                    severity="warn",
                    subject=str(form),
                    message=(
                        f"The constraint uses {form}, which forces a "
                        f"{shape} trajectory, but the assessment read a(t) as "
                        "non-monotonic. A single monotonic form cannot "
                        "describe a change that reverses."
                    ),
                    evidence="amplitude.trajectory = non-monotonic",
                )
            )
        elif shape != trajectory:
            found.append(
                Contradiction(
                    kind="form-contradicts-trajectory",
                    severity="warn",
                    subject=str(form),
                    message=(
                        f"The constraint uses {form}, which asserts a {shape} "
                        f"trajectory, but the assessment read a(t) as "
                        f"{trajectory}."
                    ),
                    evidence=f"amplitude.trajectory = {trajectory}",
                )
            )
    return found


def _paths_against_implied_change(
    spec: Any, tnr: dict[str, Any] | None
) -> list[Contradiction]:
    """Varying an SLD when the template says thickness, or the reverse.

    Judged over the whole spec, not per constraint. A spec routinely carries
    one constraint per quantity --- the real promoted tNR fit has
    ``linear_in_time`` on ``Cu.thickness`` and another on ``CuOx.rho`` --- and
    checking them separately flags the rho one for ignoring a template that
    the thickness one honours. The question is whether the implied change is
    varied *anywhere*, not whether every constraint varies it.
    """
    template = (tnr or {}).get("template") or {}
    implied = template.get("implied_change")
    wanted = _IMPLIED_ATTRIBUTE.get(str(implied))
    if wanted is None:
        return []

    constraints = _constraints(spec)
    if not constraints:
        return []

    attributes = {
        str(path).rsplit(".", 1)[-1]
        for constraint in constraints
        for path in (getattr(constraint, "paths", None) or [])
        if "." in str(path)
    }
    if wanted in attributes or not attributes:
        return []

    other = "rho" if wanted == "thickness" else "thickness"
    if other not in attributes:
        return []

    return [
        Contradiction(
            kind="freed-parameter-contradicts-template",
            severity="warn",
            subject=", ".join(sorted(attributes)),
            message=(
                f"No constraint varies a {wanted}, but the assessment's "
                f"template implies a {implied} change. "
                + (
                    "An oscillatory template has nodes, and a uniform SLD "
                    "change cannot produce them."
                    if wanted == "thickness"
                    else "A one-sign template is an overall reflectivity "
                    "change, which a thickness alone does not give."
                )
            ),
            evidence=f"template.implied_change = {implied}",
        )
    ]


def _constraint_on_a_flat_run(
    spec: Any, tnr: dict[str, Any] | None
) -> list[Contradiction]:
    """A trajectory fitted through a series that did not detectably change."""
    variogram = (tnr or {}).get("variogram") or {}
    if not variogram.get("flat"):
        return []
    if not _constraints(spec):
        return []
    return [
        Contradiction(
            kind="constraint-on-a-flat-run",
            severity="warn",
            message=(
                "The assessment found the variogram flat -- no detectable "
                "change -- yet the spec constrains a trajectory through the "
                "series. Fitting a trend to noise produces one."
            ),
            evidence="variogram.flat = true",
        )
    ]


def _roughness_coherence(spec: Any) -> list[Contradiction]:
    """Declared ranges that let a layer vanish into its own interfaces.

    Checked on the ranges rather than the fitted values, because a range
    permitting it guarantees the fit will go there. The real failure was an
    oxide whose two interfaces summed to 1.55x its own thickness, so its
    nominal SLD was never attained anywhere in the profile --- and the
    roughness responsible had never been declared as a parameter at all, so it
    sat at whatever the scaffold wrote.

    Each stack a state or series is built from is checked with the ranges that
    apply in those groups: a state's own stack when it declares one. A path
    with several ranges there is checked at their widest.
    """
    stacks = [(layers, groups) for layers, groups in spec.stacks() if groups]
    several = len(stacks) > 1
    found = []
    for layers, groups in stacks:
        where = f" in the stack of {', '.join(groups)}" if several else ""
        found.extend(_roughness_in(list(layers), _ranges_in(spec, groups), where))
    return found


def _ranges_in(spec: Any, groups: list[str]) -> dict[str, tuple[float, float]]:
    """The declared bounds of each path, from the parameters that apply in any
    of *groups*: those with no ``in``, and those whose ``in`` names one."""
    declared: dict[str, tuple[float, float]] = {}
    for parameter in getattr(spec, "parameters", None) or []:
        targets = getattr(parameter, "in_", None)
        named = {entry.partition("#")[0] for entry in targets} if targets else None
        if named is not None and not named.intersection(groups):
            continue
        bounds = _bounds_of(parameter)
        if bounds is None:
            continue
        path = str(getattr(parameter, "path", ""))
        if path in declared:
            low, high = declared[path]
            bounds = (min(low, bounds[0]), max(high, bounds[1]))
        declared[path] = bounds
    return declared


def _roughness_in(
    layers: list[Any], declared: dict[str, tuple[float, float]], where: str
) -> list[Contradiction]:
    """:func:`_roughness_coherence` for one stack; *where* names it in the
    message when the spec has several."""
    if len(layers) < 2:
        return []
    found = []
    for index, layer in enumerate(layers):
        name = getattr(layer, "name", "")
        # The ambient (first) and substrate (last) have no thickness.
        if index == 0 or index == len(layers) - 1:
            continue
        thickness = _low(
            declared.get(f"{name}.thickness"), getattr(layer, "thickness", 0.0)
        )
        if not thickness:
            continue

        top = _high(declared.get(f"{name}.roughness"), getattr(layer, "roughness", 0.0))
        below = layers[index + 1]
        bottom = _high(
            declared.get(f"{getattr(below, 'name', '')}.roughness"),
            getattr(below, "roughness", 0.0),
        )

        if top + bottom > thickness:
            found.append(
                Contradiction(
                    kind="roughness-swallows-layer",
                    severity="warn",
                    subject=name,
                    message=(
                        f"{name}'s interfaces{where} may sum to "
                        f"{top + bottom:g} A against a minimum thickness of "
                        f"{thickness:g} A, so "
                        f"{name}'s nominal SLD may be attained nowhere in the "
                        "profile and its thickness and SLD stop being separable. "
                        "That is either a layer being erased, or a deliberate "
                        "three-parameter parametrisation of a graded profile -- "
                        "which is a normal tool for a diffuse electrochemical "
                        "interface. Say which in the note, and if it is the "
                        "second, report the SLD profile and the invariant "
                        "d x drho rather than the slab numbers."
                    ),
                    evidence=(
                        f"max sigma_top {top:g} + max sigma_bottom {bottom:g} "
                        f"> min thickness {thickness:g}"
                    ),
                )
            )
        elif top > ROUGHNESS_FRACTION * thickness:
            found.append(
                Contradiction(
                    kind="roughness-exceeds-half-thickness",
                    severity="info",
                    subject=f"{name}.roughness",
                    message=(
                        f"{name}'s roughness{where} may reach {top:g} A "
                        f"against a minimum thickness of {thickness:g} A. "
                        "Past half, "
                        f"{name} is no longer interpretable as a slab: it is a "
                        "parametrisation of a graded SLD profile, which is fine "
                        "as long as the profile rather than the thickness is what "
                        "gets reported."
                    ),
                    evidence=f"{top:g} > {ROUGHNESS_FRACTION} x {thickness:g}",
                )
            )
    return found


def _sld_within_material(
    spec: Any, fitted: dict[str, float] | None
) -> list[Contradiction]:
    """A fitted SLD outside anything the layer's material could be.

    Only checked against the range the spec itself declares for that path, so
    it never invents a materials opinion: if nobody said what the layer is
    made of, nothing is claimed about where its SLD may sit.
    """
    if not fitted:
        return []

    ranges: dict[str, tuple[float, float]] = {}
    for parameter in getattr(spec, "parameters", None) or []:
        path = str(getattr(parameter, "path", ""))
        if not path.endswith(".rho"):
            continue
        bounds = _bounds_of(parameter)
        if bounds is not None:
            ranges[path.rsplit(".", 1)[0]] = bounds

    found = []
    for name, value in sorted(fitted.items()):
        layer = _layer_of(name)
        if layer is None or not name.endswith("rho"):
            continue
        bounds = ranges.get(layer)
        if bounds is None:
            continue
        low, high = bounds
        if low - SLD_SLACK <= value <= high + SLD_SLACK:
            continue
        found.append(
            Contradiction(
                kind="sld-outside-material-range",
                severity="warn",
                subject=name,
                message=(
                    f"{name} fitted to {value:.4g}, outside the "
                    f"[{low:g}, {high:g}] the spec declares for {layer}. "
                    "Either the range is wrong or the layer is not the "
                    "material it is named after."
                ),
                evidence=f"declared range [{low:g}, {high:g}]",
            )
        )
    return found


def _pins_against_the_stack(spec: Any) -> list[Contradiction]:
    """A pinned value that disagrees with the stack the spec displays.

    A pin is a bound of zero width, so the module's rule applies to it: bound
    it, do not check it afterwards. The stack is the structure a reader sees ---
    it is what ``model.md`` renders and what anyone judging the model reads ---
    so a pin far from it means the readable description and the fitted model are
    two different structures, and only one of them is in front of the reader.

    This exists because that gap can open without anybody typing a wrong
    number. A generator bug pinned every ``fixed: true`` parameter to 1.0
    (``bool`` subclasses ``int``), so a spec declaring a 31.2 A Ti layer at rho
    -1.88 fitted a 1 A layer at rho +1.0. Twelve fits chased the unfittable
    result, and the number was on screen the whole time as an unremarkable ``1``
    in a Start column. The bug is fixed and tested; this is the check that would
    have named it in one line.

    Carrying a measured value forward is normal and moves a number by a few
    percent, so only a real disagreement is reported: past
    :data:`PIN_DRIFT_FACTOR` for a length, past :data:`SLD_SLACK` for an SLD.
    Silence on absence --- a pin on a path the stack does not describe claims
    nothing.

    A pin is compared with the stack of each state it applies in: a state's
    own stack when it declares one. A pin agreeing with the stack it is fitted
    in is not contradicted by another stack that state was never built from.
    """
    materials = getattr(spec, "materials", None) or {}
    several = sum(1 for _, groups in spec.stacks() if groups) > 1

    found = []
    for parameter in getattr(spec, "parameters", None) or []:
        pinned = _pinned_value(parameter)
        if pinned is None:
            continue
        path = str(getattr(parameter, "path", ""))
        if "." not in path:
            continue
        owner, attr = path.rsplit(".", 1)

        for layer, groups in _layers_pinned(spec, parameter, owner):
            if attr in {"thickness", "roughness"}:
                declared = getattr(layer, attr, None)
                if not declared or not pinned:
                    continue
                ratio = max(pinned / declared, declared / pinned)
                if ratio <= PIN_DRIFT_FACTOR:
                    continue
                unit, what = "A", attr
            elif attr == "rho":
                material = materials.get(getattr(layer, "material_key", owner))
                declared = getattr(material, "rho", None) if material else None
                if declared is None or abs(pinned - declared) <= SLD_SLACK:
                    continue
                unit, what = "1e-6/A2", "SLD"
            else:
                continue

            stack = f"the stack of {', '.join(groups)}" if several else "the stack"
            found.append(
                Contradiction(
                    kind="pin-contradicts-stack",
                    severity="warn",
                    subject=path,
                    message=(
                        f"{path} is pinned at {pinned:g} {unit} while {stack} "
                        f"declares {declared:g}. The fit will use the pin and every "
                        f"table a reader sees will show the stack, so the {what} "
                        "being modelled is not the one being described. If the pin "
                        "is the value you mean -- a result carried forward from an "
                        "earlier fit, say -- put it in the stack too, so the "
                        "structure on the page is the structure being fitted."
                    ),
                    evidence=f"pinned {pinned:g} vs stack {declared:g}",
                )
            )
    return found


def _layers_pinned(
    spec: Any, parameter: Any, owner: str
) -> list[tuple[Any, list[str]]]:
    """The layer a pin sets in each stack it applies in, and the groups there.

    A pin with no ``in`` applies wherever the layer is; one with ``in`` only in
    the groups it names.
    """
    targets = getattr(parameter, "in_", None)
    named = {entry.partition("#")[0] for entry in targets} if targets else None
    found = []
    for layers, groups in spec.stacks():
        reached = [g for g in groups if named is None or g in named]
        layer = next((x for x in layers if getattr(x, "name", "") == owner), None)
        if layer is not None and reached:
            found.append((layer, reached))
    return found


def _pinned_value(parameter: Any) -> float | None:
    """What a pinned parameter will hold during the fit, or None if it is free.

    Mirrors ``resolve._create_free``: ``fixed: 42`` pins to 42, ``fixed: true``
    pins to ``value``. The ``bool`` test comes first because ``bool`` subclasses
    ``int`` --- the trap this whole check exists to catch.
    """
    fixed = getattr(parameter, "fixed", None)
    if fixed in (None, False):
        return None
    if not isinstance(fixed, bool) and isinstance(fixed, int | float):
        return float(fixed)
    value = getattr(parameter, "value", None)
    return float(value) if value is not None else None


def _bounds_of(parameter: Any) -> tuple[float, float] | None:
    """A parameter's declared bounds, from ``range`` or ``value`` plus ``pm``."""
    limits = getattr(parameter, "range", None)
    if limits and len(limits) == 2:
        return float(limits[0]), float(limits[1])
    value, pm = getattr(parameter, "value", None), getattr(parameter, "pm", None)
    if value is not None and pm:
        return float(value) - float(pm), float(value) + float(pm)
    return None


def _low(bounds: tuple[float, float] | None, fallback: float) -> float:
    """The smallest a quantity may be."""
    return float(bounds[0]) if bounds else float(fallback or 0.0)


def _high(bounds: tuple[float, float] | None, fallback: float) -> float:
    """The largest a quantity may be."""
    return float(bounds[1]) if bounds else float(fallback or 0.0)


def _layer_of(parameter_name: str) -> str | None:
    """The layer a refl1d parameter name refers to.

    Names look like ``run218386 CuOx rho`` or ``CuOx rho``; the layer is the
    token before the attribute.
    """
    tokens = re.split(r"\s+", parameter_name.strip())
    return tokens[-2] if len(tokens) >= 2 else None


def matches(path: str, patterns: list[str]) -> bool:
    """Whether a parameter path is covered by any constraint pattern.

    Args:
        path: A path such as ``CuOx.thickness``.
        patterns: Constraint paths, globs allowed.

    Returns:
        True if any pattern matches.
    """
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)
