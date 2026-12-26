// اختيار صفوف المخالفات، وإلزام السبب عند القبول. الخادم يفحص السبب أيضاً.
"use strict";

const requireReason = () => {
  const status = document.getElementById("decision_status");
  if (status) document.getElementById("decision_reason").required = status.value === "accepted";
};

document.addEventListener("change", (event) => {
  if (event.target.id === "pick-all") {
    for (const box of document.querySelectorAll("[name=finding]")) box.checked = event.target.checked;
  }
  requireReason();
});
document.addEventListener("htmx:afterSwap", requireReason);
requireReason();
