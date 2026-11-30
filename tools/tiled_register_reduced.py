#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["tiled[client]==0.2.18"]
# ///
"""Register a folder's steady-state angle files on Tiled, where nrw pulls them.

An angle file is one per-segment file the REF_L reduction writes:
``REFL_<run>_<segment>_<subrun>_partial.txt`` or
``REFL_<run>_<segment>_<subrun>_autoreduction.dat``. Combined curves and every
other file in the folder are left out. Only the folder itself is read, not its
subfolders.

Each file becomes a ``bytes`` node named as the file, with no metadata, in
``<experiments>/IPTS-<n>/autoreduction/`` -- the layout ``nrw tiled pull
--data`` reads. ``<experiments>`` is ``projects/isaac`` unless
``TILED_EXPERIMENT_PATH`` or ``--experiments`` names another node.
``autoreduction/`` is made when it is missing. Everything made is given the
experiment node's access tags.

The experiment's node must exist, unless ``--create-experiment`` is given:
then a missing one is made with its parent's access tags, as the workflows
repository's producers make a proposal's node (``access_tags=[project]``),
so access to it is the same as to the project. The node is read back once
made, and when the server did not keep its tags nothing is registered in it.
This script cannot remove a node it made.

This is external registration, as in the workflows repository's generic
producer: nothing is uploaded. Each node points at the file's absolute path,
so the Tiled server must see the file at that same path, inside storage it is
configured to read, and the file must stay there. A file whose name is on
Tiled already is left alone, so running the script again registers only the
new files.

Without ``--register`` nothing is written: the script lists what it would
register.

The IPTS is read from the folder's path (``/SNS/REF_L/IPTS-37740/...``);
``--ipts`` gives it when the path names none.

Authentication: ``TILED_API_KEY`` when set, otherwise the Tiled client's own
login, which it asks for at the terminal and remembers. Registering needs the
``create:node`` and ``register`` scopes on the experiment.

The Tiled client must be 0.2.18, the server's version: a server keeps only
access tags sent as its own version sends them. ``uv run`` installs it:

    uv run tools/tiled_register_reduced.py \\
        /SNS/REF_L/IPTS-37740/shared/autoreduce/new_reduction
    uv run tools/tiled_register_reduced.py \\
        /SNS/REF_L/IPTS-37740/shared/autoreduce/new_reduction --register
    uv run tools/tiled_register_reduced.py \\
        /SNS/REF_L/IPTS-37740/shared/autoreduce/new_reduction --register \\
        --create-experiment
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

DEFAULT_URL = "https://tiled.ornl.gov"
DEFAULT_EXPERIMENTS = "projects/isaac"
AUTOREDUCTION = "autoreduction"
MIMETYPE = "application/octet-stream"

ANGLE_FILE = re.compile(
    r"REFL_(?P<run>[0-9]+)_(?P<segment>[0-9]+)_(?P<subrun>[0-9]+)"
    r"_(?P<suffix>partial\.txt|autoreduction\.dat)"
)
IPTS_PART = re.compile(r"IPTS-[0-9]+")


def is_angle_file(name: str) -> bool:
    """Whether *name* is exactly a name the reduction writes for one segment.

    The numbers are rebuilt from their integer values, so a name with leading
    zeros, which nrw does not read as a reduced file, is not registered.
    """
    match = ANGLE_FILE.fullmatch(name)
    if match is None:
        return False
    run, segment, subrun = (int(match[key]) for key in ("run", "segment", "subrun"))
    return name == f"REFL_{run}_{segment}_{subrun}_{match['suffix']}"


def ipts_of(folder: Path) -> str | None:
    """The last ``IPTS-<n>`` part of *folder*'s path, or ``None``."""
    found = [part for part in folder.parts if IPTS_PART.fullmatch(part)]
    return found[-1] if found else None


def normalize_ipts(text: str) -> str | None:
    """``IPTS-12345`` for ``IPTS-12345``, ``ipts-12345`` or ``12345``."""
    match = re.fullmatch(r"(?:IPTS-)?([0-9]+)", text.strip(), flags=re.IGNORECASE)
    return f"IPTS-{int(match[1])}" if match else None


def tags_of(node) -> list[str]:
    """The access tags *node* carries, as nrw reads them.

    A 0.2.18 server sends them as ``access_blob: {"tags": ...}``, a later one
    as ``access_tags``. A ``user:`` or ``service:`` tag marks a node as its
    maker's alone and is not one to give anything else.
    """
    attributes = node.item.get("attributes", {})
    tags = attributes.get("access_tags")
    if tags is None:
        blob = attributes.get("access_blob")
        tags = blob.get("tags") if isinstance(blob, dict) else None
    return [
        tag
        for tag in tags or ()
        if isinstance(tag, str) and not tag.startswith(("user:", "service:"))
    ]


def register_file(parent, path: Path, tags: list[str]) -> None:
    """Make *path* a ``bytes`` node in *parent*, named as the file."""
    from tiled.structures.bytes import BytesStructure
    from tiled.structures.core import StructureFamily
    from tiled.structures.data_source import Asset, DataSource, Management
    from tiled.utils import ensure_uri

    data_source = DataSource(
        structure_family=StructureFamily.bytes,
        structure=BytesStructure(),
        mimetype=MIMETYPE,
        management=Management.external,
        assets=[
            Asset(
                data_uri=ensure_uri(path),
                is_directory=False,
                parameter="data_uri",
                size=path.stat().st_size,
            )
        ],
    )
    parent.new(
        StructureFamily.bytes,
        [data_source],
        key=path.name,
        metadata={},
        access_tags=tags,
    )


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("folder", type=Path, help="The folder of reduced files.")
    parser.add_argument(
        "--ipts", help="The experiment, when the folder's path names none."
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("TILED_URL", DEFAULT_URL),
        help=f"The Tiled server (TILED_URL, or {DEFAULT_URL}).",
    )
    parser.add_argument(
        "--experiments",
        default=os.environ.get("TILED_EXPERIMENT_PATH", DEFAULT_EXPERIMENTS),
        help=(
            "The node the experiments are under "
            f"(TILED_EXPERIMENT_PATH, or {DEFAULT_EXPERIMENTS})."
        ),
    )
    parser.add_argument(
        "--register",
        action="store_true",
        help="Register the files. Without it, nothing is written.",
    )
    parser.add_argument(
        "--create-experiment",
        action="store_true",
        help="Make the experiment's node, with its parent's tags, when it is missing.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """List the folder's angle files, and register them with ``--register``.

    Returns:
        0 when every angle file is on Tiled or would be registered; 1 when
        nothing could be done, or a file could not be registered.
    """
    args = parse_args(argv)
    folder = args.folder.expanduser().resolve()
    if not folder.is_dir():
        print(f"{folder} is not a folder.")
        return 1

    ipts = normalize_ipts(args.ipts) if args.ipts else ipts_of(folder)
    if ipts is None:
        given = (
            f"--ipts {args.ipts} is not an IPTS"
            if args.ipts
            else (f"{folder} names no IPTS-<n>")
        )
        print(f"{given}: give it as --ipts IPTS-12345.")
        return 1

    angle_files, symlinks, others = [], [], 0
    for path in sorted(folder.iterdir(), key=lambda item: item.name):
        if not is_angle_file(path.name):
            others += 1
        elif path.is_symlink():
            symlinks.append(path)
        elif path.is_file():
            angle_files.append(path)
        else:
            others += 1
    for path in symlinks:
        print(f"Skipped, a symbolic link: {path}")
    if not angle_files:
        print(f"No angle files in {folder}.")
        return 1

    import httpx
    from tiled.client import from_uri
    from tiled.structures.core import StructureFamily

    url = args.url.rstrip("/")
    experiments = args.experiments.strip("/")
    experiment_path = f"{experiments}/{ipts}"
    registered: list[Path] = []
    try:
        client = from_uri(url, api_key=os.environ.get("TILED_API_KEY") or None)
        try:
            experiment = client[experiment_path]
        except KeyError:
            experiment = None
        if experiment is None and not args.create_experiment:
            print(
                f"{url}/{experiment_path} is not there, or not shared with you. "
                "Give --create-experiment to make it."
            )
            return 1
        if experiment is None:
            try:
                parent = client[experiments]
            except KeyError:
                print(f"{url}/{experiments} is not there, or not shared with you.")
                return 1
            tags, autoreduction = tags_of(parent), None
            if not tags:
                print(
                    f"{experiments} carries no access tags to give the experiment: "
                    "a node made with none is its maker's alone. Nothing was made."
                )
                return 1
        else:
            tags = tags_of(experiment)
            try:
                autoreduction = experiment[AUTOREDUCTION]
            except KeyError:
                autoreduction = None
        if (
            autoreduction is not None
            and autoreduction.structure_family != StructureFamily.container
        ):
            print(f"{experiment_path}/{AUTOREDUCTION} is not a container.")
            return 1

        there = set(autoreduction.keys()) if autoreduction is not None else set()
        to_register = [path for path in angle_files if path.name not in there]
        print(f"Server:      {url}")
        if experiment is None:
            print(f"Experiment:  {experiment_path}, not there: to make")
        print(f"Destination: {experiment_path}/{AUTOREDUCTION}/, tags {tags}")
        print(f"Folder:      {folder}")
        print(
            f"Angle files: {len(angle_files)}, {len(angle_files) - len(to_register)} "
            f"on Tiled already; other files left out: {others}"
        )
        if not to_register:
            return 0
        if not args.register:
            if experiment is None:
                print(f"  would make {experiment_path}, tags {tags}")
            for path in to_register:
                print(f"  would register {path.name}")
            print(f"--register would register {len(to_register)} file(s).")
            return 0

        if experiment is None:
            parent.create_container(ipts, metadata={}, access_tags=tags)
            # Read back from the server: what the client returns from making
            # it holds the tags it sent, not the ones the server kept.
            try:
                experiment = client[experiment_path]
            except KeyError:
                print(
                    f"Made {experiment_path}, but this login cannot read it back, "
                    "so it does not carry the tags it was given. Nothing was "
                    "registered. Only an admin of the server can remove it."
                )
                return 1
            held = tags_of(experiment)
            if not set(tags) <= set(held):
                print(
                    f"Made {experiment_path} WITHOUT the tags it was given ({tags}): "
                    f"it has {held or 'none'}. Nothing was registered. Only an "
                    "admin of the server can remove it."
                )
                return 1
            tags = held
            print(f"Made {experiment_path}, tags {held}")
        if autoreduction is None:
            autoreduction = experiment.create_container(
                AUTOREDUCTION, metadata={}, access_tags=tags
            )
            print(f"Made {experiment_path}/{AUTOREDUCTION}/")
        for path in to_register:
            register_file(autoreduction, path, tags)
            registered.append(path)
            print(f"  registered {path.name}")
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text.strip()[:500]
        print(f"{url} refused: {exc.response.status_code} {detail}")
        print(
            f"{len(registered)} file(s) were registered before it; run again for the rest."
        )
        return 1
    except httpx.HTTPError as exc:
        print(f"{url} did not answer: {exc}")
        print(
            f"{len(registered)} file(s) were registered before it; run again for the rest."
        )
        return 1
    print(f"Registered {len(registered)} file(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
