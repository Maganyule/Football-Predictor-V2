(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  function load(key, fallback) {
    try { var v = localStorage.getItem(key); return v ? JSON.parse(v) : fallback; } catch (e) { return fallback; }
  }
  function save(key, val) { try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) {} }

  var toastEl = $("#toast"), toastTimer = null;
  function toast(msg) {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.classList.remove("show"); }, 2200);
  }

  /* ---------- theme ---------- */
  var themeBtn = $("#theme");
  function applyTheme(t) {
    document.documentElement.setAttribute("data-theme", t);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", t === "light" ? "#f3f5fa" : "#0b1220");
    if (themeBtn) themeBtn.textContent = t === "light" ? "🌙" : "☀️";
  }
  applyTheme(document.documentElement.getAttribute("data-theme") || "dark");
  if (themeBtn) themeBtn.addEventListener("click", function () {
    var next = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
    applyTheme(next);
    try { localStorage.setItem("fp-theme", next); } catch (e) {}
  });

  /* ---------- install ---------- */
  var deferred = null, installBtn = $("#install");
  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    deferred = e;
    if (installBtn) installBtn.hidden = false;
  });
  if (installBtn) installBtn.addEventListener("click", function () {
    if (!deferred) return;
    deferred.prompt();
    deferred = null;
    installBtn.hidden = true;
  });

  /* ---------- 18+ notice ---------- */
  var age = $("#age");
  if (age) {
    var seen = false;
    try { seen = !!localStorage.getItem("fp18"); } catch (e) {}
    if (!seen) age.hidden = false;
    $("#ageok").addEventListener("click", function () {
      age.hidden = true;
      try { localStorage.setItem("fp18", "1"); } catch (e) {}
    });
  }

  /* ---------- local times ---------- */
  $$("[data-utc]").forEach(function (el) {
    var d = new Date(el.getAttribute("data-utc"));
    if (isNaN(d)) return;
    el.textContent = d.toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  });

  /* ---------- followed teams ---------- */
  var favs = load("fp-favs", {});
  function paintFavs() {
    $$(".fav").forEach(function (b) {
      var on = !!favs[b.getAttribute("data-tid")];
      b.classList.toggle("on", on);
      b.textContent = on ? "★" : "☆";
    });
  }
  paintFavs();
  document.addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest(".fav") : null;
    if (!b) return;
    var id = b.getAttribute("data-tid"), name = b.getAttribute("data-name");
    if (favs[id]) { delete favs[id]; toast("Stopped following " + name); }
    else { favs[id] = name; toast("Following " + name + " ⭐"); }
    save("fp-favs", favs);
    paintFavs();
  });

  /* ---------- saved picks ---------- */
  var picks = load("fp-picks", []);
  function pickKey(code, id) { return code + ":" + id; }
  function paintPins() {
    $$(".card.match").forEach(function (c) {
      var b = $(".pin", c);
      if (!b) return;
      var saved = picks.some(function (p) { return p.key === pickKey(c.getAttribute("data-code"), c.getAttribute("data-mid")); });
      b.classList.toggle("on", saved);
      b.textContent = saved ? "✅ Saved" : "📌 Save pick";
    });
  }
  paintPins();
  document.addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest(".pin") : null;
    if (!b) return;
    var c = b.closest(".card");
    var key = pickKey(c.getAttribute("data-code"), c.getAttribute("data-mid"));
    var i = picks.findIndex(function (p) { return p.key === key; });
    if (i >= 0) { picks.splice(i, 1); toast("Removed from My picks"); }
    else {
      picks.push({
        key: key, code: c.getAttribute("data-code"), id: parseInt(c.getAttribute("data-mid"), 10),
        home: c.getAttribute("data-home"), away: c.getAttribute("data-away"), date: c.getAttribute("data-date"),
        pickc: c.getAttribute("data-pickc"), pickl: c.getAttribute("data-pickl"),
        conf: parseInt(c.getAttribute("data-conf"), 10), saved: Date.now()
      });
      toast("Saved to My picks 📌");
    }
    save("fp-picks", picks);
    paintPins();
  });

  /* ---------- share ---------- */
  document.addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest(".share") : null;
    if (!b) return;
    var c = b.closest(".card");
    var url = location.origin + c.getAttribute("data-path");
    var text = c.getAttribute("data-share");
    if (navigator.share) {
      navigator.share({ title: "Football Predictor", text: text, url: url }).catch(function () {});
    } else {
      window.open("https://wa.me/?text=" + encodeURIComponent(text + " " + url), "_blank");
    }
  });

  /* ---------- filters, search, sort ---------- */
  var list = $("#list");
  if (list && $$(".card", list).length) {
    var cards = $$(".card", list);
    cards.forEach(function (c, i) { c.setAttribute("data-idx", i); });
    var defaults = { when: "all", pick: "all", level: "all", result: "all", mine: "all", sort: "orig" };
    var state = { q: "" };
    Object.keys(defaults).forEach(function (k) { state[k] = defaults[k]; });
    var countEl = $("#count"), noneEl = $("#none"), qEl = $("#q");
    var chips = $$(".chips button");

    var apply = function () {
      var now = new Date(), shown = [];
      cards.forEach(function (c) {
        var ok = true;
        if (state.q && (c.getAttribute("data-search") || "").indexOf(state.q) === -1) ok = false;
        ["pick", "level", "result"].forEach(function (g) {
          var v = c.getAttribute("data-" + g);
          if (state[g] !== "all" && v !== null && v !== state[g]) ok = false;
        });
        if (state.mine === "mine") {
          if (!favs[c.getAttribute("data-hid")] && !favs[c.getAttribute("data-aid")]) ok = false;
        }
        if (state.when !== "all") {
          var d = new Date(c.getAttribute("data-date"));
          if (state.when === "today" && d.toDateString() !== now.toDateString()) ok = false;
          if (state.when === "week" && d - now > 7 * 86400000) ok = false;
        }
        c.style.display = ok ? "" : "none";
        if (ok) shown.push(c);
      });
      var order = cards.slice();
      order.sort(function (a, b) {
        if (state.sort === "conf") {
          var diff = parseInt(b.getAttribute("data-conf"), 10) - parseInt(a.getAttribute("data-conf"), 10);
          if (diff !== 0) return diff;
        } else if (state.sort === "date") {
          var da = a.getAttribute("data-date"), db = b.getAttribute("data-date");
          if (da !== db) return da < db ? -1 : 1;
        }
        return a.getAttribute("data-idx") - b.getAttribute("data-idx");
      });
      order.forEach(function (c) { list.appendChild(c); });
      if (countEl) {
        var text = "Showing " + shown.length + " of " + cards.length + " matches";
        var judged = shown.filter(function (c) { return c.getAttribute("data-result") !== null; });
        if (judged.length) {
          var good = judged.filter(function (c) { return c.getAttribute("data-result") === "ok"; }).length;
          text += " \u00b7 " + good + " correct (" + Math.round(100 * good / judged.length) + "%)";
        }
        countEl.textContent = text;
      }
      if (noneEl) noneEl.style.display = shown.length ? "none" : "block";
    };

    chips.forEach(function (b) {
      b.addEventListener("click", function () {
        var g = b.getAttribute("data-group");
        chips.forEach(function (x) { if (x.getAttribute("data-group") === g) x.classList.remove("on"); });
        b.classList.add("on");
        state[g] = b.getAttribute("data-value");
        apply();
      });
    });
    if (qEl) qEl.addEventListener("input", function () { state.q = qEl.value.trim().toLowerCase(); apply(); });
    var clear = $("#clear");
    if (clear) clear.addEventListener("click", function () {
      Object.keys(defaults).forEach(function (k) { state[k] = defaults[k]; });
      state.q = "";
      if (qEl) qEl.value = "";
      chips.forEach(function (x) { x.classList.toggle("on", x.getAttribute("data-value") === defaults[x.getAttribute("data-group")]); });
      apply();
    });
    apply();
  }

  /* ---------- My teams page ---------- */
  var mine = $("#mine");
  if (mine) {
    var ids = Object.keys(favs);
    var urlIds = (mine.getAttribute("data-ids") || "").split(",").filter(Boolean);
    if (ids.length && ids.slice().sort().join(",") !== urlIds.slice().sort().join(",")) {
      location.replace("/mine?teams=" + ids.join(","));
    }
    var box = $("#favbox");
    if (box && ids.length) {
      box.hidden = false;
      box.textContent = "";
      var h = document.createElement("div");
      h.textContent = "Teams you follow (tap to remove):";
      box.appendChild(h);
      var wrap = document.createElement("div");
      wrap.className = "favchips";
      ids.forEach(function (id) {
        var b = document.createElement("button");
        b.type = "button";
        b.textContent = "★ " + favs[id] + "  ✕";
        b.addEventListener("click", function () {
          delete favs[id];
          save("fp-favs", favs);
          var rest = Object.keys(favs);
          location.replace(rest.length ? "/mine?teams=" + rest.join(",") : "/mine");
        });
        wrap.appendChild(b);
      });
      box.appendChild(wrap);
    }
  }

  /* ---------- My picks page ---------- */
  var plist = $("#pickslist");
  if (plist) {
    var empty = $("#pickempty"), sum = $("#picksum");
    var render = function (outcomes) {
      plist.textContent = "";
      if (!picks.length) { empty.hidden = false; sum.hidden = true; return; }
      empty.hidden = true;
      var judged = 0, good = 0;
      picks.slice().sort(function (a, b) { return b.saved - a.saved; }).forEach(function (p) {
        var o = (outcomes || {})[p.key] || { status: "pending" };
        var row = document.createElement("div");
        row.className = "pickrow";
        var left = document.createElement("div");
        var t = document.createElement("b");
        t.textContent = p.home + " vs " + p.away;
        var s = document.createElement("div");
        s.className = "sub2";
        var when = new Date(p.date);
        s.textContent = "Pick: " + p.pickl + " (" + p.conf + "%) \u00b7 " + (isNaN(when) ? "" : when.toLocaleDateString([], { day: "numeric", month: "short" }));
        left.appendChild(t); left.appendChild(s);
        var right = document.createElement("div");
        right.className = "st";
        if (o.status === "finished") {
          var ok = o.actual === p.pickc;
          judged++; if (ok) good++;
          row.classList.add(ok ? "ok" : "bad");
          right.textContent = ok ? "✅" : "❌";
          var sm = document.createElement("small"); sm.textContent = o.score; right.appendChild(sm);
        } else if (o.status === "void") {
          right.textContent = "➖"; var sv = document.createElement("small"); sv.textContent = "not played"; right.appendChild(sv);
        } else {
          right.textContent = "⏳"; var sp = document.createElement("small"); sp.textContent = o.status === "unknown" ? "no result yet" : "pending"; right.appendChild(sp);
        }
        var x = document.createElement("button");
        x.type = "button"; x.className = "x"; x.textContent = "✕"; x.setAttribute("aria-label", "Remove");
        x.addEventListener("click", function () {
          picks = picks.filter(function (q) { return q.key !== p.key; });
          save("fp-picks", picks);
          render(outcomes);
        });
        row.appendChild(left); row.appendChild(right); row.appendChild(x);
        plist.appendChild(row);
      });
      if (judged) {
        sum.hidden = false;
        sum.textContent = "";
        var big = document.createElement("div"); big.className = "big"; big.textContent = Math.round(100 * good / judged) + "%";
        var cap = document.createElement("div"); cap.textContent = good + " correct out of " + judged + " finished picks";
        sum.appendChild(big); sum.appendChild(cap);
      } else { sum.hidden = true; }
    };
    render(null);
    var check = function (tries) {
      if (!picks.length) return;
      fetch("/api/outcomes?ids=" + encodeURIComponent(picks.map(function (p) { return p.key; }).join(",")))
        .then(function (r) { return r.json(); })
        .then(function (o) {
          render(o);
          var waiting = Object.keys(o).some(function (k) { return o[k].status === "loading"; });
          if (waiting && tries < 20) setTimeout(function () { check(tries + 1); }, 5000);
        }).catch(function () {});
    };
    check(0);
  }

  /* ---------- pages that are still loading refresh themselves ---------- */
  var auto = $("[data-autorefresh]");
  if (auto) {
    var ms = parseInt(auto.getAttribute("data-autorefresh"), 10) || 4000;
    var key = "fp-auto:" + location.pathname + location.search;
    var n = 0;
    try { n = parseInt(sessionStorage.getItem(key) || "0", 10); } catch (e) {}
    if (n < 45) {
      setTimeout(function () {
        try { sessionStorage.setItem(key, String(n + 1)); } catch (e) {}
        location.reload();
      }, ms);
    }
  } else {
    try { sessionStorage.removeItem("fp-auto:" + location.pathname + location.search); } catch (e) {}
  }

  /* ---------- offline support ---------- */
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () { navigator.serviceWorker.register("/sw.js").catch(function () {}); });
  }
})();
