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
