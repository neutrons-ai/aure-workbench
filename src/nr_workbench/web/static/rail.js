/* The landscape's side column, made wider or narrower by dragging its handle.
 *
 * The width is the CSS variable --rail-width on the landscape. It is kept in
 * this browser's localStorage under the handle's data-rail ("fit", "sample"),
 * so every fit page opens at one width and every sample page at another. A
 * double-click on the handle goes back to the stylesheet's default.
 */
"use strict";

(function () {
  /* Narrower than 16rem and the parameter tables wrap every cell. */
  const MIN_PX = 256;
  /* The plots keep at least this share of the landscape. */
  const MAX_FRACTION = 0.7;

  function key(handle) {
    return "nrw.rail." + (handle.dataset.rail || "page");
  }

  function remembered(handle) {
    try {
      return Number(window.localStorage.getItem(key(handle))) || null;
    } catch (error) {
      return null;
    }
  }

  function remember(handle, px) {
    try {
      if (px === null) {
        window.localStorage.removeItem(key(handle));
      } else {
        window.localStorage.setItem(key(handle), String(Math.round(px)));
      }
    } catch (error) {
      /* Storage refused (a private window): the width lasts for this page. */
    }
  }

  function clamp(landscape, px) {
    const most = landscape.getBoundingClientRect().width * MAX_FRACTION;
    return Math.max(MIN_PX, Math.min(px, most));
  }

  function apply(landscape, px) {
    if (px === null) {
      landscape.style.removeProperty("--rail-width");
    } else {
      landscape.style.setProperty("--rail-width", Math.round(px) + "px");
    }
  }

  /* Plotly's responsive plots follow the window, not their container. */
  function replot() {
    window.dispatchEvent(new Event("resize"));
  }

  function wire(handle) {
    const landscape = handle.parentElement;
    const rail = handle.nextElementSibling;
    const saved = remembered(handle);
    if (saved) apply(landscape, clamp(landscape, saved));

    handle.addEventListener("pointerdown", function (down) {
      if (down.button !== 0) return;
      down.preventDefault();
      handle.setPointerCapture(down.pointerId);
      handle.classList.add("dragging");
      const startX = down.clientX;
      const startWidth = rail.getBoundingClientRect().width;
      let width = startWidth;

      function move(event) {
        width = clamp(landscape, startWidth + (startX - event.clientX));
        apply(landscape, width);
      }
      function up() {
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", up);
        handle.removeEventListener("pointercancel", up);
        handle.classList.remove("dragging");
        if (width !== startWidth) {
          remember(handle, width);
          replot();
        }
      }
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
      handle.addEventListener("pointercancel", up);
    });

    handle.addEventListener("dblclick", function () {
      apply(landscape, null);
      remember(handle, null);
      replot();
    });

    /* A width chosen on a wide window must still leave the plots room on a
     * narrower one; widening again restores what was chosen. */
    window.addEventListener("resize", function () {
      const chosen = remembered(handle);
      if (chosen) apply(landscape, clamp(landscape, chosen));
    });
  }

  document.querySelectorAll(".rail-handle").forEach(wire);
})();
