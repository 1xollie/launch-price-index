// Crosshair + tooltip for the weekly-print charts. Values come from the JSON block next to each SVG.
(function () {
  function fmt(v, unit) {
    if (v === null || v === undefined) return "—";
    if (unit === "USD") return "$" + (v / 1e6).toLocaleString("en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "M";
    if (unit === "index") return v.toFixed(1);
    return "$" + Math.round(v).toLocaleString("en-GB") + "/kg";
  }
  var tierText = { "1-2": "tier 1–2", "3": "tier 3", "4": "tier 4" };
  document.querySelectorAll("script[data-for]").forEach(function (s) {
    var svg = document.getElementById(s.getAttribute("data-for"));
    if (!svg) return;
    var cfg = JSON.parse(s.textContent);
    var wrap = svg.parentElement, tip = wrap.querySelector(".tooltip");
    var cross = svg.querySelector(".crosshair"), dot = svg.querySelector(".dot"), hit = svg.querySelector(".hit");
    var d0 = new Date(cfg.d0 + "T00:00:00Z").getTime();
    var xs = cfg.p.map(function (p) {
      var days = (new Date(p[0] + "T00:00:00Z").getTime() - d0) / 864e5;
      return cfg.pl + (cfg.W - cfg.pl - cfg.pr) * days / cfg.span;
    });
    function show(clientX) {
      var r = svg.getBoundingClientRect();
      var vx = (clientX - r.left) * cfg.W / r.width, best = 0;
      for (var i = 1; i < xs.length; i++) if (Math.abs(xs[i] - vx) < Math.abs(xs[best] - vx)) best = i;
      var p = cfg.p[best];
      cross.setAttribute("x1", xs[best]); cross.setAttribute("x2", xs[best]); cross.setAttribute("visibility", "visible");
      if (p[1] !== null) {
        var vy = cfg.pt + (cfg.H - cfg.pt - cfg.pb) * (1 - p[1] / cfg.ymax);
        dot.setAttribute("cx", xs[best]); dot.setAttribute("cy", vy); dot.setAttribute("visibility", "visible");
      } else dot.setAttribute("visibility", "hidden");
      tip.textContent = "";
      var v = document.createElement("div"); v.className = "v"; v.textContent = fmt(p[1], cfg.unit);
      var d = document.createElement("div"); d.className = "d";
      d.textContent = "Week of " + p[0] + (p[2] === "ok" ? "" : " · carried forward") + (p[3] ? " · " + (tierText[p[3]] || "") : "");
      tip.appendChild(v); tip.appendChild(d); tip.hidden = false;
      var px = xs[best] * r.width / cfg.W, left = px + 14;
      if (left + tip.offsetWidth > r.width) left = px - tip.offsetWidth - 14;
      tip.style.left = Math.max(0, left) + "px"; tip.style.top = "8px";
    }
    function hide() { tip.hidden = true; cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); }
    hit.addEventListener("pointermove", function (e) { show(e.clientX); });
    hit.addEventListener("pointerleave", hide);
    svg.setAttribute("tabindex", "0");
    var idx = xs.length - 1;
    svg.addEventListener("keydown", function (e) {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      idx = Math.max(0, Math.min(xs.length - 1, idx + (e.key === "ArrowRight" ? 1 : -1)));
      var r = svg.getBoundingClientRect(); show(r.left + xs[idx] * r.width / cfg.W); e.preventDefault();
    });
    svg.addEventListener("blur", hide);
  });
})();
