"use strict";
// Progressive enhancement for the authenticated, server-rendered Work handoff.
// Clipboard access is attempted only after a user click. No network requests.
(() => {
  const button = document.getElementById("copy-work-prompt");
  const field = document.getElementById("work-prompt");
  const status = document.getElementById("copy-work-status");
  if (!button || !field || !status) return;
  button.hidden = false;
  button.addEventListener("click", async () => {
    status.textContent = "";
    if (window.isSecureContext && navigator.clipboard &&
        typeof navigator.clipboard.writeText === "function") {
      try {
        await navigator.clipboard.writeText(field.value);
        status.textContent = "Auftrag kopiert.";
        return;
      } catch (_) {
        // E.g. remote desktop clipboard permission or unsupported browser.
      }
    }
    field.focus();
    field.select();
    try {
      if (typeof document.execCommand === "function" &&
          document.execCommand("copy")) {
        status.textContent = "Auftrag kopiert.";
        return;
      }
    } catch (_) {
      // Leave the text selected so keyboard copying remains possible.
    }
    status.textContent = "Kopieren blockiert. Text markiert – bitte Strg+C drücken.";
  });
})();
