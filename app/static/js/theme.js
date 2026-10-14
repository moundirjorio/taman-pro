// Appliquer le thème avant le premier rendu, même si le stockage est bloqué.
(function () {
  "use strict";
  var saved = null;
  try { saved = localStorage.getItem("taman-theme"); } catch (_) {}
  var dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme = saved === "light" || saved === "dark"
    ? saved : (dark ? "dark" : "light");
})();
