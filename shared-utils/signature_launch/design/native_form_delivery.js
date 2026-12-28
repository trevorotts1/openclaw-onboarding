/*
 * The interest popup's delivery: the consumer interest_popup.js opens the popup; this fills it with the
 * owner's own Convert and Flow form (the popup's data-form-id) straight away. The visitor fills in and
 * presses that form's button once; Convert and Flow itself makes the contact, runs the form's hidden marks
 * and shows its thank-you or goes to its next page. Nothing here imitates a send: "Your details are in"
 * shows only after the form reports a contact it has taken.
 * The visitor's details stay inside the form, never in a web address, so no address carries them on.
 * Only the page's own labels (visit mark, ad labels) travel in the form's address.
 * If the filling in ever stops working the visitor meets an empty form that still delivers.
 */
(function () {
  "use strict";
  var HOST = "https://api.leadconnectorhq.com";
  function open_owner_form(fields) {
    var overlay = document.querySelector(".sl-popup-overlay[data-form-id]");
    var form = overlay && overlay.querySelector("form");
    if (!form || form.querySelector("iframe")) return;
    var prefix = overlay.id.replace(/-overlay$/, "");
    var id = overlay.getAttribute("data-form-id");
    var frame = document.createElement("iframe");
    window.addEventListener("message", function (message) {
      if (message.source !== frame.contentWindow || message.origin !== HOST || !Array.isArray(message.data)) return;
      if (message.data[0] === "iframeLoaded") {
        var known = {};
        new URLSearchParams(window.location.search).forEach(function (value, key) { known[key] = value; });
        frame.contentWindow.postMessage(["query-params", Object.assign(known, fields || {}),
          window.location.href, document.referrer, frame.id], HOST);
      } else if (message.data[0] === "set-sticky-contacts") {
        window.slInterestPopup.markVerified(prefix, { source: "native_form", form_id: id });
      }
    });
    form.querySelectorAll(".sl-field, .sl-consent, .sl-popup-submit").forEach(function (part) {
      part.style.display = "none";
    });
    frame.id = "inline-" + id;
    frame.title = "Sign-up form";
    frame.setAttribute("data-form-id", id);
    frame.style.cssText = "width:100%;height:38rem;border:0";
    frame.src = HOST + "/widget/form/" + encodeURIComponent(id) + window.location.search;
    form.appendChild(frame);
  }
  document.querySelectorAll("[data-sl-popup-open]").forEach(function (trigger) {
    trigger.addEventListener("click", function () { open_owner_form(); });
  });
  document.addEventListener("sl:interest-capture", function (event) {
    open_owner_form(event.detail && event.detail.fields);
  });
})();
