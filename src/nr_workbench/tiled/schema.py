"""What nrw writes on Tiled, described: a JSON Schema for each spec.

Each node nrw writes on Tiled names its spec, a name and a version
(``context-run``, ``2``). Its schema is ``schemas/<set>/<name>-<version>.json``
beside this module: what the node is, what each field means, and the rules
for writing it, so that a program other than nrw can read it and add to it.
A schema set holds the schemas of the specs one kind of experiment node uses:
:data:`ISAAC`, a project's under ``projects/isaac``, and :data:`NEUTRONS`, the
facility's under ``neutrons/<instrument>``. The node an experiment is under
picks its set (:func:`schema_set_for`).

Every schema allows fields it does not name: another program's, which a
write keeps. Each field of a :data:`NEUTRONS` schema says who may write it
(:data:`WRITERS`), and whether it is written once, when its record is made
(:data:`FIXED`).

nrw keeps each record in one form, the isaac set's with fields that set has
no place for (a measurement's name), and writes it in the form of the
experiment's set (:func:`as_written`): the neutrons set renames some of its
fields, keeps nrw's own bookkeeping apart under :data:`NR_WORKBENCH`, and
names each record's spec in a version of its own (:data:`FORMS`). A record is
read back by the spec it names (:func:`as_kept`), wherever it is.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Where the schema sets are, one folder each.
SCHEMAS = Path(__file__).with_name("schemas")

#: The schema set of a project's experiments, under ``projects/isaac``; and
#: of any node not named in :data:`SETS`.
ISAAC = "isaac"

#: The schema set of the facility's experiments, under ``neutrons/``.
NEUTRONS = "neutrons"

#: Each node experiments are under, and the schema set of the nodes nrw
#: writes in them.
SETS = {"projects/isaac": ISAAC, "neutrons": NEUTRONS}


#: The keyword of a field's schema that names who may write it: a program,
#: such as ``nr-workbench``; :data:`FACILITY`; or :data:`ANY_WRITER`. What the
#: field holds is its writers' too, unless a field within it names its own.
WRITERS = "x-writers"

#: The keyword of a field's schema that marks it written once, when its
#: record is made, and never changed.
FIXED = "x-fixed"

#: The writer that names the facility's own programs.
FACILITY = "facility"

#: The writer that names any program: of the values written, the last stays.
ANY_WRITER = "*"

#: How nrw names itself as a writer.
PROGRAM = "nr-workbench"


def schema_set_for(path: str) -> str:
    """The schema set of the experiment whose own node is *path*, such as
    ``neutrons/REF_L/IPTS-1``."""
    for under, schema_set in SETS.items():
        if path.startswith(f"{under}/"):
            return schema_set
    return ISAAC


#: The field under which a set other than isaac keeps nrw's own bookkeeping
#: on a record, apart from the fields any program reads.
NR_WORKBENCH = "nr_workbench"


@dataclass(frozen=True)
class Form:
    """How a schema set writes one of the records nrw keeps.

    Attributes:
        spec: The spec the record names in the set.
        renamed: Each field the set names otherwise: nrw's name, and the set's.
        apart: Each of nrw's fields the set keeps under :data:`NR_WORKBENCH`,
            and its key there.
        added: Fields the set writes that nrw does not keep, with their value.
        unwritten: Fields nrw keeps that the set leaves to another program:
            nrw never writes them there, and takes what that program wrote.
        left_out: Fields nrw keeps that the set has no place for: never
            written there, nor read from there.
    """

    spec: tuple[str, str]
    renamed: Mapping[str, str] = field(default_factory=dict)
    apart: Mapping[str, str] = field(default_factory=dict)
    added: Mapping[str, Any] = field(default_factory=dict)
    unwritten: tuple[str, ...] = ()
    left_out: tuple[str, ...] = ()


#: A catalog record's own count of its edits, and the time of the last: nrw's
#: alone, which no other program keeps.
_EDITS = {"rev": "rev", "updated_at": "updated_at"}

#: A fit's provenance as nrw records it: its line in the project's fit index
#: (which ``sample`` and the digests repeat), its stack, its log of changes,
#: its manifest, and the version of nrw that wrote it.
_FIT_APART = {
    **{
        name: name
        for name in (
            "index",
            "sample",
            "run_key",
            "inputs_digest",
            "data_digest",
            "script_sha256",
            "stack",
            "changes",
            "manifest",
        )
    },
    "nr_workbench": "version",
}

#: How each set writes each record nrw keeps, by the record's spec in nrw's
#: form. A set or a spec not named writes it as nrw keeps it.
FORMS: dict[str, dict[tuple[str, str], Form]] = {
    # A measurement's name came after the set's schemas: they stay as they are.
    # Its segment count is the catalog's alone in either set: on a facility's
    # node, the facility's record of each run holds it.
    ISAAC: {
        ("context-run", "2"): Form(("context-run", "2"), left_out=("name", "segments"))
    },
    NEUTRONS: {
        ("context-run", "2"): Form(
            ("context-measurement", "1"),
            renamed={"measurement": "measurement_type"},
            apart=_EDITS,
            added={"written_by": "nr-workbench"},
            # The facility's record of the run says them.
            unwritten=("title", "start_time"),
            left_out=("segments",),
        ),
        ("context-sample", "2"): Form(
            ("context-sample", "3"),
            renamed={"fits_to_perform": "analysis_plan"},
            apart=_EDITS,
            added={"written_by": "nr-workbench"},
        ),
        ("analysis-fit", "3"): Form(("analysis-fit", "4"), apart=_FIT_APART),
    },
}

#: Each form, by the spec it names: how a node that names it is read.
_BY_SPEC = {form.spec: form for forms in FORMS.values() for form in forms.values()}


def spec_in(spec: tuple[str, str], schema_set: str) -> tuple[str, str]:
    """The spec a record nrw keeps as *spec* names in *schema_set*."""
    form = FORMS.get(schema_set, {}).get(spec)
    return form.spec if form is not None else spec


def unwritten(spec: tuple[str, str], schema_set: str) -> tuple[str, ...]:
    """The fields of a record nrw keeps as *spec* that *schema_set* leaves
    to another program (:attr:`Form.unwritten`)."""
    form = FORMS.get(schema_set, {}).get(spec)
    return form.unwritten if form is not None else ()


def never_written(spec: tuple[str, str], schema_set: str) -> tuple[str, ...]:
    """The fields of a record nrw keeps as *spec* that nrw never writes in
    *schema_set*: those it leaves to another program
    (:attr:`Form.unwritten`), and those it has no place for
    (:attr:`Form.left_out`)."""
    form = FORMS.get(schema_set, {}).get(spec)
    return form.unwritten + form.left_out if form is not None else ()


def as_written(
    spec: tuple[str, str], fields: Mapping[str, Any], schema_set: str
) -> dict[str, Any]:
    """*fields* of a record nrw keeps as *spec*, as *schema_set* writes them.

    Some of a record's fields alone may be given: a fit's curation, written
    over the rest of it (:func:`written_over`).
    """
    form = FORMS.get(schema_set, {}).get(spec)
    if form is None:
        return dict(fields)
    out: dict[str, Any] = {}
    apart: dict[str, Any] = {}
    for name, value in fields.items():
        if name in form.apart:
            apart[form.apart[name]] = value
        else:
            out[form.renamed.get(name, name)] = value
    if apart:
        out[NR_WORKBENCH] = apart
    return {**out, **form.added}


def written_over(there: Mapping[str, Any], fields: Mapping[str, Any]) -> dict:
    """A node's metadata once *fields*, as :func:`as_written` gives them, are
    written over *there*, what it holds: each field given replaces its own,
    one under :data:`NR_WORKBENCH` too, and every other stays."""
    out = {**there, **fields}
    held, given = there.get(NR_WORKBENCH), fields.get(NR_WORKBENCH)
    if isinstance(held, Mapping) and isinstance(given, Mapping):
        out[NR_WORKBENCH] = {**held, **given}
    return out


def as_kept(specs: Iterable[Any], metadata: Mapping[str, Any]) -> dict[str, Any]:
    """A node's *metadata* as nrw keeps the record, read by the spec of
    *specs*, those the node names, that one of the sets writes (as
    ``(name, version)``, a spec of the client's, or a revision's dict);
    *metadata* as it is when it names none."""
    form = next(
        (_BY_SPEC[named] for named in map(_named, specs) if named in _BY_SPEC), None
    )
    if form is None:
        return dict(metadata)
    renamed = {theirs: ours for ours, theirs in form.renamed.items()}
    apart = {theirs: ours for ours, theirs in form.apart.items()}
    kept: dict[str, Any] = {}
    for name, value in metadata.items():
        if name == NR_WORKBENCH and apart and isinstance(value, Mapping):
            kept.update(
                {apart[key]: held for key, held in value.items() if key in apart}
            )
        elif name not in form.added and name not in form.left_out:
            kept[renamed.get(name, name)] = value
    return kept


def _named(spec: Any) -> tuple[Any, Any]:
    """A spec as ``(name, version)``, whichever way it is given."""
    if isinstance(spec, Mapping):
        return spec.get("name"), spec.get("version")
    if isinstance(spec, tuple) and not hasattr(spec, "name"):
        return spec[0], spec[1]
    return getattr(spec, "name", None), getattr(spec, "version", None)


def schema_of(spec: tuple[str, str], schema_set: str = ISAAC) -> dict[str, Any]:
    """The JSON Schema of *spec*, a name and a version, in *schema_set*.

    Raises:
        KeyError: The set has no schema of *spec*.
    """
    return _read(schema_set, *spec)


@functools.cache
def _read(schema_set: str, name: str, version: str) -> dict[str, Any]:
    path = SCHEMAS / schema_set / f"{name}-{version}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise KeyError(f"{schema_set} has no schema of {name} {version}") from None


def not_nrws(
    spec: tuple[str, str],
    written: Mapping[str, Any],
    held: Mapping[str, Any],
    schema_set: str = ISAAC,
) -> list[str]:
    """How writing *written* over *held*, what a node of *spec* holds, would
    break who may write what in *schema_set*: one line for each field nrw may
    not write, and for each fixed field it would change; empty when it keeps
    to both, and for a schema that names no writers."""
    return sorted(_not_nrws(schema_of(spec, schema_set), written, held))


def _not_nrws(
    schema: Mapping[str, Any],
    written: Mapping[str, Any],
    held: Mapping[str, Any],
    within: str = "",
) -> list[str]:
    """:func:`not_nrws` against *schema*, a schema or one of its fields',
    for the fields *within* names the place of."""
    fields = schema.get("properties")
    found: list[str] = []
    for name, value in written.items():
        field = fields.get(name) if isinstance(fields, Mapping) else None
        if not isinstance(field, Mapping):
            # A field no schema names is the program's that adds it.
            continue
        writers = field.get(WRITERS)
        where = f"{within}{name}"
        if writers is not None and not {PROGRAM, ANY_WRITER} & set(writers):
            found.append(f"{where}: written by {', '.join(writers)} alone")
        elif field.get(FIXED) and name in held and held[name] != value:
            found.append(
                f"{where}: fixed at {held[name]!r}, which nrw would change to {value!r}"
            )
        elif isinstance(value, Mapping):
            there = held.get(name)
            found += _not_nrws(
                field, value, there if isinstance(there, Mapping) else {}, f"{where}."
            )
    return found


def problems(
    spec: tuple[str, str], metadata: Any, schema_set: str = ISAAC
) -> list[str]:
    """How *metadata* breaks the schema of *spec*: one line each, naming the
    field; empty when it keeps it."""
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(schema_of(spec, schema_set))
    return sorted(
        f"{'.'.join(str(part) for part in error.absolute_path) or 'the node'}: "
        f"{error.message}"
        for error in validator.iter_errors(metadata)
    )
