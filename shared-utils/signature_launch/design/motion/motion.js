/* Signature Launch motion kit. The page is whole without it: see README.md. */
(function (w, d) {
  "use strict";
  var WAIT = "sl-motion-wait"; /* motion.css hides nothing without this class */

  function start() {
    if (w.slMotion) return; /* both events fired, or the kit is here twice */
    w.slMotion = true;
    var kit = d.querySelector("[data-sl-motion]");
    var level = kit && kit.getAttribute("data-sl-motion");
    var moves = /^(soft|lively)$/.test(level) && "IntersectionObserver" in w;
    var button = d.querySelector(
      '[data-block="sticky-phone-button"]:not([data-appears="from_start"])');

    if (moves) {
      var seen = new w.IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
          if (!e.isIntersecting) e.target.classList.add(WAIT);
        });
        /* second, so a section that came and went in one batch stays shown */
        entries.forEach(function (e) {
          if (!e.isIntersecting) return;
          e.target.classList.remove(WAIT);
          seen.unobserve(e.target);
        });
      });
      d.querySelectorAll("[data-section]").forEach(function (el) {
        if (el === button || el.parentElement.closest("[data-section]")) return;
        el.classList.add("sl-motion-" + level);
        seen.observe(el);
      });
    }
    if (button) {
      if (moves) button.classList.add("sl-motion-" + level);
      var place = function () {
        button.classList.toggle(WAIT, w.scrollY < w.innerHeight);
      };
      w.addEventListener("scroll", place, { passive: true });
      place();
    }
  }

  /* capture: heard from the document and from the window. The fall-back is load:
     DOMContentLoaded comes before the page builder has hydrated the page. */
  w.addEventListener("hydrationDone", start, true);
  if (d.readyState === "complete") start();
  else w.addEventListener("load", start);
})(window, document);
