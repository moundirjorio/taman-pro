// Appliquer le thème avant le premier rendu, même si le stockage est bloqué.
(function () {
  "use strict";
  var saved = null;
  try { saved = localStorage.getItem("taman-future-theme"); } catch (_) {}
  document.documentElement.dataset.theme = saved === "light" || saved === "dark"
    ? saved : "dark";
})();
