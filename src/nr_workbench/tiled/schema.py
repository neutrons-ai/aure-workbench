"""What nrw writes on Tiled, described: a JSON Schema for each spec.

Each node nrw writes on Tiled names its spec, a name and a version
(``context-run``, ``2``). Its schema is ``schemas/<set>/<name>-<version>.json``
beside this module: what the node is, what each field means, and the rules
for writing it, so that a program other than nrw can read it and add to it.
A schema set holds the schemas of the specs one kind of experiment node uses;
:data:`ISAAC` is the set of ``projects/isaac``.

Every schema allows fields it does not name: another program's, which a
write keeps.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

#: Where the schema sets are, one folder each.
SCHEMAS = Path(__file__).with_name("schemas")

#: The schema set of ``projects/isaac``.
ISAAC = "isaac"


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
