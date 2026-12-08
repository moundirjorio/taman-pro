// Espace vendeur : animations et aides pour « Mes annonces » et « Déposer une annonce ».
// Amélioration progressive : les pages restent utilisables sans JavaScript.
(function () {
  "use strict";

  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var fmt = function (n) { return Math.round(n).toLocaleString("fr-FR").replace(/[  ]/g, " "); };
  var page = document.querySelector(".seller-page");
  if (!page) return;

  // ---------- Compteurs ----------
  page.querySelectorAll("[data-count]").forEach(function (el) {
    var to = parseFloat(el.dataset.count) || 0;
    if (reduce || !to) return;
    var start = null;
    var step = function (t) {
      if (start === null) start = t;
      var p = Math.min(1, (t - start) / 1400);
      el.textContent = fmt(to * (1 - Math.pow(1 - p, 4)));
      if (p < 1) requestAnimationFrame(step);
    };
    el.textContent = "0";
    setTimeout(function () { requestAnimationFrame(step); }, 250);
  });

  // ---------- Anneau du taux de vente ----------
  page.querySelectorAll(".sl-ring-fg").forEach(function (ring) {
    var rate = ring.style.getPropertyValue("--rate");
    if (reduce) return;
    ring.style.setProperty("--rate", 0);
    setTimeout(function () { ring.style.setProperty("--rate", rate); }, 300);
  });

  // ---------- Filtres Toutes / En ligne / Vendues ----------
  var tabs = page.querySelectorAll(".sl-tab");
  var emptyFilter = page.querySelector(".sl-empty-filter");
  tabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      var filter = tab.dataset.filter, shown = 0;
      tabs.forEach(function (t) {
        var on = t === tab;
        t.classList.toggle("is-active", on);
        t.setAttribute("aria-selected", String(on));
      });
      page.querySelectorAll(".sl-card[data-status]").forEach(function (card) {
        var visible = filter === "all" || card.dataset.status === filter;
        card.hidden = !visible;
        if (visible) {
          shown++;
          if (!reduce) { card.style.animation = "none"; void card.offsetWidth; card.style.animation = ""; }
        }
      });
      if (emptyFilter) emptyFilter.hidden = shown > 0;
    });
  });

  // ---------- Formulaire de dépôt ----------
  var form = page.querySelector("[data-listing-form]");
  if (!form) return;

  var steps = Array.prototype.slice.call(form.querySelectorAll("[data-step]"));
  var links = page.querySelectorAll("[data-step-link]");
  var bar = form.querySelector("[data-progress-bar]");
  var label = form.querySelector("[data-progress-label]");
  var photoInput = form.querySelector("[data-photo-input]");
  var existingPhotos = photoInput ? parseInt(photoInput.dataset.existing, 10) || 0 : 0;

  var filled = function (el) {
    if (el.type === "file") return el.files.length > 0 || existingPhotos > 0;
    if (el.type === "checkbox") return el.checked;
    return el.value.trim() !== "" && (!el.minLength || el.minLength < 0 || el.value.trim().length >= el.minLength);
  };
  var updateProgress = function () {
    var total = 0, done = 0;
    steps.forEach(function (step, i) {
      var fields = step.querySelectorAll("input[required], select[required], textarea[required]");
      var stepDone = true;
      fields.forEach(function (f) { total++; if (filled(f)) done++; else stepDone = false; });
      if (step.id === "etape-photos") { total++; var ok = photoInput && filled(photoInput); if (ok) done++; stepDone = !!ok; }
      step.classList.toggle("is-done", stepDone);
      if (links[i]) links[i].classList.toggle("is-done", stepDone);
    });
    var pct = total ? Math.round(done / total * 100) : 0;
    if (bar) bar.style.width = pct + "%";
    if (label) label.textContent = pct === 100 ? "Prête à publier ✓" : pct + " % complété";
  };
  form.addEventListener("input", updateProgress);
  form.addEventListener("change", updateProgress);
  updateProgress();

  // Étape courante (surlignée pendant le défilement)
  if ("IntersectionObserver" in window) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        var i = steps.indexOf(e.target);
        steps.forEach(function (s, j) { s.classList.toggle("is-current", j === i); });
        links.forEach(function (l, j) { l.classList.toggle("is-current", j === i); });
      });
    }, { rootMargin: "-40% 0px -55% 0px" });
    steps.forEach(function (s) { io.observe(s); });
  }
  form.addEventListener("focusin", function (e) {
    var step = e.target.closest("[data-step]");
    if (!step) return;
    var i = steps.indexOf(step);
    steps.forEach(function (s, j) { s.classList.toggle("is-current", j === i); });
    links.forEach(function (l, j) { l.classList.toggle("is-current", j === i); });
  });

  // ---------- Aperçu en direct ----------
  var preview = page.querySelector(".sf-preview");
  if (preview) {
    var val = function (name) { var f = form.elements[name]; return f ? f.value.trim() : ""; };
    var defaults = {};
    preview.querySelectorAll("[data-preview]").forEach(function (el) { defaults[el.dataset.preview] = el.textContent; });
    var titleEl = preview.querySelector("[data-preview-title]");
    var priceEl = preview.querySelector("[data-preview-price]");
    var flash = function (el) { if (reduce) return; el.classList.remove("sf-flash"); void el.offsetWidth; el.classList.add("sf-flash"); };
    var renderPreview = function (e) {
      var changed = e && e.target ? e.target.name : null;
      preview.querySelectorAll("[data-preview]").forEach(function (el) {
        var key = el.dataset.preview, v = val(key);
        if (key === "mileage_km" && v) v = fmt(parseInt(v, 10) || 0);
        el.textContent = v ? v + (el.dataset.suffix || "") : defaults[key];
        el.classList.toggle("is-empty", !v);
        if (changed === key) flash(el);
      });
      var auto = [val("brand"), val("model"), val("year")].filter(Boolean).join(" ");
      var title = val("title") || auto;
      titleEl.textContent = title || "Votre voiture";
      titleEl.classList.toggle("is-empty", !title);
      var price = parseInt(val("price_mad"), 10);
      priceEl.textContent = price ? fmt(price) + " MAD" : "— MAD";
      priceEl.classList.toggle("is-empty", !price);
      if (changed === "price_mad") flash(priceEl);
    };
    form.addEventListener("input", renderPreview);
    form.addEventListener("change", renderPreview);
    renderPreview();
  }

  // ---------- Description : compteur et idées ----------
  var desc = form.elements.description;
  var counter = form.querySelector("[data-counter-for=description]");
  var updateCounter = function () {
    if (!desc || !counter) return;
    var n = desc.value.trim().length;
    counter.textContent = n < 20 ? "Encore " + (20 - n) + " caractère" + (20 - n > 1 ? "s" : "") + " minimum" : n + " caractères · parfait";
    counter.classList.toggle("is-ok", n >= 20);
  };
  if (desc) { desc.addEventListener("input", updateCounter); updateCounter(); }
  form.querySelectorAll("[data-idea]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var idea = btn.dataset.idea;
      var current = desc.value.trim();
      desc.value = current ? current.replace(/[.\s]*$/, "") + ". " + idea + "." : idea + ".";
      btn.classList.add("is-used");
      desc.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });

  // ---------- Glisser-déposer des photos ----------
  var drop = form.querySelector("[data-dropzone]");
  var dropCount = form.querySelector("[data-drop-count]");
  var previewPhoto = page.querySelector("[data-preview-photo]");
  if (drop && photoInput) {
    ["dragenter", "dragover"].forEach(function (type) {
      drop.addEventListener(type, function (e) { e.preventDefault(); drop.classList.add("is-over"); });
    });
    ["dragleave", "dragend", "drop"].forEach(function (type) {
      drop.addEventListener(type, function () { drop.classList.remove("is-over"); });
    });
    drop.addEventListener("drop", function (e) {
      e.preventDefault();
      if (!e.dataTransfer || !e.dataTransfer.files.length) return;
      try {
        photoInput.files = e.dataTransfer.files;
        photoInput.dispatchEvent(new Event("change", { bubbles: true }));
      } catch (_) {}
    });
    photoInput.addEventListener("change", function () {
      var n = photoInput.files.length;
      if (dropCount) dropCount.textContent = n ? n + " photo" + (n > 1 ? "s" : "") + " sélectionnée" + (n > 1 ? "s" : "") : "";
      if (previewPhoto && n) {
        previewPhoto.src = URL.createObjectURL(photoInput.files[0]);
        previewPhoto.classList.remove("placeholder");
      }
      updateProgress();
    });
  }

  // ---------- Photos allégées avant l'envoi ----------
  // L'hébergeur (Vercel) refuse les envois de plus de 4,5 Mo : chaque photo est réduite à 1280 px
  // et recompressée en JPEG (environ 200 Ko). Sans JavaScript, les photos partent telles quelles.
  var MAX_SIDE = 1280;
  var shrinking = null;
  var shrinkPhoto = function (file) {
    if (!/^image\/(jpeg|png|webp)$/.test(file.type) || file.size < 250 * 1024) return Promise.resolve(file);
    return new Promise(function (resolve) {
      var url = URL.createObjectURL(file);
      var img = new Image();
      img.onload = function () {
        URL.revokeObjectURL(url);
        var scale = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
        var canvas = document.createElement("canvas");
        canvas.width = Math.round(img.naturalWidth * scale);
        canvas.height = Math.round(img.naturalHeight * scale);
        var ctx = canvas.getContext("2d");
        ctx.fillStyle = "#fff";  // fond blanc pour les PNG transparents
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        canvas.toBlob(function (blob) {
          if (!blob || blob.size >= file.size) return resolve(file);
          var name = file.name.replace(/\.[^.]+$/, "") + ".jpg";
          resolve(new File([blob], name, { type: "image/jpeg", lastModified: Date.now() }));
        }, "image/jpeg", 0.8);
      };
      img.onerror = function () { URL.revokeObjectURL(url); resolve(file); };
      img.src = url;
    });
  };
  if (photoInput && window.DataTransfer && window.File) {
    photoInput.addEventListener("change", function () {
      if (photoInput.dataset.shrunk === "1") { photoInput.dataset.shrunk = ""; return; }
      var files = Array.prototype.slice.call(photoInput.files);
      if (!files.length) return;
      shrinking = Promise.all(files.map(shrinkPhoto)).then(function (out) {
        var dt = new DataTransfer();
        out.forEach(function (f) { dt.items.add(f); });
        photoInput.dataset.shrunk = "1";
        photoInput.files = dt.files;
        photoInput.dispatchEvent(new Event("change", { bubbles: true }));
      }).catch(function () {}).then(function () { shrinking = null; });
    });
    // Envoi demandé pendant la compression : on attend qu'elle se termine
    form.addEventListener("submit", function (e) {
      if (!shrinking) return;
      e.preventDefault();
      var submitter = e.submitter;
      shrinking.then(function () {
        if (form.requestSubmit) form.requestSubmit(submitter || undefined); else form.submit();
      });
    });
  }
})();
