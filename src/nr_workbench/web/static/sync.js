/* The catalog against Tiled, on every page: the indicator in the nav bar,
 * kept up to date, and NRWSync for a page that shows more of it.
 *
 * The server checks Tiled in the background while a page is open
 * (tiled/catalog_sync.py). This asks for its last answer every half minute, and has it
 * check again when the page comes back into view. Every value is set as text.
 */
"use strict";

(function () {
  const indicator = document.getElementById("nrw-sync");
  if (!indicator) return;
  const writer = indicator.dataset.writer === "true";
  const listeners = [];
  let current = null;

  const SHOWN = {
    "in-sync": ["Tiled ✓", "text-bg-success"],
    updates: [null, "text-bg-info"],
    conflicts: [null, "text-bg-warning"],
    offline: ["Tiled offline", "text-bg-secondary"],
    login: ["Tiled: log in", "text-bg-secondary"],
    unshared: ["Tiled: not shared yet", "text-bg-secondary"],
  };

  function render(status) {
    current = status;
    const shown = SHOWN[status.state];
    indicator.classList.toggle("d-none", !shown);
    if (!shown) return;
    let text = shown[0];
    if (status.state === "updates") text = "Tiled: " + status.updates.length + " update(s)";
    if (status.state === "conflicts") {
      text = "Tiled: " + status.conflicts.length + " conflict(s)";
    }
    const badge = indicator.querySelector(".badge");
    badge.className = "badge " + shown[1];
    badge.textContent = text;
    indicator.title = status.message + (status.checked_at ? " (checked " + status.checked_at + ")" : "");
    listeners.forEach(function (listener) {
      listener(status);
    });
  }

  async function ask(method, path) {
    // A write is sent as JSON, as the server requires of one.
    const init = method === "GET" ? {} : {
      method: method, headers: { "Content-Type": "application/json" }, body: "{}",
    };
    const response = await fetch(path, init);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || "Tiled could not be checked.");
    return body;
  }

  async function refresh() {
    try {
      render(await ask("GET", "/api/sync"));
    } catch (error) {
      render({ state: "offline", message: error.message, updates: [], conflicts: [], records: {} });
    }
  }

  async function check() {
    if (!writer) return refresh();
    try {
      render(await ask("POST", "/api/sync/check"));
    } catch (error) {
      await refresh();
    }
  }

  window.NRWSync = {
    status: function () {
      return current;
    },
    onChange: function (listener) {
      listeners.push(listener);
      if (current) listener(current);
    },
    show: render,
    check: check,
    share: async function () {
      render(await ask("POST", "/api/sync/share"));
    },
  };

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") check();
  });
  setInterval(refresh, 30000);
  check();
})();
