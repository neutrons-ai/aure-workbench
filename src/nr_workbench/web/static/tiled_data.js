/* The Experiment page's "On Tiled" panel: the measurements Tiled holds that
 * are not here yet, rebuilt here from the monitor's report, or reduced again
 * since they were pulled. Ticked, they are pulled into the data folder, as
 * `nrw tiled pull --data --run` pulls them (/api/tiled/data/pull); the page
 * applies those of a measurement already in a sample as it notices them. A measurement is
 * excluded or included here too, in the catalog, whether its files are here
 * or not.
 *
 * The list is read when a page opens onto a server that syncs, and again
 * whenever the background check counts the measurements differently. Every
 * value is set as text.
 */
"use strict";

(function () {
  const panel = document.getElementById("expt-tiled-data");
  if (!panel || !window.NRWSync) return;
  const $ = window.NRWPage.$;
  const el = window.NRWPage.el;
  const api = window.NRWPage.client();
  const writable = Boolean((window.NRW_EXPERIMENT || {}).writable);

  /* The states listed, those a pull or a replace changes, and their badges. */
  const LISTED = {
    new: "text-bg-info",
    "partly here": "text-bg-info",
    "re-reduced": "text-bg-warning",
    "rebuilt here": "text-bg-secondary",
  };
  const REBUILT = "rebuilt here";
  const SAID = { partial: "_partial.txt", autoreduction: "_autoreduction.dat" };
  /* The check's states in which Tiled was reached. */
  const REACHED = ["in-sync", "updates", "conflicts", "unshared"];

  const state = {
    listing: null,
    ticked: new Set(),
    counted: null,
    loading: false,
    // The combined file as the person chose it; null: as nrw.toml says.
    combined: null,
    // A pull waiting for the person's word on a second reduction.
    asked: null,
  };

  function status(text, kind) {
    const line = $("expt-tiled-status");
    line.textContent = text;
    line.className = "small mt-2 mb-0 " + (kind === "danger" ? "text-danger" : "text-secondary");
  }

  function report(lines) {
    const box = $("expt-tiled-said");
    box.textContent = (lines || []).join("\n");
    box.classList.toggle("d-none", !(lines || []).length);
  }

  function query() {
    const params = new URLSearchParams();
    const reduction = $("expt-tiled-reduction").value;
    if (reduction) params.set("reduction", reduction);
    if (state.combined !== null) params.set("combined", state.combined ? "1" : "0");
    const text = params.toString();
    return "/api/tiled/data" + (text ? "?" + text : "");
  }

  async function load() {
    if (state.loading) return;
    state.loading = true;
    try {
      state.listing = await api("GET", query());
      if (state.combined === null) $("expt-tiled-combined").checked = Boolean(state.listing.combined);
      render();
    } catch (error) {
      status("Reading what Tiled holds: " + error.message, "danger");
    } finally {
      state.loading = false;
    }
  }

  function listed() {
    return (state.listing ? state.listing.measurements : []).filter(function (m) {
      return m.state in LISTED;
    });
  }

  function ticked() {
    return listed().filter(function (m) {
      return state.ticked.has(m.run);
    });
  }

  function counts() {
    const all = state.listing.measurements;
    const by = {};
    all.forEach(function (m) {
      by[m.state] = (by[m.state] || 0) + 1;
    });
    const parts = Object.keys(by).map(function (name) {
      return by[name] + " " + name;
    });
    return all.length + " measurement(s) on Tiled" + (parts.length ? ": " + parts.join(", ") : "");
  }

  function segments(m) {
    const held = Object.keys(m.segments).length;
    const parts = [el("span", { text: held + (m.planned ? " of " + m.planned : "") })];
    if (m.incomplete) {
      parts.push(el("span", {
        className: "badge text-bg-warning ms-1", text: "incomplete",
        title: "Tiled holds fewer segments than the measurement has",
      }));
    }
    if (m.combined && state.listing.combined) {
      parts.push(el("span", {
        className: "text-secondary", text: m.combined.stale ? " + combined (may be stale)" : " + combined",
      }));
    }
    return parts;
  }

  function render() {
    const rows = listed();
    const known = new Set(rows.map(function (m) {
      return m.run;
    }));
    Array.from(state.ticked).forEach(function (run) {
      if (!known.has(run)) state.ticked.delete(run);
    });
    const body = $("expt-tiled-rows");
    body.replaceChildren();
    rows.forEach(function (m) {
      const tick = el("input", {
        type: "checkbox", className: "form-check-input", id: "expt-tiled-tick-" + m.run,
        checked: state.ticked.has(m.run), "aria-label": "Select measurement " + m.run,
      });
      tick.addEventListener("change", function () {
        if (tick.checked) state.ticked.add(m.run);
        else state.ticked.delete(m.run);
        renderActions();
      });
      const runs = m.runs.length > 1
        ? "runs " + m.runs[0] + "–" + m.runs[m.runs.length - 1]
        : "run " + (m.runs[0] || m.run);
      body.append(el("tr", { id: "expt-tiled-row-" + m.run, className: m.include ? "" : "text-secondary" }, [
        el("td", {}, [writable ? tick : null]),
        el("td", {}, [
          el("span", { className: "mono", text: String(m.run) }),
          el("span", { className: "text-secondary", text: " " + runs + ", " + (SAID[m.reduction] || m.reduction) }),
        ]),
        el("td", {}, segments(m)),
        el("td", {}, [
          el("span", { className: "badge " + LISTED[m.state], text: m.state }),
          m.include ? null : el("span", { className: "badge text-bg-secondary ms-1", text: "excluded" }),
        ]),
      ]));
    });
    $("expt-tiled-table").classList.toggle("d-none", !rows.length);
    const empty = $("expt-tiled-empty");
    empty.classList.toggle("d-none", rows.length > 0);
    empty.textContent = state.listing.tree === null
      ? "Tiled holds no reduced files of this experiment, or none shared with this login."
      : "Nothing to pull: no measurement on Tiled is new here, rebuilt here, or reduced again.";
    $("expt-tiled-state").textContent = counts();
    renderActions();
  }

  function renderActions() {
    const chosen = ticked();
    $("expt-tiled-actions").classList.toggle("d-none", !(writable && listed().length));
    $("expt-tiled-pull").disabled = !chosen.some(function (m) {
      return m.state !== REBUILT;
    });
    $("expt-tiled-replace").disabled = !chosen.some(function (m) {
      return m.state === REBUILT;
    });
    $("expt-tiled-exclude").disabled = !chosen.some(function (m) {
      return m.include;
    });
    $("expt-tiled-include").disabled = !chosen.some(function (m) {
      return !m.include;
    });
    $("expt-tiled-all").checked = chosen.length > 0 && chosen.length === listed().length;
  }

  function busy(on) {
    ["expt-tiled-pull", "expt-tiled-replace", "expt-tiled-exclude", "expt-tiled-include"]
      .forEach(function (id) {
        $(id).disabled = true;
      });
    if (!on) renderActions();
  }

  function ask(request, warned) {
    state.asked = request;
    const list = $("expt-tiled-second-list");
    list.replaceChildren();
    warned.forEach(function (line) {
      list.append(el("li", { text: line }));
    });
    $("expt-tiled-second").classList.remove("d-none");
  }

  function unask() {
    state.asked = null;
    $("expt-tiled-second").classList.add("d-none");
  }

  async function send(request) {
    const replacing = request.replace_rebuilt;
    busy(true);
    try {
      const result = await api("POST", "/api/tiled/data/pull", request);
      report(result.said);
      status(
        (replacing ? "Replaced the rebuilt files of " : "Pulled ") + request.runs.length +
        " measurement(s) into the data folder; a sample's are applied as the page notices them.",
      );
      request.runs.forEach(function (run) {
        state.ticked.delete(run);
      });
      window.NRWSync.show(result.status);
      await load();
    } catch (error) {
      if (error.status === 409 && error.payload.second) {
        ask(request, error.payload.second);
        status("Nothing was copied yet.");
      } else {
        status((replacing ? "Replacing" : "Pulling") + ": " + error.message, "danger");
      }
    } finally {
      busy(false);
    }
  }

  function pull(replace) {
    unask();
    const runs = ticked().filter(function (m) {
      return (m.state === REBUILT) === replace;
    }).map(function (m) {
      return m.run;
    });
    if (!runs.length) return;
    send({
      runs: runs,
      reduction: $("expt-tiled-reduction").value || null,
      combined: state.combined,
      replace_rebuilt: replace,
      yes: false,
    });
  }

  async function mark(include) {
    const chosen = ticked().filter(function (m) {
      return m.include !== include;
    });
    if (!chosen.length) return;
    busy(true);
    try {
      await api("PUT", "/api/experiment/runs", {
        changes: chosen.map(function (m) {
          return { run: String(m.run), base_rev: m.rev, fields: { include: include } };
        }),
      });
      status((include ? "Included " : "Excluded ") + chosen.length + " measurement(s) in the catalog.");
      chosen.forEach(function (m) {
        state.ticked.delete(m.run);
      });
    } catch (error) {
      status((include ? "Including" : "Excluding") + ": " + error.message, "danger");
    } finally {
      busy(false);
    }
    await load();
  }

  $("expt-tiled-reduction").addEventListener("change", load);
  $("expt-tiled-combined").addEventListener("change", function () {
    state.combined = $("expt-tiled-combined").checked;
    load();
  });
  $("expt-tiled-all").addEventListener("change", function () {
    const all = $("expt-tiled-all").checked;
    listed().forEach(function (m) {
      if (all) state.ticked.add(m.run);
      else state.ticked.delete(m.run);
    });
    render();
  });
  $("expt-tiled-pull").addEventListener("click", function () {
    pull(false);
  });
  $("expt-tiled-replace").addEventListener("click", function () {
    pull(true);
  });
  $("expt-tiled-exclude").addEventListener("click", function () {
    mark(false);
  });
  $("expt-tiled-include").addEventListener("click", function () {
    mark(true);
  });
  $("expt-tiled-second-yes").addEventListener("click", function () {
    const request = state.asked;
    unask();
    if (request) send(Object.assign({}, request, { yes: true }));
  });
  $("expt-tiled-second-no").addEventListener("click", function () {
    unask();
    status("Nothing was copied.");
  });

  window.NRWSync.onChange(function (checked) {
    const reached = writable && REACHED.indexOf(checked.state) !== -1;
    panel.classList.toggle("d-none", !reached);
    if (!reached) return;
    const counted = JSON.stringify(checked.data || null);
    if (counted !== state.counted) {
      state.counted = counted;
      load();
    }
  });
})();
