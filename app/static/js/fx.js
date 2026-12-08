// Taman Pro — effets interactifs (apparitions, inclinaison 3D, compteurs, magnétisme…).
// Amélioration progressive : sans ce fichier, le site reste entièrement utilisable.
(function () {
  "use strict";

  var root = document.documentElement;
  window.__tamanFx = true;
  root.classList.add("fx-js");

  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var finePointer = window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  var fmt = function (n) { return Math.round(n).toLocaleString("fr-FR").replace(/[  ]/g, " "); };

  // ---------- Barre de progression + en-tête au défilement + parallaxe ----------
  var progress = document.createElement("div");
  progress.className = "fx-progress";
  progress.setAttribute("aria-hidden", "true");
  document.body.appendChild(progress);
  var topbar = document.querySelector(".topbar");
  var heroImg = document.querySelector(".hero-visual > img");
  var ticking = false;
  var onScroll = function () {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(function () {
      var y = window.scrollY || 0;
      var max = document.documentElement.scrollHeight - window.innerHeight;
      progress.style.setProperty("--fx-scroll", max > 0 ? Math.min(1, y / max).toFixed(4) : 0);
      if (topbar) topbar.classList.toggle("is-scrolled", y > 12);
      if (heroImg && !reduce && y < 1200) heroImg.parentNode.style.setProperty("--fx-parallax", (y * 0.12).toFixed(1) + "px");
      ticking = false;
    });
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  // ---------- Apparitions au défilement ----------
  var autoReveal = [
    ".brand-shortcuts", ".category-tabs", ".results-head", ".value-intro", ".value-card", ".sell-banner",
    ".pagination", ".empty", ".detail-main .panel", ".detail-side .panel", ".similar", ".safety",
    ".form.panel:not(.estimate-form)", ".stats > *"
  ];
  var vh = window.innerHeight;
  autoReveal.forEach(function (sel) {
    document.querySelectorAll(sel).forEach(function (el) {
      if (!el.hasAttribute("data-reveal") && el.getBoundingClientRect().top > vh * 0.9) el.setAttribute("data-reveal", "");
    });
  });
  // Cartes en cascade
  document.querySelectorAll(".grid").forEach(function (grid) {
    Array.prototype.forEach.call(grid.children, function (card, i) {
      if (card.getBoundingClientRect().top > vh * 0.95) {
        card.setAttribute("data-reveal", "");
        card.style.setProperty("--fx-delay", ((i % 3) * 0.09).toFixed(2) + "s");
      }
    });
  });
  document.querySelectorAll(".value-card").forEach(function (el, i) { el.style.setProperty("--fx-delay", (i * 0.12) + "s"); });

  var revealed = function (el) {
    el.classList.add("is-in");
    // Retire le délai une fois l'entrée jouée, pour que le survol réagisse tout de suite
    setTimeout(function () { el.style.removeProperty("--fx-delay"); el.style.transitionDelay = "0s"; }, 1400);
  };
  if ("IntersectionObserver" in window && !reduce) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) { revealed(e.target); io.unobserve(e.target); } });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.08 });
    document.querySelectorAll("[data-reveal]").forEach(function (el) { io.observe(el); });
  } else {
    document.querySelectorAll("[data-reveal]").forEach(revealed);
  }

  // ---------- Compteurs animés ----------
  var countUp = function (el, to, duration, suffix) {
    if (reduce) { el.textContent = fmt(to) + (suffix || ""); return; }
    var start = null;
    var step = function (t) {
      if (start === null) start = t;
      var p = Math.min(1, (t - start) / duration);
      var eased = 1 - Math.pow(1 - p, 4);
      el.textContent = fmt(to * eased) + (suffix || "");
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };
  var counters = document.querySelectorAll("[data-count]");
  if ("IntersectionObserver" in window) {
    var cio = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        var el = e.target;
        countUp(el, parseFloat(el.dataset.count) || 0, parseInt(el.dataset.duration, 10) || 1600, el.dataset.suffix);
        cio.unobserve(el);
      });
    }, { threshold: 0.4 });
    counters.forEach(function (el) { cio.observe(el); });
  }

  if (!reduce && finePointer) {
    // ---------- Projecteur qui suit la souris dans le hero ----------
    var hero = document.querySelector(".hero");
    if (hero) hero.addEventListener("pointermove", function (e) {
      var r = hero.getBoundingClientRect();
      hero.style.setProperty("--hx", (e.clientX - r.left) + "px");
      hero.style.setProperty("--hy", (e.clientY - r.top) + "px");
    });

    // ---------- Inclinaison 3D ----------
    var tilt = function (el, strength, onMove) {
      el.addEventListener("pointermove", function (e) {
        var r = el.getBoundingClientRect();
        var x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
        el.style.transform = "perspective(1000px) rotateX(" + ((0.5 - y) * strength).toFixed(2) + "deg) rotateY(" + ((x - 0.5) * strength).toFixed(2) + "deg) translateY(-4px)";
        if (onMove) onMove(x * 100, y * 100);
      });
      el.addEventListener("pointerleave", function () { el.style.transform = ""; });
    };
    var visual = document.querySelector(".hero-visual");
    if (visual) tilt(visual, 8, function (x, y) { visual.style.setProperty("--tx", x + "%"); visual.style.setProperty("--ty", y + "%"); });
    document.querySelectorAll(".card").forEach(function (card) {
      tilt(card, 6, function (x, y) { card.style.setProperty("--mx", x + "%"); card.style.setProperty("--my", y + "%"); });
    });

    // ---------- Boutons magnétiques ----------
    document.querySelectorAll(".hero .btn, .sell-banner .btn, .topbar .btn-gold, [data-magnetic]").forEach(function (btn) {
      btn.setAttribute("data-magnetic", "");
      btn.addEventListener("pointermove", function (e) {
        var r = btn.getBoundingClientRect();
        var dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height / 2);
        btn.style.transform = "translate(" + (dx * 0.22).toFixed(1) + "px," + (dy * 0.3).toFixed(1) + "px)";
      });
      btn.addEventListener("pointerleave", function () { btn.style.transform = ""; });
    });
  }

  // ---------- Placeholder « tapé à la main » dans la recherche ----------
  var search = document.querySelector('.search input[name="q"]');
  if (search && !reduce) {
    var examples = ["Dacia Duster", "Peugeot 3008", "Toyota Yaris hybride", "Volkswagen Golf", "Hyundai Tucson", "Renault Clio"];
    var base = search.getAttribute("placeholder");
    var idx = 0, ch = 0, deleting = false, timer = null;
    var type = function () {
      if (document.activeElement === search || search.value) { search.setAttribute("placeholder", base); timer = setTimeout(type, 1200); return; }
      var word = examples[idx];
      ch += deleting ? -1 : 1;
      search.setAttribute("placeholder", "ex : " + word.slice(0, ch) + (ch % 2 ? "▍" : " "));
      var delay = deleting ? 45 : 95;
      if (!deleting && ch === word.length) { deleting = true; delay = 1600; }
      else if (deleting && ch === 0) { deleting = false; idx = (idx + 1) % examples.length; delay = 350; }
      timer = setTimeout(type, delay);
    };
    timer = setTimeout(type, 1800);
  }

  // ---------- Transition « morphing » de la photo vers la page annonce ----------
  var clearNames = function () { document.querySelectorAll(".card-photo img").forEach(function (img) { img.style.viewTransitionName = ""; }); };
  window.addEventListener("pageshow", clearNames);
  document.querySelectorAll("a.card").forEach(function (card) {
    card.addEventListener("click", function () {
      clearNames();
      var img = card.querySelector(".card-photo img:not(.placeholder)");
      if (img) img.style.viewTransitionName = "car-photo";
    });
  });

  // ---------- Estimation : prix qui défile + jauge de la fourchette ----------
  var result = document.querySelector("[data-estimate-result]");
  if (result && "MutationObserver" in window) {
    var parse = function (s) { return parseInt(String(s).replace(/[^\d]/g, ""), 10); };
    new MutationObserver(function () {
      var priceEl = result.querySelector(".estimate-price");
      var rangeEl = result.querySelector(".estimate-range");
      if (!priceEl || priceEl.dataset.fx) return;
      priceEl.dataset.fx = "1";
      var price = parse(priceEl.textContent);
      if (price) countUp(priceEl, price, 1300, " MAD");
      if (rangeEl) {
        var parts = rangeEl.textContent.split("–");
        var low = parse(parts[0]), high = parse(parts[1]);
        if (low && high && high > low) {
          var bar = document.createElement("div");
          bar.className = "fx-range";
          bar.setAttribute("aria-hidden", "true");
          var marker = document.createElement("span");
          marker.className = "fx-range-marker";
          marker.style.setProperty("--fx-pos", Math.max(0, Math.min(100, (price - low) / (high - low) * 100)) + "%");
          bar.appendChild(marker);
          var legend = document.createElement("div");
          legend.className = "fx-range-legend";
          legend.setAttribute("aria-hidden", "true");
          legend.innerHTML = "<span></span><span></span>";
          legend.children[0].textContent = fmt(low) + " MAD";
          legend.children[1].textContent = fmt(high) + " MAD";
          rangeEl.after(bar, legend);
        }
      }
    }).observe(result, { childList: true });
  }
})();
