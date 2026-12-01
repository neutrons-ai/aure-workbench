/* The "?" buttons: each opens and closes the explanation it names.
 *
 * A button with data-toggles="ID" shows or hides the element with that id,
 * and says which in aria-expanded. Several buttons may name one explanation.
 */
"use strict";

(function () {
  document.querySelectorAll("[data-toggles]").forEach(function (button) {
    const target = document.getElementById(button.dataset.toggles);
    if (!target) return;
    button.setAttribute("aria-controls", target.id);
    button.setAttribute("aria-expanded", String(!target.hidden));
    button.addEventListener("click", function () {
      target.hidden = !target.hidden;
      document
        .querySelectorAll('[data-toggles="' + target.id + '"]')
        .forEach(function (each) {
          each.setAttribute("aria-expanded", String(!target.hidden));
        });
    });
  });
})();
