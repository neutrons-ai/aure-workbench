/* The Experiment page: every run, organized into samples, and what saving
 * them wrote into samples/.
 *
 * Everything shown comes from /api/experiment and nothing here decides
 * anything: the catalog validates edits, apply decides what may be copied.
 *
 * Every value that came from a file or a person is set with textContent. Run
 * titles are typed by an operator at the instrument, and will later come from
 * a remote source; a title containing markup must render as text. The one
 * exception is the sample.md preview, which the server renders as HTML,
 * exactly as the sample page renders sample.md.
 */
"use strict";

(function () {
  const initial = window.NRW_EXPERIMENT;
  const POLL_MS = 10000;
  const MAX_QUICK = 8;

  const STATE_BADGE = {
    complete: "text-bg-success",
    awaiting: "text-bg-secondary",
    "needs a look": "text-bg-warning",
    "not listed": "text-bg-light",
    "in sample": "text-bg-primary",
  };
  /* sample.md is written as its sample is saved, and as its runs become
   * complete: say when it is not yet. */
  const MD_STATE = {
    create: ["not written yet", "text-bg-info"],
    unchanged: ["in step", "text-bg-success"],
    upgrade: ["not updated yet", "text-bg-info"],
    drifted: ["edited by hand", "text-bg-warning"],
    untracked: ["not written by nrw", "text-bg-warning"],
  };
  const SYMBOL = {
    copy: "+", restore: "+", record: "=", "move-out": "−", deferred: "…",
    "not-managed": "?", "in-place": "·",
  };

  const state = {
    rows: new Map(),
    samples: [],
    payload: initial,
    cursor: initial.cursor,
    catalogVersion: initial.catalog.version,
    filter: "all",
    search: "",
    selected: new Set(),
    sync: null,
    editing: null,
    // The open sample's id, rev and the values the editor was filled with.
    editorBase: null,
    // The experiment's own context, and the rev and values its panel was
    // filled with.
    experiment: initial.experiment || {},
    contextBase: null,
    writable: Boolean(initial.writable),
    plan: null,
  };

  const $ = window.NRWPage.$;
  const el = window.NRWPage.el;
  const api = window.NRWPage.client();

  function message(text, kind) {
    window.NRWPage.show($("expt-message"), text, kind);
  }

  async function failed(error, what) {
    if (error.status === 409) {
      message(error.message + " The page has been reloaded.", "warning");
      await reload();
    } else {
      message(what + ": " + error.message, "danger");
    }
  }

  /* ---------------------------------------------------------------- */
  /* Loading and polling                                                */
  /* ---------------------------------------------------------------- */

  function load(payload) {
    state.payload = payload;
    state.rows = new Map(payload.runs.map(function (row) {
      return [row.key, row];
    }));
    state.samples = payload.samples;
    state.experiment = payload.experiment || {};
    state.cursor = payload.cursor;
    // Only a load sets this, never a save's answer: the catalog a save wrote
    // can hold what someone else saved since the last poll, so the poll after
    // a save always reloads, and shows it.
    state.catalogVersion = payload.catalog.version;
    // What the samples' data/ folders hold: a file copied into one changes it.
    state.heldVersion = payload.held_version;
    state.writable = Boolean(payload.writable);
    for (const key of Array.from(state.selected)) {
      if (!state.rows.has(key)) state.selected.delete(key);
    }
    renderAll();
  }

  async function reload() {
    load(await api("GET", "/api/experiment"));
    refreshLeft();
    // Keep what is being typed. The page reloads after a conflict, and when
    // the catalog was saved elsewhere -- another tab, the command line, a
    // `git pull` -- and refilling the editor then wiped an unsaved edit, or
    // left stale values in it for the next save to write back.
    if (state.editing) openSample(state.editing, true);
  }

  async function poll() {
    try {
      const changes = await api(
        "GET", "/api/experiment/changes?since=" + encodeURIComponent(state.cursor)
      );
      if (changes.resync || changes.catalog_version !== state.catalogVersion ||
          changes.held_version !== state.heldVersion) {
        await reload();
        return;
      }
      changes.runs.forEach(function (row) {
        state.rows.set(row.key, row);
      });
      changes.removed.forEach(function (key) {
        state.rows.delete(key);
        state.selected.delete(key);
      });
      state.cursor = changes.cursor;
      renderScan(changes.scan);
      renderProblems(changes.problems);
      if (changes.runs.length || changes.removed.length) renderRuns();
      firstLook(changes.scan);
    } catch (error) {
      renderScan(null, error.message);
    }
  }

  /* The server lists the data source in the background, so the very first
   * page can arrive before that listing has finished. Ask again every second
   * until it has, rather than showing an empty table for a whole poll. */
  let firstLookTimer = null;
  function firstLook(scan) {
    clearTimeout(firstLookTimer);
    if (scan && scan.scanned_at === null) firstLookTimer = setTimeout(poll, 1000);
  }

  /* ---------------------------------------------------------------- */
  /* Header                                                             */
  /* ---------------------------------------------------------------- */

  function renderHeader() {
    const payload = state.payload;
    $("expt-ipts").textContent = payload.ipts || "(no IPTS in nrw.toml)";
    const source = payload.source || {};
    $("expt-source").textContent =
      (source.kind || "") + "  " + (source.path || source.location || "");
    // Nothing can be watched until someone says where the data is.
    $("expt-setup").classList.toggle("d-none", !payload.needs_setup);
    const banner = $("expt-readonly");
    if (state.writable) {
      banner.classList.add("d-none");
    } else {
      banner.classList.remove("d-none");
      banner.textContent = payload.read_only_reason || "View only.";
    }
    renderScan(payload.scan);
  }

  function renderScan(scan, error) {
    const node = $("expt-scan");
    if (error) {
      node.textContent = "cannot reach the server: " + error;
      return;
    }
    if (!scan || scan.scanned_at === null) {
      node.textContent = "first look at the data source in progress…";
      return;
    }
    let text = "checked " + Math.round(scan.age) + " s ago";
    if (scan.stuck) text = "the data source is not answering";
    else if (scan.scanning) text += " · checking now";
    node.textContent = text;
  }

  function renderProblems(problems) {
    window.NRWPage.renderProblems($("expt-problems"), problems);
  }

  /* ---------------------------------------------------------------- */
  /* Runs                                                               */
  /* ---------------------------------------------------------------- */

  function visibleRows() {
    const needle = state.search.trim().toLowerCase();
    return Array.from(state.rows.values())
      .filter(function (row) {
        if (state.filter === "unassigned" && row.sample) return false;
        if (state.filter === "awaiting" && row.state !== "awaiting") return false;
        if (state.filter === "attention" &&
            ["needs a look", "not listed"].indexOf(row.state) === -1) {
          return false;
        }
        if (!needle) return true;
        return [String(row.run), row.title || "", row.sample || ""].some(function (text) {
          return text.toLowerCase().indexOf(needle) !== -1;
        });
      })
      .sort(function (a, b) {
        return a.run - b.run;
      });
  }

  function segmentsText(row) {
    if (row.kind === "series") return row.n_slices + " tNR slices";
    const combined = (row.artifacts || []).some(function (a) {
      return a.role === "combined";
    });
    if (!row.segments.length) return combined ? "combined only" : "—";
    const listed = row.segments.join(",");
    const text = row.n_segments ? listed + " of " + row.n_segments : listed;
    return combined ? text + " + combined" : text;
  }

  function renderRuns() {
    const tbody = $("expt-runs").querySelector("tbody");
    tbody.replaceChildren();
    const rows = visibleRows();
    rows.forEach(function (row) {
      const box = el("input", {
        type: "checkbox",
        checked: state.selected.has(row.key),
        "aria-label": "select run " + row.run,
      });
      box.addEventListener("change", function () {
        if (box.checked) state.selected.add(row.key);
        else state.selected.delete(row.key);
        renderBulk();
        scheduleQuickLook();
      });
      const badge = el("span", {
        className: "badge " + (STATE_BADGE[row.state] || "text-bg-light"),
        text: row.state,
        title: row.reason,
      });
      const thetas = row.thetas.filter(function (t) {
        return t !== null;
      }).map(function (t) {
        return t.toFixed(2);
      }).join(" / ");
      const tr = el("tr", { className: row.include ? "" : "text-secondary" }, [
        el("td", {}, [box]),
        el("td", { className: "mono", text: String(row.run) }),
        el("td", {}, [badge]),
        el("td", { className: "small expt-title", text: row.title || "", title: row.reason }),
        el("td", { className: "small mono", text: segmentsText(row) }),
        el("td", { className: "small mono", text: thetas || "—" }),
        el("td", {
          className: "mono" + (row.sample ? "" : " text-secondary"),
          text: row.sample || (row.held_by && row.held_by.length
            ? row.held_by.join(", ") + " (folder)"
            : "—"),
          title: row.sample ? "" : (row.held_by && row.held_by.length
            ? "its files are in this sample's data/ folder; assign it to record it"
            : ""),
        }),
        el("td", { className: "small", text: row.measurement }),
        el("td", { className: "small", text: row.condition }),
        el("td", { className: "small text-nowrap" }, [
          syncMark("runs/" + row.run + "-" + row.kind),
          row.include ? null : el("span", {
            className: "badge text-bg-secondary me-1", text: "excluded",
          }),
          row.organizable === false ? null : editButton(row),
        ]),
      ]);
      tbody.append(tr);
    });
    const empty = $("expt-empty");
    empty.classList.toggle("d-none", rows.length > 0);
    empty.textContent = state.rows.size
      ? "No runs match."
      : "No runs yet. They appear here as the reduction writes them.";
    $("expt-select-all").checked =
      rows.length > 0 && rows.every(function (row) {
        return state.selected.has(row.key);
      });
  }

  function renderBulk() {
    const bar = $("expt-bulk");
    const count = state.selected.size;
    bar.classList.toggle("d-none", !(state.writable && count));
    if (!count) state.sampleChosen = "";
    const listedOnly = Array.from(state.selected).filter(function (key) {
      const row = state.rows.get(key);
      return row && row.organizable === false;
    }).length;
    $("expt-selected").textContent = count + " selected" + (listedOnly
      ? " (" + listedOnly + " tNR series: listed only; organize its run's steady row)"
      : "");
    const select = $("expt-sample");
    const current = select.value;
    select.replaceChildren(el("option", { value: "", text: "to sample…" }));
    state.samples.filter(function (card) {
      return card.managed;
    }).forEach(function (card) {
      select.append(el("option", { value: card.id, text: card.id }));
    });
    select.append(el("option", { value: "__new__", text: "new sample…" }));
    // The sample every selected run is in, unless one was chosen here.
    select.value = state.sampleChosen || sharedSample() || current;
    $("expt-new-sample").classList.toggle("d-none", select.value !== "__new__");
    // Rebuilt with the types now in use, keeping whatever was chosen. It
    // starts at "unchanged": a type never set is steady anyway, and choosing
    // steady here would reset runs already recorded as tNR.
    const slot = $("expt-type-slot");
    const field = slot.querySelector(".expt-type-field");
    const chosen = field ? field.typeValue() : "";
    slot.replaceChildren(typeField(chosen, "measurement type", "type (unchanged)"));
  }

  /* The one sample every selected run is in, or "". */
  function sharedSample() {
    const samples = new Set(Array.from(state.selected).map(function (key) {
      return (state.rows.get(key) || {}).sample || "";
    }));
    return samples.size === 1 ? Array.from(samples)[0] : "";
  }

  async function editRuns(fields, what) {
    // A series row is listed, not organized: its run's steady row is.
    const changes = Array.from(state.selected).map(function (key) {
      return state.rows.get(key);
    }).filter(function (row) {
      return row && row.organizable !== false;
    }).map(function (row) {
      return { run: row.key, base_rev: row.rev, fields: fields };
    });
    if (!changes.length) {
      message("Only tNR series are selected; select their runs' steady rows.", "warning");
      return;
    }
    try {
      const result = await api("PUT", "/api/experiment/runs", { changes: changes });
      result.runs.forEach(function (row) {
        state.rows.set(row.key, row);
      });
      state.samples = result.samples;
      state.selected.clear();
      renderRuns();
      renderBulk();
      renderSamples();
      said(what + " " + changes.length + " run(s).", result.applied);
    } catch (error) {
      await failed(error, what);
    }
  }

  function assign() {
    let sample = $("expt-sample").value;
    if (sample === "__new__") sample = $("expt-new-sample").value.trim();
    if (!sample) {
      message("Choose a sample, or type a new sample id.", "warning");
      return;
    }
    const fields = { sample_id: sample };
    const type = $("expt-type-slot").querySelector(".expt-type-field").typeValue();
    const condition = $("expt-condition").value.trim();
    if (type) fields.measurement = type;
    if (condition) fields.condition = condition;
    editRuns(fields, "Assigned");
  }

  /* ---------------------------------------------------------------- */
  /* Quick look                                                         */
  /* ---------------------------------------------------------------- */

  let quick = null;
  let quickTimer = null;
  let quickRequest = 0;

  function scheduleQuickLook() {
    clearTimeout(quickTimer);
    quickTimer = setTimeout(quickLook, 300);
  }

  async function quickLook() {
    const runs = Array.from(state.selected).map(function (key) {
      return state.rows.get(key);
    }).filter(function (row) {
      return row && row.segments.length;
    }).slice(0, MAX_QUICK);
    const hint = $("quick-hint");
    if (!runs.length) {
      hint.textContent = "Select runs to plot them.";
      if (quick) quick.setCurves([]);
      return;
    }
    const ticket = ++quickRequest;
    hint.textContent = "reading " + runs.length + " run(s)…";
    const curves = [];
    const problems = [];
    for (const row of runs) {
      try {
        const result = await api("GET", "/api/experiment/runs/" + row.run + "/curves");
        result.curves.forEach(function (curve) {
          curves.push(curve);
        });
        result.problems.forEach(function (p) {
          problems.push(p.message);
        });
      } catch (error) {
        problems.push("run " + row.run + ": " + error.message);
      }
    }
    if (ticket !== quickRequest) return;
    hint.textContent = problems.length
      ? problems.join("; ")
      : state.selected.size > MAX_QUICK
        ? "showing the first " + MAX_QUICK + " selected runs"
        : "";
    if (typeof NRW === "undefined" || typeof Plotly === "undefined") return;
    if (!quick) quick = NRW.reflPanel("plot-quick", curves, { toggleId: "rq4-toggle" });
    else quick.setCurves(curves);
  }

  /* ---------------------------------------------------------------- */
  /* What both editors share                                            */
  /* ---------------------------------------------------------------- */

  /* Fill each box (field name to element id) from the server's values, except
   * one typed in since it was last filled: its value differs from what it was
   * filled with, in *shown*, and a reload -- after a conflict, or a save made
   * elsewhere -- must not overwrite it. Says whether any box was kept. */
  function fillKeepingTyped(fields, fresh, shown, disabled) {
    let typed = false;
    Object.entries(fields).forEach(function ([name, id]) {
      if (shown && $(id).value !== shown[name]) typed = true;
      else $(id).value = fresh[name];
      $(id).disabled = disabled;
    });
    return typed;
  }

  /* The boxes whose value differs from the record's: all a save sends. */
  function changedFields(fields, record) {
    const changed = {};
    Object.entries(fields).forEach(function ([name, id]) {
      const value = $(id).value;
      if ((record[name] || "") !== value) changed[name] = value;
    });
    return changed;
  }

  function savedElsewhere(what) {
    return what + " was saved somewhere else while you were editing. What you " +
      "typed is kept; saving puts your version of the fields you changed over " +
      "the saved ones.";
  }

  /* ---------------------------------------------------------------- */
  /* The experiment                                                     */
  /* ---------------------------------------------------------------- */

  const CONTEXT_FIELDS = {
    summary: "c-summary", notes: "c-notes",
  };

  function renderContext() {
    const record = state.experiment;
    const base = state.contextBase;
    const values = {};
    Object.keys(CONTEXT_FIELDS).forEach(function (name) {
      values[name] = record[name] || "";
    });
    const typed = fillKeepingTyped(
      CONTEXT_FIELDS, values, base ? base.values : null, !state.writable
    );
    $("expt-context-save").disabled = !state.writable;
    if (typed && base.rev !== (record.rev || 0)) {
      $("expt-context-status").textContent = savedElsewhere("The experiment");
    } else if (!base) {
      $("expt-context-status").textContent = "";
    }
    // Written means something is in it: a record saved empty is not written.
    const texts = Object.values(values).filter(Boolean);
    $("expt-context-state").textContent = texts.length
      ? texts[0].split("\n")[0]
      : "not written yet";
    // Open on a new experiment, to be filled in; folded away once it is.
    if (!base && !texts.length && state.writable) $("expt-context").open = true;
    state.contextBase = { rev: record.rev || 0, values: values };
  }

  async function saveContext(event) {
    event.preventDefault();
    const record = state.experiment;
    const fields = changedFields(CONTEXT_FIELDS, record);
    if (!Object.keys(fields).length) {
      $("expt-context-status").textContent = "Nothing changed.";
      return;
    }
    try {
      const result = await api(
        "PUT", "/api/experiment/context", { base_rev: record.rev || 0, fields: fields }
      );
      state.experiment = result.experiment;
      // Refilled from what the server now holds, which is what was typed.
      state.contextBase = null;
      renderContext();
      $("expt-context-status").textContent = "Saved.";
    } catch (error) {
      if (error.status === 400) $("expt-context-status").textContent = error.message;
      else await failed(error, "Saving the experiment");
    }
  }

  /* ---------------------------------------------------------------- */
  /* Samples                                                            */
  /* ---------------------------------------------------------------- */

  function renderSamples() {
    const list = $("expt-samples");
    list.replaceChildren();
    if (!state.samples.length) {
      list.append(el("p", {
        className: "p-3 mb-0 text-secondary",
        text: "No samples yet. Select runs and assign them to a new sample.",
      }));
    }
    state.samples.forEach(function (card) {
      const detail = card.managed
        ? card.runs.length + " run(s)" +
          (card.excluded.length ? ", " + card.excluded.length + " excluded" : "")
        : (card.runs.length ? card.runs.length + " run(s) on disk, " : "on disk, ") +
          "not in the catalog";
      const item = el("button", {
        type: "button",
        className: "list-group-item list-group-item-action" +
          (state.editing === card.id ? " active" : ""),
      }, [
        el("div", { className: "d-flex gap-2" }, [
          el("span", { className: "mono", text: card.id }),
          el("span", { className: "text-truncate", text: card.title || "" }),
          syncMark("samples/" + card.id),
        ]),
        el("div", { className: "small opacity-75", text: detail }),
      ]);
      item.addEventListener("click", function () {
        openSample(card.id);
      });
      list.append(item);
    });
  }

  const FIELDS = {
    title: "f-title",
    description: "f-description",
    mounting: "f-mounting",
    measurement_conditions: "f-conditions",
    fits_to_perform: "f-fits",
  };

  function card(id) {
    return state.samples.find(function (c) {
      return c.id === id;
    });
  }

  const NEW_TYPE = "__new__";

  /* The types to offer: the built-in ones first, then every other type this
   * experiment already uses -- the types in use are the list. */
  function typeChoices(extra) {
    const builtIn = state.payload.measurement_types || [];
    const others = new Set();
    state.rows.forEach(function (row) {
      if (row.measurement) others.add(row.measurement);
    });
    if (extra) others.add(extra);
    builtIn.forEach(function (type) {
      others.delete(type);
    });
    return builtIn.concat(Array.from(others).sort());
  }

  /* A type chooser, with "Add a type…" opening a box to type a new one. */
  function typeField(selected, label, unchanged) {
    const select = el("select", { className: "form-select form-select-sm", "aria-label": label });
    if (unchanged) select.append(el("option", { value: "", text: unchanged }));
    typeChoices(selected).forEach(function (type) {
      select.append(el("option", { value: type, text: type }));
    });
    select.append(el("option", { value: NEW_TYPE, text: "Add a type…" }));
    select.value = selected || "";
    const other = el("input", {
      className: "form-control form-control-sm d-none",
      placeholder: "new type",
      "aria-label": "new " + label,
    });
    select.addEventListener("change", function () {
      other.classList.toggle("d-none", select.value !== NEW_TYPE);
      if (select.value === NEW_TYPE) other.focus();
    });
    const field = el("span", { className: "d-flex gap-1 expt-type-field" }, [select, other]);
    field.typeValue = function () {
      return select.value === NEW_TYPE ? other.value.trim() : select.value;
    };
    field.disable = function (off) {
      select.disabled = off;
      other.disabled = off;
    };
    return field;
  }

  /* What the editor showed when it was filled: a field that differs from it
   * has been typed in, and is not the server's to replace. */
  function shownValues(current) {
    const values = {};
    Object.entries(FIELDS).forEach(function ([name]) {
      values[name] = current && current.managed ? current[name] || "" : "";
      if (name === "mounting" && !values[name]) values[name] = "unknown";
    });
    return values;
  }

  async function openSample(id, keepTyping) {
    const base = state.editorBase;
    const same = Boolean(keepTyping && base && base.id === id);
    state.editing = id;
    renderSamples();
    const current = card(id);
    const fresh = shownValues(current);
    // A sample on disk is edited whether or not the catalog manages it yet:
    // its first save records it, with the runs its folder holds.
    const editable = state.writable && Boolean(current && (current.managed || current.on_disk));
    $("expt-editor").classList.remove("d-none");
    $("expt-editor-title").textContent = "Sample " + id;
    pointClock("expt-editor-clock", "samples/" + id);
    const typed = fillKeepingTyped(FIELDS, fresh, same ? base.values : null, !editable);
    $("expt-save").disabled = !editable;
    const moved = same && typed && current && (current.rev || 0) !== base.rev;
    $("expt-form-status").textContent = moved
      ? savedElsewhere("This sample")
      : current && !current.managed
        ? (editable
          ? "Not in the catalog yet: saving records it, with the runs its folder holds."
          : "Not in the catalog.")
        : same
          ? $("expt-form-status").textContent
          : "";
    state.editorBase = { id: id, rev: current ? current.rev || 0 : 0, values: fresh };
    $("expt-adopt-plan").classList.add("d-none");
    // models.js shows this sample's specs; it listens rather than being called,
    // so the two files share nothing but this event.
    document.dispatchEvent(new CustomEvent("nrw:sample-opened", { detail: { id: id } }));
    await refreshPreview(id);
  }

  async function refreshPreview(id) {
    const badge = $("expt-md-state");
    try {
      const preview = await api(
        "GET", "/api/experiment/samples/" + encodeURIComponent(id) + "/preview"
      );
      if (state.editing !== id) return;
      const [label, cls] = MD_STATE[preview.state] || [preview.state || "", "text-bg-light"];
      badge.className = "badge ms-auto " + cls;
      badge.textContent = "sample.md " + label;
      const adoptable = state.writable &&
        (preview.state === "drifted" || preview.state === "untracked" || !preview.managed);
      const button = $("expt-adopt");
      button.classList.toggle("d-none", !adoptable);
      button.textContent = preview.managed ? "Pull hand edits" : "Adopt";
    } catch (error) {
      badge.className = "badge ms-auto text-bg-light";
      badge.textContent = "";
      $("expt-form-status").textContent = error.message;
    }
  }

  async function saveSample(event) {
    event.preventDefault();
    const id = state.editing;
    const current = card(id);
    if (!id || !current) return;
    let fields = changedFields(FIELDS, current);
    const recording = !current.managed;
    if (!recording && !Object.keys(fields).length) {
      $("expt-form-status").textContent = "Nothing changed.";
      return;
    }
    try {
      let applied = null;
      if (recording) {
        // The sample's record: it takes the runs its folder holds with it.
        const result = await api(
          "PUT", "/api/experiment/samples/" + encodeURIComponent(id),
          { base_rev: 0, fields: fields }
        );
        state.samples = result.samples;
        applied = result.applied;
        await reload();
        fields = {};
      }
      if (Object.keys(fields).length) {
        const result = await api(
          "PUT", "/api/experiment/samples/" + encodeURIComponent(id),
          { base_rev: current.rev || 0, fields: fields }
        );
        state.samples = result.samples;
        applied = result.applied;
      }
      // Refilled from what the server now holds, which is what was typed.
      await openSample(id);
      $("expt-form-status").textContent = "Saved." + appliedText(applied);
      refreshLeft();
    } catch (error) {
      if (error.status === 400) $("expt-form-status").textContent = error.message;
      else await failed(error, "Saving");
    }
  }

  async function showAdoptPlan() {
    const id = state.editing;
    const box = $("expt-adopt-plan");
    box.classList.remove("d-none");
    box.replaceChildren(el("p", { className: "text-secondary", text: "Reading sample.md…" }));
    let plan;
    try {
      plan = await api("GET", "/api/experiment/samples/" + encodeURIComponent(id) + "/adopt");
    } catch (error) {
      box.replaceChildren(el("p", { text: error.message }));
      return;
    }
    const items = [];
    plan.runs.forEach(function (run) {
      const described = Object.entries(run).filter(function ([k]) {
        return k !== "run";
      }).map(function ([k, v]) {
        return k + "=" + v;
      }).join(", ");
      items.push(el("li", { text: "run " + run.run + ": " + described }));
    });
    Object.keys(plan.context).forEach(function (name) {
      items.push(el("li", { text: "context: " + name.replace(/_/g, " ") }));
    });
    const leftovers = plan.leftovers.map(function (text) {
      return el("li", { className: "text-warning-emphasis", text: "not kept: " + text });
    });
    const problems = plan.problems.map(function (p) {
      return el("li", { className: "text-danger", text: p.message });
    });
    const keep = el("button", {
      type: "button", className: "btn btn-sm btn-primary", text: "Take into the catalog",
      disabled: plan.problems.length > 0,
    });
    const rewrite = el("button", {
      type: "button", className: "btn btn-sm btn-outline-primary",
      text: "…and rewrite sample.md", disabled: !plan.rewrite_ready,
      title: plan.rewrite_ready ? "sample.md is backed up first"
        : "sample.md has text the catalog cannot hold",
    });
    async function run(rewriteFile) {
      try {
        const result = await api(
          "POST", "/api/experiment/samples/" + encodeURIComponent(id) + "/adopt",
          { rewrite: rewriteFile, plan_id: plan.plan_id });
        said("Taken into the catalog" + (rewriteFile ? "; sample.md rewritten." : "."),
          result.applied);
        await reload();
      } catch (error) {
        await failed(error, "Adopting");
      }
    }
    keep.addEventListener("click", function () {
      run(false);
    });
    rewrite.addEventListener("click", function () {
      run(true);
    });
    /* replaceChildren turns a null argument into the text "null", so the
     * optional paragraph is filtered out rather than passed as null. */
    box.replaceChildren(...[
      el("ul", { className: "mb-2" }, items.concat(leftovers, problems)),
      plan.undocumented.length ? el("p", {
        className: "text-secondary",
        text: "In the data but not in the table (not assigned): " +
          plan.undocumented.join(", "),
      }) : null,
      plan.kept.length ? el("p", {
        className: "text-secondary",
        text: "In the catalog but not in this file's table (kept as the catalog has them): " +
          plan.kept.join(", "),
      }) : null,
      el("div", { className: "d-flex gap-2" }, [keep, rewrite]),
    ].filter(Boolean));
  }

  /* ---------------------------------------------------------------- */
  /* samples/: written as the catalog is saved                          */
  /* ---------------------------------------------------------------- */

  /* What a save wrote into samples/, and what it left, after its message. */
  function appliedText(applied) {
    if (!applied || !applied.samples.length) return "";
    if (applied.error) return " samples/ is not updated yet: " + applied.error;
    const parts = [];
    if (applied.done.length) parts.push(applied.done.length + " file(s) copied or moved");
    const written = Object.keys(applied.sample_md).filter(function (sample) {
      return ["create", "upgrade"].indexOf(applied.sample_md[sample]) !== -1;
    });
    if (written.length) parts.push("sample.md written for " + written.join(", "));
    let text = parts.length ? " " + parts.join("; ") + "." : " samples/ was already in step.";
    if (applied.failed.length) text += " " + applied.failed.length + " file(s) failed: see samples/.";
    if (applied.left.length) text += " " + applied.left.length + " left for you: see samples/.";
    return text;
  }

  function said(text, applied) {
    const trouble = applied && (applied.error || applied.failed.length || applied.left.length);
    message(text + appliedText(applied), trouble ? "warning" : "success");
  }

  async function refreshLeft() {
    try {
      state.plan = await api("GET", "/api/experiment/apply");
      renderLeft();
    } catch (error) {
      $("expt-plan").replaceChildren(el("p", { className: "text-danger mb-0", text: error.message }));
    }
  }

  /* What saving cannot do by itself, for the person to decide; and, should
   * a save not have reached samples/ (the source did not answer), what is
   * still to write, with a way to write it now. */
  function renderLeft(report) {
    const plan = state.plan;
    const box = $("expt-plan");
    box.replaceChildren();
    plan.problems.forEach(function (p) {
      box.append(el("p", { className: "text-danger mb-1", text: p.message }));
    });
    if (!plan.samples.length && !plan.problems.length) {
      box.append(el("p", {
        className: "text-secondary mb-0", text: "The catalog assigns no runs to any sample yet.",
      }));
      return;
    }
    if (plan.left.length) {
      box.append(el("p", { className: "mb-1", text: "Left for you:" }));
      const list = el("ul", { className: "list-unstyled mb-1 expt-plan-list" });
      plan.left.forEach(function (item) {
        list.append(el("li", { className: "text-warning-emphasis" }, [
          el("span", { className: "mono", text: [item.sample, item.name].filter(Boolean).join("/") + " " }),
          el("span", { text: item.action + (item.detail ? " — " + item.detail : "") }),
        ]));
      });
      box.append(list);
    }
    if (report) {
      report.failed.forEach(function (f) {
        box.append(el("p", { className: "text-danger mb-1", text: f.name + ": " + f.detail }));
      });
    }
    if (plan.to_write.length) {
      box.append(el("p", {
        className: "mb-1",
        text: "Not written yet: " + plan.to_write.join(", ") +
          ". It is written when one of its runs is complete, or now:",
      }));
      if (state.writable) {
        const button = el("button", {
          type: "button", className: "btn btn-sm btn-outline-primary", text: "Write it now",
        });
        button.addEventListener("click", writeNow);
        box.append(button);
      }
    } else if (!plan.left.length && !plan.problems.length) {
      box.append(el("p", {
        className: "text-secondary mb-0", text: "Everything here is written as the catalog says.",
      }));
    }
  }

  async function writeNow() {
    try {
      const report = await api("POST", "/api/experiment/apply", {
        plan_id: state.plan.plan_id,
      });
      await reload();
      state.plan = await api("GET", "/api/experiment/apply");
      renderLeft(report);
      message("Written.", report.failed.length ? "warning" : "success");
    } catch (error) {
      if (error.status === 409) {
        message(error.message, "warning");
        await refreshLeft();
      } else {
        message("Writing: " + error.message, "danger");
      }
    }
  }

  /* ---------------------------------------------------------------- */
  /* Tiled: what changed there, taken when the person asks              */
  /* ---------------------------------------------------------------- */

  /* A record changed on Tiled, or on both sides, marked where it is listed. */
  function syncMark(name) {
    const seen = state.sync && state.sync.records ? state.sync.records[name] : null;
    if (seen === "theirs" || seen === "both") {
      return el("span", {
        className: "badge text-bg-info me-1", text: "↓ Tiled",
        title: "changed on Tiled: see the Tiled panel",
      });
    }
    if (seen === "conflict") {
      return el("span", {
        className: "badge text-bg-warning me-1", text: "conflict",
        title: "changed here and on Tiled: see the Tiled panel",
      });
    }
    return null;
  }

  function shown(value) {
    if (value === null || value === undefined) return "—";
    if (value === "") return "(empty)";
    if (typeof value === "object") return JSON.stringify(value, null, 1);
    return String(value);
  }

  /* A value short enough to read in a line; a fit's notes are not. */
  function brief(value) {
    const text = shown(value);
    return text.length > 60 || text.indexOf("\n") !== -1 ? null : text;
  }

  function renderSync(status) {
    state.sync = status;
    const panel = $("expt-sync");
    const known = ["in-sync", "updates", "conflicts", "offline", "login", "unshared"];
    panel.classList.toggle("d-none", known.indexOf(status.state) === -1);
    $("expt-sync-state").textContent = status.message;
    const pull = $("expt-sync-pull");
    pull.classList.toggle("d-none", !(state.writable && status.updates.length));
    const box = $("expt-sync-body");
    box.replaceChildren();
    if (status.updates.length) {
      box.append(el("p", { className: "mb-1", text: "Changed on Tiled:" }));
      const list = el("ul", { className: "list-unstyled mb-2" });
      status.updates.forEach(function (update) {
        list.append(el("li", {}, [
          el("span", { className: "mono", text: update.name }),
          el("span", {
            text: " — " + update.fields.map(function (f) {
              const was = brief(f.here);
              const now = brief(f.tiled);
              return was === null || now === null
                ? f.name + " changed"
                : f.name + ": " + was + " → " + now;
            }).join("; "),
          }),
        ]));
      });
      box.append(list);
    }
    if (status.conflicts.length) {
      box.append(el("p", { className: "mb-1", text: "Changed here and on Tiled:" }));
      const list = el("ul", { className: "list-unstyled mb-0" });
      status.conflicts.forEach(function (conflict) {
        const resolve = el("button", {
          type: "button", className: "btn btn-sm btn-outline-warning py-0 ms-2",
          text: "Resolve…",
        });
        resolve.addEventListener("click", function () {
          openConflict(conflict);
        });
        list.append(el("li", { className: "text-warning-emphasis" }, [
          el("span", { className: "mono", text: conflict.name }),
          el("span", {
            text: " — " + conflict.fields.map(function (f) {
              return f.name;
            }).join(", "),
          }),
          state.writable ? resolve : null,
        ]));
      });
      box.append(list);
    }
    if (!status.updates.length && !status.conflicts.length) {
      box.append(el("p", { className: "text-secondary mb-0", text: status.message }));
    }
    if ((status.share_fits || []).length) {
      box.append(el("p", {
        className: "mb-1 mt-2",
        text: "Starred before this project synced, not on Tiled yet: " +
          status.share_fits.join(", "),
      }));
      if (state.writable) {
        const share = el("button", {
          type: "button", className: "btn btn-sm btn-outline-primary",
          id: "expt-sync-share-fits", text: "Share fits",
        });
        share.addEventListener("click", async function () {
          share.disabled = true;
          try {
            window.NRWSync.show(await api("POST", "/api/sync/share-fits", {}));
            message("Shared the fits on Tiled.", "success");
          } catch (error) {
            share.disabled = false;
            message("Sharing fits: " + error.message, "danger");
          }
        });
        box.append(share);
      }
    }
    if ((status.rebuild || []).length) {
      box.append(el("p", { className: "mb-1 mt-2", text: "Fits on Tiled only:" }));
      const list = el("ul", { className: "list-unstyled mb-0" });
      status.rebuild.forEach(function (fitId) {
        const rebuild = el("button", {
          type: "button", className: "btn btn-sm btn-outline-secondary py-0 ms-2",
          text: "Rebuild here",
          title: "copy it into samples/, as nrw tiled pull --fits does",
        });
        rebuild.addEventListener("click", async function () {
          rebuild.disabled = true;
          try {
            const result = await api("POST", "/api/sync/rebuild", { fit: fitId });
            message("Rebuilt " + fitId + ": " + result.written.length + " file(s) written.",
              "success");
            await reload();
            window.NRWSync.show(result.status);
          } catch (error) {
            rebuild.disabled = false;
            message("Rebuilding " + fitId + ": " + error.message, "danger");
          }
        });
        list.append(el("li", {}, [
          el("span", { className: "mono", text: fitId }),
          state.writable ? rebuild : null,
        ]));
      });
      box.append(list);
    }
    if (status.state === "unshared" && state.writable) {
      const share = el("button", {
        type: "button", className: "btn btn-sm btn-outline-primary mt-2",
        id: "expt-sync-share", text: "Share on Tiled",
      });
      share.addEventListener("click", async function () {
        try {
          await window.NRWSync.share();
          message("Shared the catalog on Tiled.", "success");
        } catch (error) {
          message("Sharing on Tiled: " + error.message, "danger");
        }
      });
      box.append(share);
    }
    renderRuns();
    renderSamples();
  }

  async function pullUpdates(request) {
    const result = await api("POST", "/api/sync/pull", request || { choices: {} });
    const parts = [];
    if (result.pulled.length) parts.push("took " + result.pulled.length + " record(s) from Tiled");
    if (result.pushed.length) parts.push("pushed " + result.pushed.length + " merged");
    const text = (parts.length ? parts.join("; ") : "Nothing to take") + "." +
      (result.left.length ? " " + result.left.length + " conflict(s) left to resolve." : "") +
      (result.push_error ? " What was to go back to Tiled was not pushed: " + result.push_error : "");
    said(text.charAt(0).toUpperCase() + text.slice(1), result.applied);
    await reload();
    window.NRWSync.show(result.status);
    return result;
  }

  const conflictDialog = { name: null, fields: [] };

  function openConflict(conflict) {
    conflictDialog.name = conflict.name;
    conflictDialog.fields = conflict.fields;
    $("expt-conflict-title").textContent = conflict.name + ": changed here and on Tiled";
    const box = $("expt-conflict-fields");
    box.replaceChildren();
    conflict.fields.forEach(function (f, i) {
      const option = function (side, label, value) {
        const id = "expt-conflict-" + i + "-" + side;
        return el("div", { className: "form-check" }, [
          el("input", {
            className: "form-check-input", type: "radio", name: "conflict-" + i,
            id: id, value: side,
          }),
          el("label", { className: "form-check-label", for: id }, [
            el("span", { className: "text-secondary", text: label + ": " }),
            el("span", { className: "expt-conflict-value mono", text: shown(value) }),
          ]),
        ]);
      };
      box.append(el("fieldset", { className: "mb-2" }, [
        el("legend", { className: "form-label mb-1 mono fs-6", text: f.name }),
        option("here", "here", f.here),
        option("tiled", "on Tiled", f.tiled),
        el("div", { className: "form-text mt-0", text: "as both last had it: " + shown(f.base) }),
      ]));
    });
    $("expt-conflict-status").textContent = "";
    $("expt-conflict-dialog").showModal();
  }

  async function useChoices(event) {
    event.preventDefault();
    const picked = {};
    const seen = {};
    let missing = false;
    conflictDialog.fields.forEach(function (f, i) {
      const chosen = document.querySelector('input[name="conflict-' + i + '"]:checked');
      if (chosen) picked[f.name] = chosen.value;
      else missing = true;
      seen[f.name] = f.tiled;
    });
    if (missing) {
      $("expt-conflict-status").textContent = "Choose a value for every field.";
      return;
    }
    try {
      // This record alone, and Tiled's value only as it was shown.
      const result = await pullUpdates({
        choices: { [conflictDialog.name]: picked },
        seen: { [conflictDialog.name]: seen },
        only: [conflictDialog.name],
      });
      if (result.left.length) {
        $("expt-conflict-status").textContent =
          "Tiled's copy changed since this opened: look again, then choose.";
        return;
      }
      $("expt-conflict-dialog").close();
    } catch (error) {
      $("expt-conflict-status").textContent = error.message;
    }
  }

  /* ---------------------------------------------------------------- */
  /* One run, edited from its row                                       */
  /* ---------------------------------------------------------------- */

  /* The button at the end of a run's row: filled when the run has notes,
   * which its tooltip shows. */
  function editButton(row) {
    const button = el("button", {
      type: "button",
      className: "btn btn-sm py-0 " + (row.note ? "btn-secondary" : "btn-outline-secondary"),
      text: "edit",
      title: row.note || "edit this measurement",
      "aria-label": "edit run " + row.run,
    });
    button.addEventListener("click", function () {
      openRunDialog(row.key);
    });
    return button;
  }

  /* The run the dialog shows, the revision its Save is made against, and
   * the values it was filled with: a field still at them was not touched. */
  const runDialog = { key: null, rev: 0, shown: {} };

  /* A type never set is the first choice, which is what the chooser shows. */
  function defaultType() {
    return (state.payload.measurement_types || [])[0] || "steady";
  }

  /* A run's record, in the dialog's terms. */
  function rowValues(row) {
    return {
      sample_id: row.sample || "",
      measurement: row.measurement || defaultType(),
      condition: row.condition || "",
      include: row.include !== false,
      note: row.note || "",
      name: row.name || "",
      segments: row.segment_count || null,
    };
  }

  /* What the dialog holds now. */
  function runDialogValues() {
    const select = $("expt-run-sample");
    return {
      sample_id: select.value === "__new__"
        ? $("expt-run-new-sample").value.trim()
        : select.value,
      measurement: $("expt-run-type-slot").querySelector(".expt-type-field").typeValue(),
      condition: $("expt-run-condition").value.trim(),
      include: $("expt-run-used").checked,
      note: $("expt-run-note").value,
      name: $("expt-run-name").value.trim(),
      segments: segmentsTyped(),
    };
  }

  /* The segment count typed: null when left empty; what was typed otherwise,
     a whole number or not, for the server to accept or refuse. */
  function segmentsTyped() {
    const text = $("expt-run-segments").value.trim();
    if (text === "") return null;
    const number = Number(text);
    return Number.isFinite(number) ? number : text;
  }

  function setRunDialogField(name, value) {
    if (name === "sample_id") {
      const select = $("expt-run-sample");
      select.replaceChildren(el("option", { value: "", text: "unassigned" }));
      state.samples.filter(function (card) {
        return card.managed;
      }).forEach(function (card) {
        select.append(el("option", { value: card.id, text: card.id }));
      });
      select.append(el("option", { value: "__new__", text: "new sample…" }));
      select.value = value;
      $("expt-run-new-sample").classList.add("d-none");
    } else if (name === "measurement") {
      $("expt-run-type-slot").replaceChildren(typeField(value, "measurement type"));
    } else if (name === "condition") {
      $("expt-run-condition").value = value;
    } else if (name === "include") {
      $("expt-run-used").checked = value;
      describeUsed();
    } else if (name === "name") {
      $("expt-run-name").value = value;
    } else if (name === "segments") {
      $("expt-run-segments").value = value === null ? "" : String(value);
    } else {
      $("expt-run-note").value = value;
    }
  }

  function describeUsed() {
    $("expt-run-used-label").textContent = $("expt-run-used").checked ? "used" : "excluded";
  }

  // A clock beside an editor: the history of the record it edits, in a new tab.
  function pointClock(id, record) {
    const clock = $(id);
    clock.href = "/history?record=" + encodeURIComponent(record);
    clock.setAttribute("aria-label", "history of " + record + ", in a new tab");
  }

  function openRunDialog(key) {
    const row = state.rows.get(key);
    if (!row) return;
    runDialog.key = key;
    runDialog.rev = row.rev;
    runDialog.shown = rowValues(row);
    $("expt-run-dialog-title").textContent = "Run " + row.run;
    pointClock("expt-run-clock", "runs/" + row.run + "-" + row.kind);
    $("expt-run-dialog-about").textContent = row.title || "";
    // What an empty name reads as.
    $("expt-run-name").placeholder = row.title || "";
    Object.entries(runDialog.shown).forEach(function ([name, value]) {
      setRunDialogField(name, value);
    });
    const off = !state.writable;
    [
      "expt-run-name", "expt-run-segments", "expt-run-sample", "expt-run-new-sample",
      "expt-run-condition", "expt-run-used", "expt-run-note", "expt-run-save",
    ].forEach(function (id) {
      $(id).disabled = off;
    });
    $("expt-run-type-slot").querySelector(".expt-type-field").disable(off);
    $("expt-run-status").textContent = off ? "View only." : "";
    const dialog = $("expt-run-dialog");
    if (!dialog.open) dialog.showModal();
  }

  async function saveRunDialog(event) {
    event.preventDefault();
    const dialog = $("expt-run-dialog");
    const status = $("expt-run-status");
    const row = state.rows.get(runDialog.key);
    if (!row) {
      status.textContent =
        "This run is no longer listed, so it cannot be saved. Copy your notes before closing.";
      return;
    }
    const values = runDialogValues();
    if ($("expt-run-sample").value === "__new__" && !values.sample_id) {
      status.textContent = "Type the new sample's id.";
      return;
    }
    const was = rowValues(row);
    const changed = {};
    Object.keys(values).forEach(function (name) {
      if (values[name] !== was[name]) changed[name] = values[name];
    });
    if ("sample_id" in changed && !changed.sample_id) changed.sample_id = null;
    if (!Object.keys(changed).length) {
      dialog.close();
      return;
    }
    try {
      const saved = await api("PUT", "/api/experiment/runs", {
        changes: [{ run: row.key, base_rev: runDialog.rev, fields: changed }],
      });
      saved.runs.forEach(function (r) {
        state.rows.set(r.key, r);
      });
      state.samples = saved.samples;
      renderRuns();
      renderBulk();  // a type or a sample added here is a choice there now
      renderSamples();
      // sample.md carries the run's notes, and leaves out an excluded run.
      if (state.editing) await refreshPreview(state.editing);
      dialog.close();
      said("Saved run " + row.run + ".", saved.applied);
      refreshLeft();
    } catch (error) {
      if (error.status === 409) {
        // Saved elsewhere meanwhile: the page reloads behind the dialog. A
        // field not touched here follows that save; one typed in stays, and
        // the next Save puts it over what they saved.
        await reload();
        const now = state.rows.get(runDialog.key);
        if (now) {
          const theirs = rowValues(now);
          const typed = runDialogValues();
          Object.keys(theirs).forEach(function (name) {
            if (typed[name] === runDialog.shown[name]) setRunDialogField(name, theirs[name]);
          });
          runDialog.shown = theirs;
          runDialog.rev = now.rev;
        }
        status.textContent = savedElsewhere("This run");
      } else {
        status.textContent = error.message;
      }
    }
  }

  /* ---------------------------------------------------------------- */
  /* The rail's width                                                   */
  /* ---------------------------------------------------------------- */

  /* Dragging the splitter sets the rail's width on the landscape, where the
   * grid reads it; the width is kept in this browser. */
  const RAIL_WIDTH_KEY = "nrw.experiment.rail-width";

  function setRailWidth(px) {
    const landscape = $("expt-landscape");
    if (px === null) landscape.style.removeProperty("--rail-width");
    else landscape.style.setProperty("--rail-width", px + "px");
    try {
      if (px === null) window.localStorage.removeItem(RAIL_WIDTH_KEY);
      else window.localStorage.setItem(RAIL_WIDTH_KEY, String(px));
    } catch (error) {
      /* storage refused: the width lasts for this page */
    }
  }

  function clampRailWidth(px) {
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    return Math.round(Math.min(Math.max(px, 16 * rem), window.innerWidth * 0.6));
  }

  function wireSplitter() {
    const splitter = $("expt-splitter");
    const rail = $("expt-landscape").querySelector(".rail");
    let stored = null;
    try {
      stored = parseFloat(window.localStorage.getItem(RAIL_WIDTH_KEY));
    } catch (error) {
      /* storage refused */
    }
    if (stored > 0) setRailWidth(clampRailWidth(stored));
    splitter.addEventListener("pointerdown", function (event) {
      if (event.button !== 0) return;
      event.preventDefault();
      const from = event.clientX;
      const width = rail.getBoundingClientRect().width;
      function move(e) {
        setRailWidth(clampRailWidth(width + (from - e.clientX)));
      }
      function stop() {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointercancel", stop);
        document.body.classList.remove("expt-resizing");
      }
      document.body.classList.add("expt-resizing");
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", stop, { once: true });
      window.addEventListener("pointercancel", stop);
    });
    splitter.addEventListener("dblclick", function () {
      setRailWidth(null);
    });
    splitter.addEventListener("keydown", function (event) {
      const step = { ArrowLeft: 32, ArrowRight: -32 }[event.key];
      if (!step) return;
      event.preventDefault();
      setRailWidth(clampRailWidth(rail.getBoundingClientRect().width + step));
    });
  }

  /* ---------------------------------------------------------------- */
  /* Wiring                                                             */
  /* ---------------------------------------------------------------- */

  function renderAll() {
    renderHeader();
    renderProblems(state.payload.problems);
    renderRuns();
    renderBulk();
    renderContext();
    renderSamples();
  }

  document.querySelectorAll("#expt-filters button").forEach(function (button) {
    button.addEventListener("click", function () {
      state.filter = button.dataset.filter;
      document.querySelectorAll("#expt-filters button").forEach(function (other) {
        other.classList.toggle("active", other === button);
      });
      renderRuns();
    });
  });
  $("expt-search").addEventListener("input", function (event) {
    state.search = event.target.value;
    renderRuns();
  });
  $("expt-select-all").addEventListener("change", function (event) {
    visibleRows().forEach(function (row) {
      if (event.target.checked) state.selected.add(row.key);
      else state.selected.delete(row.key);
    });
    renderRuns();
    renderBulk();
    scheduleQuickLook();
  });
  $("expt-sample").addEventListener("change", function () {
    state.sampleChosen = $("expt-sample").value;
    renderBulk();
  });
  $("expt-assign").addEventListener("click", assign);
  $("expt-unassign").addEventListener("click", function () {
    editRuns({ sample_id: null }, "Unassigned");
  });
  $("expt-exclude").addEventListener("click", function () {
    editRuns({ include: false }, "Excluded");
  });
  $("expt-include").addEventListener("click", function () {
    editRuns({ include: true }, "Included");
  });
  $("expt-form").addEventListener("submit", saveSample);
  $("expt-context-form").addEventListener("submit", saveContext);
  $("expt-adopt").addEventListener("click", showAdoptPlan);
  $("expt-run-form").addEventListener("submit", saveRunDialog);
  $("expt-sync-pull").addEventListener("click", async function () {
    try {
      await pullUpdates({ choices: {} });
    } catch (error) {
      message("Pulling from Tiled: " + error.message, "danger");
    }
  });
  $("expt-conflict-form").addEventListener("submit", useChoices);
  $("expt-conflict-cancel").addEventListener("click", function () {
    $("expt-conflict-dialog").close();
  });
  $("expt-run-cancel").addEventListener("click", function () {
    $("expt-run-dialog").close();
  });
  $("expt-run-used").addEventListener("change", describeUsed);
  $("expt-run-sample").addEventListener("change", function () {
    const fresh = $("expt-run-sample").value === "__new__";
    $("expt-run-new-sample").classList.toggle("d-none", !fresh);
    if (fresh) $("expt-run-new-sample").focus();
  });
  wireSplitter();

  load(initial);
  refreshLeft();
  if (window.NRWSync) window.NRWSync.onChange(renderSync);
  firstLook(initial.scan);
  setInterval(poll, POLL_MS);
})();
