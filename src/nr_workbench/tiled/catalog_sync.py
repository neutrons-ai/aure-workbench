"""The catalog kept in step with Tiled: by ``nrw serve`` while it runs, and
by ``nrw tiled sync``.

A check reads the experiment's ``context/`` on Tiled, and works out where
each catalog record stands (:mod:`nr_workbench.tiled.sync`). What changed
here only is pushed at once, signed and logged, unless it changed on Tiled in
the moment since it was read. What changed on Tiled is offered, not taken:
:meth:`CatalogSync.pull` takes it when the person asks, with each conflict as
they resolved it, field by field.

An experiment whose catalog Tiled does not hold yet is shared only when the
person asks (:meth:`CatalogSync.share`): its first push makes every record
readable by everyone on the experiment.

Each check also reads what Tiled holds of the experiment's reduced files, into
the manifest (:mod:`nr_workbench.tiled.manifest`), and says how many
measurements are new here, rebuilt here, or reduced again since pulled. The
page lists them (:meth:`CatalogSync.data`) and pulls those the person ticks
(:meth:`CatalogSync.pull_data`), as ``nrw tiled pull --data --run`` does.

A background thread checks every :data:`CHECK_SECONDS` while a page is open,
and soon after each save. It runs only on a server bound to this machine that
may write, with a Tiled server and an IPTS set: it reads and writes Tiled with
the person's login. When Tiled cannot be reached, or the login has lapsed,
the status says so, and what was saved here is pushed once it can be.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nr_workbench.experiment.changelog import (
    EXPERIMENT_RECORD,
    HOW_PULL,
    run_record,
    sample_record,
)

_LOG = logging.getLogger(__name__)

#: Seconds between checks while someone has a page open.
CHECK_SECONDS = 60.0

#: Seconds after the last page asked before checking stops.
IDLE_AFTER = 600.0

#: A check asked for within this long of the last one is answered by it.
FRESH_SECONDS = 5.0

#: The overall states, as the indicator names them.
OFF = "off"
LOGIN = "login"
OFFLINE = "offline"
UNSHARED = "unshared"
IN_SYNC = "in-sync"
UPDATES = "updates"
CONFLICTS = "conflicts"


class SyncRefused(Exception):
    """What the person asked cannot be done as it is; the message says why."""


class NotSetUp(SyncRefused):
    """No IPTS: nothing on Tiled to sync with."""


class SecondReduction(SyncRefused):
    """A pull would copy a measurement's second reduction beside the one
    here: nothing was copied, until the person says so.

    Attributes:
        warned: What it would copy beside what, a line per measurement.
    """

    def __init__(self, warned: list[str]) -> None:
        super().__init__(
            "The data folder would then hold two reductions of a measurement: "
            + "; ".join(warned)
            + ". Nothing was copied."
        )
        self.warned = warned


class CatalogSync:
    """The catalog and Tiled, kept in step.

    Args:
        root: The project.
        enabled: Whether this server may read and write Tiled: bound to this
            machine and writable.
        autostart: Start the background thread on the first status asked.
        clock: Seconds, for the idle and freshness rules; injectable for tests.
        on_pulled: Called with the samples a pull touched, as soon as the
            catalog holds what it took: their samples/ is to be written,
            whatever becomes of the rest of the pull.
    """

    def __init__(
        self,
        root: Path,
        *,
        enabled: bool,
        autostart: bool = True,
        clock: Callable[[], float] = time.monotonic,
        on_pulled: Callable[[list[str]], None] | None = None,
    ) -> None:
        self.root = Path(root)
        self.enabled = enabled
        self.autostart = autostart
        self.clock = clock
        self.on_pulled = on_pulled
        self._lock = threading.Lock()
        # Pulls of reduced files, one at a time; apart from the checks, which
        # must never wait on a download.
        self._pull_lock = threading.Lock()
        self._start_lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._asked = clock()
        self._checked: float | None = None
        self._status: dict[str, Any] = _status(
            OFFLINE if enabled else OFF,
            "Not checked yet." if enabled else "This server does not sync with Tiled.",
        )

    # ------------------------------------------------------------------
    # What the page asks
    # ------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """The last check's outcome; and keep checking while it is asked."""
        self._asked = self.clock()
        self._start()
        return dict(self._status)

    def notify(self) -> None:
        """Check soon: something was saved here."""
        self._asked = self.clock()
        self._start()
        self._wake.set()

    # ------------------------------------------------------------------
    # A look, and a check
    # ------------------------------------------------------------------

    def look(self) -> Look:
        """Where each record stands against Tiled, read without writing
        anything, here or there.

        Raises:
            NotSetUp: No IPTS.
            TiledSyncError: Tiled could not be read.
        """
        from nr_workbench.experiment.store import ParquetCatalogStore
        from nr_workbench.tiled.analysis import ANALYSIS_TREE
        from nr_workbench.tiled.context import read_remote
        from nr_workbench.tiled.fit_sync import base_of, fit_states, held_back
        from nr_workbench.tiled.server import library, talking
        from nr_workbench.tiled.sync import SyncBase, states

        tiled = self._connect()
        with talking(tiled.url, library()):
            remote = read_remote(tiled.experiment, path=tiled.path)
            remote_fits = read_remote(tiled.experiment, ANALYSIS_TREE, path=tiled.path)
        catalog = ParquetCatalogStore.for_project(self.root).load()
        base = SyncBase(self.root, tiled.where)
        fits_base = base_of(self.root, tiled.address)
        fits = fit_states(self.root, remote_fits, fits_base.load())
        return Look(
            where=tiled.where,
            shared=remote.node is not None,
            found=states(catalog, remote, base.load(), base.revs()) + fits,
            held=held_back(fits, fits_base),
        )

    def check(self, *, force: bool = False) -> dict[str, Any]:
        """Read Tiled, push what changed here only, and say where each
        record stands. A failure is said, not raised.

        Args:
            force: Check even when the last check is fresh. A check under
                way is never waited for: its outcome is the answer.
        """
        return self._checking(force=force, share=False)

    def share(self) -> dict[str, Any]:
        """Check, and push the whole catalog if Tiled holds none of it yet."""
        return self._checking(force=True, share=True)

    def _checking(self, *, force: bool, share: bool) -> dict[str, Any]:
        if not self.enabled:
            return dict(self._status)
        fresh = (
            self._checked is not None and self.clock() - self._checked < FRESH_SECONDS
        )
        if (fresh and not force) or not self._lock.acquire(blocking=False):
            return dict(self._status)
        from nr_workbench.tiled.server import LoginNeeded, NoServer, TiledSyncError

        try:
            self._status = self._check(share)
        except (NoServer, NotSetUp) as exc:
            self._status = _status(OFF, str(exc))
        except LoginNeeded as exc:
            self._status = _status(LOGIN, str(exc))
        except TiledSyncError as exc:
            self._status = _status(OFFLINE, str(exc))
        except Exception as exc:  # noqa: BLE001 - one failed check must not end syncing
            _LOG.exception("Checking the catalog against Tiled")
            self._status = _status(OFFLINE, f"{type(exc).__name__}: {exc}")
        finally:
            self._checked = self.clock()
            self._lock.release()
        return dict(self._status)

    def _check(self, share: bool) -> dict[str, Any]:
        from nr_workbench.experiment.store import ParquetCatalogStore
        from nr_workbench.tiled.context import read_remote
        from nr_workbench.tiled.server import library, talking
        from nr_workbench.tiled.sync import (
            YOURS,
            SyncBase,
            agreed,
            held,
            here_revs,
            states,
        )

        tiled = self._connect()
        with talking(tiled.url, library()):
            data = self._data(tiled)
            catalog = ParquetCatalogStore.for_project(self.root).load()
            remote = read_remote(tiled.experiment, path=tiled.path)
            if remote.node is None and not share:
                return _status(
                    UNSHARED,
                    "Tiled holds no catalog of this experiment yet. Shared, "
                    "every record here can be read by everyone on the experiment.",
                    data=data,
                )
            base = SyncBase(self.root, tiled.where)
            found = states(catalog, remote, base.load(), base.revs())
            yours = {s.name for s in found if s.state == YOURS}
            if yours:
                alike = _push(self.root, tiled, remote, catalog, yours)
                base.record(alike, None, here_revs(catalog))
                remote = read_remote(tiled.experiment, path=tiled.path)
            found = states(catalog, remote, base.load(), base.revs())
            base.record(agreed(found), held(catalog, remote), here_revs(catalog))
            return _summary(
                states(catalog, remote, base.load(), base.revs())
                + self._check_fits(tiled),
                data=data,
            )

    def _check_fits(self, tiled: _Tiled, *, share: bool = False) -> list[Any]:
        """Push each fit changed here only, keep the base of what is alike,
        and say where each fit stands. A fit starred before this checkout
        began to sync, and not on Tiled, is pushed only with *share*."""
        from nr_workbench.tiled.analysis import ANALYSIS_TREE
        from nr_workbench.tiled.context import ANALYSIS, read_remote
        from nr_workbench.tiled.fit_sync import (
            base_of,
            fit_states,
            held_back,
            keep_agreed,
            push_fits,
        )
        from nr_workbench.tiled.sync import YOURS

        base = base_of(self.root, tiled.address)
        remote = read_remote(tiled.experiment, ANALYSIS_TREE, path=tiled.path)
        found = fit_states(self.root, remote, base.load())
        kept = set() if share else set(held_back(found, base))
        yours = {s.name for s in found if s.state == YOURS} - kept
        if yours:
            base.record(
                push_fits(
                    self.root,
                    tiled.experiment,
                    remote,
                    yours,
                    ipts=tiled.ipts,
                    path=tiled.path,
                    url=tiled.url,
                    pushed_as=tiled.pushed_as,
                    where=f"{tiled.address}/{ANALYSIS}",
                )
            )
            remote = read_remote(tiled.experiment, ANALYSIS_TREE, path=tiled.path)
        if share:
            base.record({}, held_back=[])
        return keep_agreed(self.root, tiled.address, remote)

    def share_fits(self) -> dict[str, Any]:
        """Push the fits starred before this checkout began to sync, which
        a check holds back until the person shares them."""
        if not self.enabled:
            raise SyncRefused(self._status["message"])
        from nr_workbench.tiled.server import library, talking

        with self._lock:
            tiled = self._connect()
            with talking(tiled.url, library()):
                self._check_fits(tiled, share=True)
            self._checked = None
        return self.check(force=True)

    # ------------------------------------------------------------------
    # The reduced files
    # ------------------------------------------------------------------

    def data(
        self, *, reduction: str | None = None, combined: bool | None = None
    ) -> dict[str, Any]:
        """What Tiled holds of the experiment's reduced files, measurement by
        measurement, against the data folder, as ``nrw tiled data --json``
        lists it; each measurement with its catalog record's ``include`` and
        ``rev``.

        Args:
            reduction: The reduction to list (``partial`` or
                ``autoreduction``); ``[tiled.pull]``'s when ``None``, and a
                measurement's files here say which.
            combined: Whether its combined file counts; ``[tiled.pull]``'s
                when ``None``.

        Raises:
            SyncRefused: The server does not sync, or the project's settings
                or catalog cannot be read.
            TiledSyncError: Tiled could not be read.
        """
        if not self.enabled:
            raise SyncRefused(self._status["message"])
        import click

        from nr_workbench.tiled.server import library, talking

        tiled = self._connect()
        with talking(tiled.url, library()):
            try:
                return self._listing(tiled, reduction=reduction, combined=combined)
            except click.ClickException as exc:
                raise SyncRefused(exc.message) from None

    def pull_data(
        self,
        runs: Collection[int],
        *,
        reduction: str | None = None,
        combined: bool | None = None,
        replace_rebuilt: bool = False,
        yes: bool = False,
    ) -> dict[str, Any]:
        """Pull the measurements *runs* are of into the data folder, as
        ``nrw tiled pull --data --run`` does: each file it lacks copied, each
        of an earlier reduction replaced, and with *replace_rebuilt* each
        rebuilt from the monitor moved to ``.rebuilt/``; each sample's copy
        unchanged since nrw copied it follows. The catalog is not applied
        here: the page's poller applies a sample whose files changed.

        Returns:
            ``said``, what the pull said, line by line, and ``status``, a
            check's after it.

        Raises:
            SecondReduction: It would copy a measurement's second reduction,
                and *yes* is not given; nothing was copied.
            SyncRefused: The server does not sync, the data folder is not one
                nrw can write, or Tiled holds none of the runs' files.
            TiledSyncError: Tiled could not be read, or a file not copied;
                the message says what was copied before it.
        """
        if not self.enabled:
            raise SyncRefused(self._status["message"])
        import click

        from nr_workbench.commands.tiled_cmd import _pull_folder, _pull_measurements
        from nr_workbench.tiled.server import library, talking

        said: list[str] = []

        def say(message: str = "", **_style: Any) -> None:
            said.append(message)

        def confirm(warned: list[str]) -> None:
            raise SecondReduction(warned)

        folder, why = _pull_folder(self.root, None)
        if folder is None:
            raise SyncRefused(why)
        with self._pull_lock:
            tiled = self._connect(data_sources=True)
            with talking(tiled.url, library()):
                try:
                    _pull_measurements(
                        self.root,
                        tiled.experiment,
                        folder,
                        tiled.path,
                        tiled.address,
                        runs=tuple(runs),
                        reduction=reduction,
                        combined=combined,
                        replace_rebuilt=replace_rebuilt,
                        dry_run=False,
                        yes=yes,
                        say=say,
                        confirm=confirm,
                    )
                except click.ClickException as exc:
                    raise SyncRefused(exc.message) from None
            self._checked = None
        return {"said": said, "status": self.check(force=True)}

    def _listing(
        self,
        tiled: _Tiled,
        *,
        reduction: str | None = None,
        combined: bool | None = None,
    ) -> dict[str, Any]:
        from nr_workbench.commands.tiled_cmd import data_listing
        from nr_workbench.experiment.model import RunKey
        from nr_workbench.experiment.store import ParquetCatalogStore

        found = data_listing(
            self.root,
            tiled.experiment,
            tiled.address,
            reduction=reduction,
            combined=combined,
        )
        catalog = ParquetCatalogStore.for_project(self.root).load()
        for measurement in found["measurements"]:
            entry = catalog.runs.get(RunKey(measurement["run"]))
            measurement["include"] = entry.include if entry is not None else True
            measurement["rev"] = entry.rev if entry is not None else 0
        return found

    def _data(self, tiled: _Tiled) -> dict[str, Any]:
        """How many measurements Tiled holds that are new here, rebuilt here,
        or reduced again since pulled, an excluded one not counted; the
        manifest refreshed on the way. A failure is said in it, not raised:
        the catalog's check goes on."""
        import click

        from nr_workbench.tiled.manifest import NEW, RE_REDUCED_SINCE, REBUILT_HERE

        try:
            found = self._listing(tiled)
        except click.ClickException as exc:
            return {"error": exc.message}
        except Exception as exc:  # noqa: BLE001 - the catalog's check goes on
            _LOG.warning("Reading the reduced files on Tiled: %s", exc)
            return {"error": f"The reduced files on Tiled could not be read: {exc}"}
        used = [m for m in found["measurements"] if m["include"]]
        return {
            "new": sum(m["state"] == NEW for m in used),
            "rebuilt": sum(m["state"] == REBUILT_HERE for m in used),
            "re_reduced": sum(m["state"] == RE_REDUCED_SINCE for m in used),
        }

    # ------------------------------------------------------------------
    # Taking Tiled's changes
    # ------------------------------------------------------------------

    def pull(
        self,
        choices: Mapping[str, Mapping[str, str]],
        *,
        only: Collection[str] | None = None,
        seen: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Take every record changed on Tiled only; write every record
        changed on both sides in different fields as the two merge; and each
        conflict the person resolved, as they chose. What then differs from
        Tiled is pushed.

        Once the catalog holds what was taken, nothing is raised: a push
        that fails after it is said in ``push_error``, and the samples the
        pull touched are handed to *on_pulled* at once.

        Args:
            choices: By record name, by conflicting field, ``here`` or
                ``tiled``. A conflict not resolved in every one of its
                fields is left.
            only: Take these records alone; every one offered when ``None``.
            seen: By record name, by field, Tiled's value as the person saw
                it when they chose ``tiled``. A record whose value on Tiled
                is no longer that is left.

        Returns:
            ``pulled`` and ``pushed`` (record names), ``left`` (the
            conflicts left), ``samples`` (the samples the pull touched, for
            samples/ to be written), ``push_error``, and the ``status``
            after it.

        Raises:
            SyncRefused: The server does not sync, there is no IPTS, or the
                catalog's rules refuse what Tiled holds; nothing was taken.
            TiledSyncError: Tiled could not be read; nothing was taken.
        """
        if not self.enabled:
            raise SyncRefused(self._status["message"])
        from nr_workbench.experiment.model import CatalogValidationError, RecordConflict
        from nr_workbench.experiment.store import ParquetCatalogStore
        from nr_workbench.tiled.context import read_remote
        from nr_workbench.tiled.server import library, talking
        from nr_workbench.tiled.sync import SyncBase, agreed, held, here_revs, states

        with self._lock:
            tiled = self._connect()
            store = ParquetCatalogStore.for_project(self.root)
            base = SyncBase(self.root, tiled.where)
            with talking(tiled.url, library()):
                remote = read_remote(tiled.experiment, path=tiled.path)
            catalog = store.load()
            found = states(catalog, remote, base.load(), base.revs())
            if only is not None:
                found = [s for s in found if s.name in set(only)]
            targets, left = _targets(found, choices, seen or {})
            changes = _changes(catalog, remote, targets)
            pulled = sorted(n for n, t in targets.items() if t["writes_here"])
            try:
                stored = (
                    store.update(
                        runs=changes["runs"],
                        samples=changes["samples"],
                        experiment=changes["experiment"],
                        how=HOW_PULL,
                        origins=changes["origins"],
                    )
                    if pulled
                    else catalog
                )
            except (CatalogValidationError, RecordConflict) as exc:
                raise SyncRefused(
                    f"Nothing was taken: {exc} Check again, then pull."
                ) from None
            if pulled and self.on_pulled is not None:
                self.on_pulled(changes["touched"])
            to_push = {n for n, t in targets.items() if t["writes_tiled"]}
            fits_to_push: set[str] = set()
            push_error = None
            try:
                with talking(tiled.url, library()):
                    taken, fits_left, fits_to_push, remote_fits = self._take_fits(
                        tiled, choices, only, seen or {}
                    )
                    pulled = sorted([*pulled, *taken])
                    left = [*left, *fits_left]
                    if to_push:
                        _push(self.root, tiled, remote, stored, to_push)
                        remote = read_remote(tiled.experiment, path=tiled.path)
                    base.record(
                        agreed(states(stored, remote, {})),
                        held(stored, remote),
                        here_revs(stored),
                    )
                    fits = self._pushed_fits(tiled, fits_to_push, remote_fits)
                    self._status = _summary(
                        states(stored, remote, base.load(), base.revs()) + fits
                    )
            except Exception as exc:  # noqa: BLE001 - taken already: the rest is said
                _LOG.exception("Taking fits, or pushing what a pull merged")
                push_error = f"{exc}"
                self._status = _status(
                    OFFLINE,
                    f"Taken from Tiled; what was to go back could not be pushed: {exc}",
                )
            self._checked = self.clock()
        return {
            "pulled": pulled,
            "pushed": sorted([*to_push, *fits_to_push]) if push_error is None else [],
            "left": left,
            "samples": changes["touched"],
            "push_error": push_error,
            "status": dict(self._status),
        }

    def _take_fits(
        self,
        tiled: _Tiled,
        choices: Mapping[str, Mapping[str, str]],
        only: Collection[str] | None,
        seen: Mapping[str, Mapping[str, Any]],
    ) -> tuple[list[str], list[str], set[str], Any]:
        """Take each fit's parts changed on Tiled, merged, or as resolved:
        the fits taken, those left, those whose merge is to be pushed, and
        ``analysis/`` as it was read, which the push of the merges checks
        against. A fit only on Tiled is not taken here: :meth:`rebuild` does
        that."""
        from nr_workbench.provenance.curation import CurationRefused
        from nr_workbench.tiled.analysis import ANALYSIS_TREE
        from nr_workbench.tiled.context import read_remote
        from nr_workbench.tiled.fit_sync import base_of, fit_states, take, tiled_fits

        remote = read_remote(tiled.experiment, ANALYSIS_TREE, path=tiled.path)
        found = [
            s
            for s in fit_states(
                self.root, remote, base_of(self.root, tiled.address).load()
            )
            if s.here is not None and (only is None or s.name in set(only))
        ]
        targets, left = _targets(found, choices, seen)
        promotions = tiled_fits(remote).promotions
        taken = []
        for name, target in targets.items():
            if not target["writes_here"]:
                continue
            try:
                if take(self.root, name, target["fields"], promotions.get(name, {})):
                    left.append(name)
            except CurationRefused as exc:
                _LOG.warning("Taking %s from Tiled: %s", name, exc)
                left.append(name)
                continue
            taken.append(name)
        to_push = {
            name
            for name, target in targets.items()
            if target["writes_tiled"] and name not in left
        }
        return taken, left, to_push, remote

    def _pushed_fits(self, tiled: _Tiled, names: set[str], remote: Any) -> list[Any]:
        """Push the fits *names* names against ``analysis/`` as the pull read
        it (*remote*), keep the base, and say where each fit stands."""
        from nr_workbench.tiled.analysis import ANALYSIS_TREE
        from nr_workbench.tiled.context import ANALYSIS, read_remote
        from nr_workbench.tiled.fit_sync import base_of, keep_agreed, push_fits

        base = base_of(self.root, tiled.address)
        if names:
            base.record(
                push_fits(
                    self.root,
                    tiled.experiment,
                    remote,
                    names,
                    ipts=tiled.ipts,
                    path=tiled.path,
                    url=tiled.url,
                    pushed_as=tiled.pushed_as,
                    where=f"{tiled.address}/{ANALYSIS}",
                )
            )
            remote = read_remote(tiled.experiment, ANALYSIS_TREE, path=tiled.path)
        return keep_agreed(self.root, tiled.address, remote)

    def rebuild(self, fit_id: str) -> dict[str, Any]:
        """Rebuild here one fit only Tiled holds, as ``nrw tiled pull
        --fits`` does, when the person asks.

        Raises:
            SyncRefused: The server does not sync, or Tiled holds no such fit.
            TiledSyncError: Tiled could not be read.
        """
        if not self.enabled:
            raise SyncRefused(self._status["message"])
        from nr_workbench.tiled.analysis import ANALYSIS_TREE
        from nr_workbench.tiled.context import read_remote
        from nr_workbench.tiled.fit_sync import rebuild
        from nr_workbench.tiled.server import library, talking

        with self._lock:
            tiled = self._connect()
            with talking(tiled.url, library()):
                remote = read_remote(tiled.experiment, ANALYSIS_TREE, path=tiled.path)
                try:
                    built = rebuild(self.root, remote, fit_id)
                except LookupError as exc:
                    raise SyncRefused(str(exc)) from None
        status = self.check(force=True)
        return {
            "rebuilt": [fit.fit_id for fit in built if not fit.here],
            "written": [path for fit in built for path in fit.written],
            "status": status,
        }

    # ------------------------------------------------------------------
    # The background thread
    # ------------------------------------------------------------------

    def _start(self) -> None:
        if not (self.enabled and self.autostart):
            return
        with self._start_lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(
                target=self._loop, name="nrw-tiled-sync", daemon=True
            )
            self._thread.start()

    def _loop(self) -> None:
        while True:
            self._wake.wait(CHECK_SECONDS)
            self._wake.clear()
            if self.clock() - self._asked > IDLE_AFTER:
                continue
            self.check(force=True)

    def _connect(self, *, data_sources: bool = False) -> _Tiled:
        from nr_workbench.project.config import load_config
        from nr_workbench.tiled.context import CONTEXT
        from nr_workbench.tiled.server import (
            TiledSyncError,
            connect,
            experiment_node,
            identity,
            library,
            server,
            talking,
        )

        ipts = load_config(self.root).ipts
        if not ipts:
            raise NotSetUp("nrw.toml names no IPTS, so no experiment on Tiled.")
        chosen = server(self.root)
        client = connect(self.root, data_sources=data_sources)
        path = chosen.experiment_path(ipts)
        with talking(chosen.url, library()):
            experiment = experiment_node(client, path)
            if experiment is None:
                raise TiledSyncError(
                    f"{path} is not on {chosen.url}, or not shared with this login."
                )
            pushed_as = identity(client)
        return _Tiled(
            experiment=experiment,
            ipts=ipts,
            path=path,
            url=chosen.url,
            address=chosen.address(ipts),
            where=f"{chosen.address(ipts)}/{CONTEXT}",
            pushed_as=pushed_as,
        )


@dataclass(frozen=True)
class Look:
    """Where each record stands, as one read of Tiled found it.

    Attributes:
        where: ``context/``'s address.
        shared: Whether Tiled holds a catalog of this experiment at all.
        found: Each record's state (:func:`nr_workbench.tiled.sync.states`),
            then each fit's (:func:`nr_workbench.tiled.fit_sync.fit_states`).
        held: The fits starred before this checkout began to sync, not on
            Tiled: kept back until shared.
    """

    where: str
    shared: bool
    found: list[Any]
    held: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Tiled:
    """The experiment on Tiled, as one check reaches it."""

    experiment: Any
    ipts: str
    path: str
    url: str
    address: str
    where: str
    pushed_as: str | None


def _push(
    root: Path, tiled: _Tiled, remote: Any, catalog: Any, names: set[str]
) -> dict[str, dict[str, Any]]:
    """Push the records *names* names, each left that changed on Tiled since
    *remote* was read; what Tiled now holds as here, by name."""
    from nr_workbench.tiled.context import facility_runs, plan_experiment, plan_push
    from nr_workbench.tiled.context import records_of as records
    from nr_workbench.tiled.data import reduced_by_run
    from nr_workbench.tiled.sync import push_catalog

    # Read before the records are planned: the listing of reduced files is
    # long, and the moment between the push's plan and its write is short.
    reduced = reduced_by_run(tiled.experiment)
    planned = plan_push(
        [
            record
            for record in records(
                catalog,
                ipts=tiled.ipts,
                node=tiled.path,
                reduced=reduced,
                runs_there=facility_runs(remote),
            )
            if record.path in names
        ],
        remote,
    )
    _, alike, _ = push_catalog(
        root,
        tiled.experiment,
        remote,
        planned,
        plan_experiment(catalog, remote) if EXPERIMENT_RECORD in names else None,
        catalog,
        ipts=tiled.ipts,
        path=tiled.path,
        url=tiled.url,
        pushed_as=tiled.pushed_as,
        where=tiled.where,
        unless_moved=True,
    )
    return alike


def _status(state: str, message: str, **more: Any) -> dict[str, Any]:
    return {
        "state": state,
        "message": message,
        "checked_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "updates": [],
        "conflicts": [],
        "records": {},
        "rebuild": [],
        "share_fits": [],
        "data": None,
        **more,
    }


def _summary(found: list[Any], *, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """The status a check ends with: each record's state, what Tiled's
    updates change, and each conflict's fields, here, on Tiled, and as both
    last agreed; and *data*, how the reduced files on Tiled stand here."""
    from nr_workbench.tiled.fit_sync import PREFIX
    from nr_workbench.tiled.sync import BOTH, CONFLICT, THEIRS, YOURS

    # A fit here alone that a check left unpushed: starred before this
    # checkout began to sync, kept back until shared.
    share_fits = [
        s.name.removeprefix(PREFIX)
        for s in found
        if s.state == YOURS and s.tiled is None and s.name.startswith(PREFIX)
    ]
    only_on_tiled = [
        s.name.removeprefix(PREFIX)
        for s in found
        if s.state == THEIRS and s.here is None and s.name.startswith(PREFIX)
    ]
    found = [s for s in found if s.name.removeprefix(PREFIX) not in only_on_tiled]
    updates = [
        {
            "name": s.name,
            "state": s.state,
            "fields": [
                {
                    "name": field,
                    "here": (s.here or {}).get(field),
                    "tiled": (s.tiled or {}).get(field),
                }
                for field in (
                    s.changed_tiled
                    or sorted(set(s.tiled or {}) - _same(s.here, s.tiled))
                )
            ],
        }
        for s in found
        if s.state in (THEIRS, BOTH)
    ]
    conflicts = [
        {
            "name": s.name,
            "fields": [
                {
                    "name": field,
                    "here": (s.here or {}).get(field),
                    "tiled": (s.tiled or {}).get(field),
                    "base": (s.base or {}).get(field),
                }
                for field in s.conflicts
            ],
        }
        for s in found
        if s.state == CONFLICT
    ]
    state = CONFLICTS if conflicts else UPDATES if updates else IN_SYNC
    message = {
        CONFLICTS: f"{len(conflicts)} record(s) changed both here and on Tiled.",
        UPDATES: f"{len(updates)} record(s) changed on Tiled.",
        IN_SYNC: "The catalog and Tiled say the same.",
    }[state]
    return _status(
        state,
        message,
        updates=updates,
        conflicts=conflicts,
        records={s.name: s.state for s in found},
        rebuild=only_on_tiled,
        share_fits=share_fits,
        data=data,
    )


def _same(here: Mapping[str, Any] | None, tiled: Mapping[str, Any] | None) -> set[str]:
    mine, theirs = here or {}, tiled or {}
    return {field for field in theirs if mine.get(field) == theirs.get(field)}


def _targets(
    found: list[Any],
    choices: Mapping[str, Mapping[str, str]],
    seen: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """What each record pulled is to become, and the conflicts left.

    Each target holds the record's ``fields``, and whether writing them
    changes it here (``writes_here``) and on Tiled (``writes_tiled``).
    """
    from nr_workbench.tiled.sync import BOTH, CONFLICT, THEIRS

    targets: dict[str, dict[str, Any]] = {}
    left: list[str] = []
    for s in found:
        if s.state == THEIRS and s.tiled is not None:
            fields = dict(s.tiled)
        elif s.state == BOTH and s.merged is not None:
            fields = {f: s.merged.get(f) for f in s.tiled or {}}
        elif s.state == CONFLICT:
            picked = choices.get(s.name) or {}
            shown = seen.get(s.name) or {}
            resolved = all(picked.get(f) in ("here", "tiled") for f in s.conflicts)
            # Tiled's value, chosen as the person saw it, and no other.
            current = all(
                picked[f] != "tiled" or shown.get(f) == (s.tiled or {}).get(f)
                for f in s.conflicts
                if f in picked
            )
            if not (resolved and current):
                left.append(s.name)
                continue
            fields = {}
            for f in s.tiled or {}:
                if f in s.conflicts:
                    side = s.here if picked[f] == "here" else s.tiled
                elif f in s.changed_here:
                    side = s.here
                else:
                    side = s.tiled
                fields[f] = (side or {}).get(f)
        else:
            continue
        targets[s.name] = {
            "fields": fields,
            "writes_here": s.here is None
            or any(s.here.get(f) != v for f, v in fields.items()),
            "writes_tiled": any((s.tiled or {}).get(f) != v for f, v in fields.items()),
        }
    return targets, left


def _changes(
    catalog: Any, remote: Any, targets: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """The catalog edits that make each record its target, who pushed what
    each takes from Tiled, and the samples they touch."""
    from nr_workbench.experiment.model import (
        STEADY,
        CatalogValidationError,
        ExperimentChange,
        RunChange,
        RunKey,
        SampleChange,
    )
    from nr_workbench.tiled.context import EXPERIMENT, RUNS, SAMPLES
    from nr_workbench.tiled.pull import signed_fields

    on_tiled: dict[str, tuple[Any, Mapping[str, Any]]] = {}
    for (container, key), fields in remote.records.items():
        if container == SAMPLES:
            sample_id = str(fields.get("sample_id") or key)
            on_tiled[sample_record(sample_id)] = (sample_id, fields)
        elif container == RUNS and isinstance(fields.get("run"), int):
            try:
                run = RunKey(fields["run"], fields.get("kind") or STEADY)
            except CatalogValidationError:
                continue
            on_tiled[run_record(run)] = (run, fields)
    experiment = remote.metadata.get(EXPERIMENT)
    runs, samples, origins = [], [], {}
    touched: set[str] = set()
    change_experiment = None
    for name, target in targets.items():
        if not target["writes_here"]:
            continue
        fields = dict(target["fields"])
        if name == EXPERIMENT_RECORD:
            change_experiment = ExperimentChange(catalog.experiment.rev, fields)
            origins[name] = signed_fields(
                experiment if isinstance(experiment, Mapping) else {}
            )
            continue
        key, there = on_tiled[name]
        origins[name] = signed_fields(there)
        if name.startswith("samples/"):
            entry = catalog.samples.get(key)
            samples.append(SampleChange(key, entry.rev if entry else 0, fields))
            touched.add(key)
        else:
            entry = catalog.runs.get(key)
            runs.append(RunChange(key, entry.rev if entry else 0, fields))
            touched.update(
                s
                for s in (entry.sample_id if entry else None, fields.get("sample_id"))
                if s
            )
    return {
        "runs": runs,
        "samples": samples,
        "experiment": change_experiment,
        "origins": origins,
        "touched": sorted(touched),
    }
