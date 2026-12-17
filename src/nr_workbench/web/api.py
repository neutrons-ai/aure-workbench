"""The JSON API, mirroring :class:`~nr_workbench.web.project.ProjectData` 1:1.

Every route here is a one-line call onto ``ProjectData`` plus error mapping.
That is deliberate: an agent debugging a plot should be able to ``curl`` the
exact bytes the browser received, and the only way that stays true is if the
API adds nothing of its own.

Errors come back as ``{"error": ...}`` with an honest status code rather than
an HTML traceback, because the primary consumer is a script.
"""

from __future__ import annotations

from typing import Any

from flask import Blueprint, current_app, jsonify, request
from werkzeug.exceptions import HTTPException

from nr_workbench.bounded import Bounded, Busy, TimedOut
from nr_workbench.web.project import ProjectData

#: Reads of Tiled for a fit page: a slow server answers 504 rather than hold
#: the page.
TILED_READS = Bounded(slots=2, timeout=30.0, name="nrw-tiled-history", what="Tiled")

#: The catalog's checks and pulls against Tiled: apart from the reads above,
#: so that a page's checks never hold a history read back.
SYNC_CALLS = Bounded(slots=2, timeout=60.0, name="nrw-tiled-sync", what="Tiled")


def data() -> ProjectData:
    """Return the request's :class:`ProjectData`, held on the app config."""
    return current_app.config["NRW_DATA"]  # type: ignore[no-any-return]


api = Blueprint("api", __name__, url_prefix="/api")


@api.errorhandler(FileNotFoundError)
def _not_found(exc: FileNotFoundError) -> tuple[Any, int]:
    """Map a missing sample, series, or fit to a 404."""
    return jsonify({"error": str(exc)}), 404


@api.errorhandler(ValueError)
def _bad_request(exc: ValueError) -> tuple[Any, int]:
    """Map an ambiguous prefix or oversized request to a 400."""
    return jsonify({"error": str(exc)}), 400


@api.errorhandler(Exception)
def _unexpected(exc: Exception) -> tuple[Any, int]:
    """Report an unexpected failure as JSON, with the type named.

    A traceback in the terminal is useful to whoever is running the server; an
    HTML error page in a ``curl`` pipeline is not.
    """
    if isinstance(exc, HTTPException):
        raise exc
    current_app.logger.exception("Unhandled error in %s", request.path)
    return jsonify({"error": f"{type(exc).__name__}: {exc}"}), 500


@api.get("/overview")
def overview() -> Any:
    """Project summary and one card per sample."""
    return jsonify(data().overview())


@api.get("/fits/<fit_id>/tiled-history")
def tiled_history(fit_id: str) -> Any:
    """Tiled's versions of a fit's record, read with the person's login.

    Offered only by a server bound to this machine, as the curation buttons
    are: anyone who can reach the page would read Tiled as its owner. 403
    otherwise; 409 when the project names no server, 404 when the fit is not
    on Tiled, 502 when Tiled refuses, 503/504 when it does not answer.
    """
    from nr_workbench.tiled.history import FitNotOnTiled
    from nr_workbench.tiled.server import NoServer, TiledSyncError

    refused = _read_only()
    if refused is not None:
        return refused
    try:
        return jsonify(TILED_READS.run(data().tiled_history, fit_id))
    except NoServer as exc:
        return jsonify({"error": str(exc)}), 409
    except FitNotOnTiled as exc:
        return jsonify({"error": str(exc)}), 404
    except TiledSyncError as exc:
        return jsonify({"error": str(exc)}), 502
    except Busy as exc:
        return jsonify({"error": str(exc)}), 503
    except TimedOut as exc:
        return jsonify({"error": str(exc)}), 504


@api.get("/history/tiled")
def record_tiled_history() -> Any:
    """Tiled's versions of the catalog record ``?record=`` names, read with
    the person's login: offered, and refused, as a fit's are
    (:func:`tiled_history`). 400 without a record; 404 when Tiled holds no
    such record."""
    from nr_workbench.tiled.history import RecordNotOnTiled
    from nr_workbench.tiled.server import NoServer, TiledSyncError

    refused = _read_only()
    if refused is not None:
        return refused
    record = request.args.get("record", "")
    if not record:
        return jsonify({"error": "Name a record: ?record=samples/S1."}), 400
    try:
        return jsonify(TILED_READS.run(data().record_tiled_history, record))
    except NoServer as exc:
        return jsonify({"error": str(exc)}), 409
    except RecordNotOnTiled as exc:
        return jsonify({"error": str(exc)}), 404
    except TiledSyncError as exc:
        return jsonify({"error": str(exc)}), 502
    except Busy as exc:
        return jsonify({"error": str(exc)}), 503
    except TimedOut as exc:
        return jsonify({"error": str(exc)}), 504


def _read_only() -> tuple[Any, int] | None:
    """The 403 for a server others can reach, which must not read Tiled as
    its owner; ``None`` for one bound to this machine."""
    if current_app.config.get("NRW_WRITABLE"):
        return None
    reason = current_app.config.get("NRW_READ_ONLY_REASON") or (
        "This server is read-only."
    )
    return jsonify({"error": f"{reason} Tiled is read only from this machine."}), 403


@api.get("/sync")
def sync_status() -> Any:
    """Where the catalog stands against Tiled, as the last check found it."""
    return jsonify(current_app.config["NRW_SYNC"].status())


@api.post("/sync/check")
def sync_check() -> Any:
    """Check now: push what changed here only, and say what changed on Tiled.
    Offered as Tiled's versions are (:func:`tiled_history`); a JSON body, so
    that no other site's form can send it."""
    refused = _read_only() or _not_json()
    if refused is not None:
        return refused
    return _syncing(current_app.config["NRW_SYNC"].check)


@api.post("/sync/share")
def sync_share() -> Any:
    """Share the catalog on Tiled when Tiled holds none of it yet: the first
    push of an experiment's catalog, which the person asks for."""
    refused = _read_only() or _not_json()
    if refused is not None:
        return refused
    return _syncing(current_app.config["NRW_SYNC"].share)


@api.post("/sync/pull")
def sync_pull() -> Any:
    """Take Tiled's changes, and the conflicts resolved: ``{"choices":
    {record: {field: "here" | "tiled"}}, "seen": {record: {field: value}},
    "only": [record]}``; then write samples/ as a save does. 409 when the
    pull is refused or Tiled is not set up, 502 when Tiled refuses, 503/504
    when it does not answer."""
    from nr_workbench.tiled.catalog_sync import SyncRefused
    from nr_workbench.tiled.server import NoServer, TiledSyncError

    refused = _read_only() or _not_json()
    if refused is not None:
        return refused
    body = request.get_json()
    choices = body.get("choices") or {}
    seen = body.get("seen") or {}
    only = body.get("only")
    if (
        not isinstance(choices, dict)
        or not all(isinstance(v, dict) for v in choices.values())
        or not isinstance(seen, dict)
        or not all(isinstance(v, dict) for v in seen.values())
        or (only is not None and not isinstance(only, list))
    ):
        return jsonify(
            {"error": "choices and seen: {record: {field: ...}}; only: [record]"}
        ), 400
    sync = current_app.config["NRW_SYNC"]
    try:
        result = SYNC_CALLS.run(sync.pull, choices, only=only, seen=seen)
    except (SyncRefused, NoServer) as exc:
        return jsonify({"error": str(exc)}), 409
    except TiledSyncError as exc:
        return jsonify({"error": str(exc)}), 502
    except Busy as exc:
        return jsonify({"error": str(exc)}), 503
    except TimedOut:
        return jsonify(
            {
                "error": "Tiled did not answer in time. The pull may still be "
                "running: what it takes is written into samples/ as it lands."
            }
        ), 504
    result["applied"] = current_app.config["NRW_EXPERIMENT"].apply_samples(
        result["samples"]
    )
    return jsonify(result)


@api.post("/sync/share-fits")
def sync_share_fits() -> Any:
    """Share on Tiled the fits starred before this checkout began to sync,
    which a check keeps back until the person asks."""
    from nr_workbench.tiled.catalog_sync import SyncRefused

    refused = _read_only() or _not_json()
    if refused is not None:
        return refused
    try:
        return _syncing(current_app.config["NRW_SYNC"].share_fits)
    except SyncRefused as exc:
        return jsonify({"error": str(exc)}), 409


@api.post("/sync/rebuild")
def sync_rebuild() -> Any:
    """Rebuild here a fit only Tiled holds: ``{"fit": <fit_id>}``, as
    ``nrw tiled pull --fits`` would. 409 when refused or Tiled holds no such
    fit; 502 when Tiled refuses; 503/504 when it does not answer."""
    from nr_workbench.tiled.catalog_sync import SyncRefused
    from nr_workbench.tiled.server import NoServer, TiledSyncError

    refused = _read_only() or _not_json()
    if refused is not None:
        return refused
    fit = request.get_json().get("fit")
    if not isinstance(fit, str) or not fit:
        return jsonify({"error": 'Name the fit: {"fit": <fit_id>}.'}), 400
    try:
        return jsonify(SYNC_CALLS.run(current_app.config["NRW_SYNC"].rebuild, fit))
    except (SyncRefused, NoServer) as exc:
        return jsonify({"error": str(exc)}), 409
    except TiledSyncError as exc:
        return jsonify({"error": str(exc)}), 502
    except Busy as exc:
        return jsonify({"error": str(exc)}), 503
    except TimedOut as exc:
        return jsonify({"error": str(exc)}), 504


#: The reductions a person names, as ``nrw tiled data --reduction`` takes them.
_REDUCTIONS = ("partial", "autoreduction")


@api.get("/tiled/data")
def tiled_data() -> Any:
    """What Tiled holds of the experiment's reduced files, measurement by
    measurement, against the data folder, as ``nrw tiled data --json`` lists
    it; each measurement with its catalog record's ``include`` and ``rev``.
    ``?reduction=partial|autoreduction`` and ``?combined=1|0`` as the
    command's options. 403 from a server others can reach; 409 when the
    server does not sync; 502 when Tiled refuses; 503/504 when it does not
    answer."""
    from nr_workbench.tiled.catalog_sync import SyncRefused
    from nr_workbench.tiled.server import NoServer, TiledSyncError

    refused = _read_only()
    if refused is not None:
        return refused
    reduction = request.args.get("reduction") or None
    combined = request.args.get("combined")
    if reduction not in (None, *_REDUCTIONS) or combined not in (None, "", "0", "1"):
        return jsonify(
            {"error": "reduction: partial or autoreduction; combined: 1 or 0"}
        ), 400
    try:
        return jsonify(
            SYNC_CALLS.run(
                current_app.config["NRW_SYNC"].data,
                reduction=reduction,
                combined=None if not combined else combined == "1",
            )
        )
    except (SyncRefused, NoServer) as exc:
        return jsonify({"error": str(exc)}), 409
    except TiledSyncError as exc:
        return jsonify({"error": str(exc)}), 502
    except Busy as exc:
        return jsonify({"error": str(exc)}), 503
    except TimedOut as exc:
        return jsonify({"error": str(exc)}), 504


@api.post("/tiled/data/pull")
def tiled_data_pull() -> Any:
    """Pull the measurements runs are of into the data folder, as ``nrw tiled
    pull --data --run`` does: ``{"runs": [run], "reduction": "partial" |
    "autoreduction" | null, "combined": bool | null, "replace_rebuilt": bool,
    "yes": bool}``. 409 with ``second``, what it warns of, when it would copy
    a measurement's second reduction without ``yes``, and when refused; 502
    when Tiled refuses or a file is not copied; 503/504 when it does not
    answer."""
    from nr_workbench.tiled.catalog_sync import SecondReduction, SyncRefused
    from nr_workbench.tiled.server import NoServer, TiledSyncError

    refused = _read_only() or _not_json()
    if refused is not None:
        return refused
    body = request.get_json()
    runs = body.get("runs")
    reduction = body.get("reduction")
    combined = body.get("combined")
    replace_rebuilt = body.get("replace_rebuilt", False)
    yes = body.get("yes", False)
    if (
        not isinstance(runs, list)
        or not runs
        or not all(type(run) is int and run > 0 for run in runs)
        or reduction not in (None, *_REDUCTIONS)
        or not isinstance(combined, bool | None)
        or not isinstance(replace_rebuilt, bool)
        or not isinstance(yes, bool)
    ):
        return jsonify(
            {
                "error": "runs: [run]; reduction: partial, autoreduction or null; "
                "combined: true, false or null; replace_rebuilt, yes: true or false"
            }
        ), 400
    try:
        return jsonify(
            SYNC_CALLS.run(
                current_app.config["NRW_SYNC"].pull_data,
                runs,
                reduction=reduction,
                combined=combined,
                replace_rebuilt=replace_rebuilt,
                yes=yes,
            )
        )
    except SecondReduction as exc:
        return jsonify({"error": str(exc), "second": exc.warned}), 409
    except (SyncRefused, NoServer) as exc:
        return jsonify({"error": str(exc)}), 409
    except TiledSyncError as exc:
        return jsonify({"error": str(exc)}), 502
    except Busy as exc:
        return jsonify({"error": str(exc)}), 503
    except TimedOut:
        return jsonify(
            {
                "error": "Tiled did not answer in time. The pull may still be "
                "running: list the measurements again in a moment."
            }
        ), 504


def _syncing(call: Any) -> Any:
    try:
        return jsonify(SYNC_CALLS.run(call))
    except Busy as exc:
        return jsonify({"error": str(exc)}), 503
    except TimedOut as exc:
        return jsonify({"error": str(exc)}), 504


def _not_json() -> tuple[Any, int] | None:
    """The 415 for a request without a JSON object for its body."""
    if request.is_json and isinstance(request.get_json(silent=True), dict):
        return None
    return jsonify({"error": "Send a JSON object, as the page does."}), 415


@api.get("/samples/<sample_id>")
def sample(sample_id: str) -> Any:
    """One sample's prose, data register, models, and fits."""
    return jsonify(data().sample(sample_id))


@api.get("/samples/<sample_id>/curves")
def steady_curves(sample_id: str) -> Any:
    """Every steady-state measurement for a sample, as R(Q) curves."""
    return jsonify(data().steady_curves(sample_id))


@api.get("/samples/<sample_id>/series/<name>")
def series(sample_id: str, name: str) -> Any:
    """A time-resolved series as a time-Q fractional-residual map."""
    return jsonify(data().series_data(sample_id, name))


@api.get("/samples/<sample_id>/series/<name>/curves")
def series_curves(sample_id: str, name: str) -> Any:
    """A time-resolved series as one R(Q) curve per interval."""
    return jsonify(data().series_curves(sample_id, name))


@api.get("/samples/<sample_id>/assessments")
def assessments(sample_id: str) -> Any:
    """Assessment labels available for a sample."""
    return jsonify({"labels": data().assessment_labels(sample_id)})


@api.get("/samples/<sample_id>/assessments/<label>")
def assessment(sample_id: str, label: str) -> Any:
    """One tNR assessment, with its a(t) trajectory."""
    return jsonify(data().assessment(sample_id, label))


@api.get("/fits")
def fits() -> Any:
    """Fit records, newest first, optionally filtered by ``?sample=``."""
    return jsonify({"fits": data().fits(request.args.get("sample"))})


@api.get("/fits/<fit_id>")
def fit(fit_id: str) -> Any:
    """One fit: curves, profiles, parameters, and provenance."""
    return jsonify(data().fit(fit_id))


@api.get("/fits/<fit_id>/trajectory")
def trajectory(fit_id: str) -> Any:
    """Layer parameters against time, for a fit that includes a series."""
    return jsonify(data().trajectory(fit_id))
