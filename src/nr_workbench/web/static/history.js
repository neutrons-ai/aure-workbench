/* "Show Tiled's versions", on a fit's page and on the history page: a
 * record on Tiled, version by version, read from the button's data-url with
 * the person's login when they ask for it. On the history page, choosing a
 * record shows its history.
 *
 * Every value is set as text: a version's signature and its notes come from
 * whoever pushed it.
 */
"use strict";

(function () {
  const picker = document.getElementById("history-record");
  if (picker) picker.addEventListener("change", () => picker.form.submit());

  const button = document.getElementById("tiled-history-load");
  const out = document.getElementById("tiled-history");
  if (!button || !out) return;

  function line(text, className) {
    const div = document.createElement("div");
    div.className = className || "text-secondary";
    div.textContent = text;
    return div;
  }

  // One field a version changed: inline when short, its differences in a
  // toggle when not. The first version says what it was made with.
  function change(field, first) {
    const name = document.createElement("span");
    name.className = "mono";
    name.textContent = field.name;
    if (field.diff === null) {
      const div = document.createElement("div");
      div.className = "history-field";
      div.append(name, first ? `: ${field.now}` : `: ${field.was} → ${field.now}`);
      return div;
    }
    const details = document.createElement("details");
    details.className = "history-version";
    const summary = document.createElement("summary");
    summary.append(name, first ? ": as made" : ": what changed");
    const pre = document.createElement("pre");
    pre.className = "diff";
    for (const d of field.diff) {
      const span = document.createElement("span");
      span.className = `diff-line diff-${d.kind}`;
      span.textContent = d.line;
      pre.append(span);
    }
    details.append(summary, pre);
    return details;
  }

  function render(body) {
    out.replaceChildren(line(body.where, "mono text-secondary"));
    const list = document.createElement("ol");
    list.className = "history mb-0 mt-1";
    for (const version of body.versions) {
      const item = document.createElement("li");
      const title = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = `version ${version.number}` + (version.current ? " (now)" : "");
      title.append(name, " ", version.signature);
      item.append(title);
      if (version.replaced_at) item.append(line(`replaced ${version.replaced_at}`));
      if (version.changed === null) {
        item.append(line("the first version on Tiled"));
      } else {
        const what = version.changed.length
          ? version.changed.join(", ")
          : "nothing but who pushed it and when";
        item.append(line(`changed: ${what}`));
      }
      for (const field of version.fields || []) {
        item.append(change(field, version.changed === null));
      }
      for (const [file, seen] of Object.entries(version.notes || {})) {
        const badge = document.createElement("span");
        badge.className =
          "badge me-1 " + (seen === "not seen here" ? "text-bg-warning" : "text-bg-light");
        badge.textContent = `${file}: ${seen}`;
        item.append(badge);
      }
      list.append(item);
    }
    out.append(list);
  }

  button.addEventListener("click", async function () {
    button.disabled = true;
    out.replaceChildren(line("Reading Tiled…"));
    try {
      const response = await fetch(button.dataset.url);
      const body = await response.json();
      if (!response.ok) {
        out.replaceChildren(
          line(body.error || `Tiled could not be read (${response.status}).`)
        );
        button.disabled = false;
        return;
      }
      render(body);
      button.textContent = "Read Tiled again";
      button.disabled = false;
    } catch (error) {
      out.replaceChildren(line(`Tiled could not be read: ${error}`));
      button.disabled = false;
    }
  });
})();
