// Hero instrument: Earth, the two rideshare orbits the index prices (sun-synchronous and mid-inclination),
// and a Hohmann transfer to a higher orbit. An orbit is dashed when its segment is carried or has no value.
// Decorative: every number on the page is in the HTML. Not to scale.
(function () {
  var c = document.getElementById("orbit");
  if (!c || !c.getContext) return;
  var ctx = c.getContext("2d");
  var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var FG = "232,236,241", ACC = "110,155,255", AMB = "242,169,59";
  var W, H, R, dpr, visible = true, t0 = performance.now();
  var D = Math.PI / 180;

  function size() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    var r = c.getBoundingClientRect();
    W = r.width; H = r.height;
    c.width = Math.round(W * dpr); c.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    R = Math.min(W, H) * 0.27;
  }
  // rotations
  function rx(p, a) { var s = Math.sin(a), k = Math.cos(a); return [p[0], p[1] * k - p[2] * s, p[1] * s + p[2] * k]; }
  function ry(p, a) { var s = Math.sin(a), k = Math.cos(a); return [p[0] * k + p[2] * s, p[1], -p[0] * s + p[2] * k]; }
  function rz(p, a) { var s = Math.sin(a), k = Math.cos(a); return [p[0] * k - p[1] * s, p[0] * s + p[1] * k, p[2]]; }
  function view(p) { return rx(rz(p, -23.4 * D), 0.32); }            // axial tilt, then look slightly down
  function px(p) { return [W / 2 + p[0] * R, H / 2 - p[1] * R]; }
  function hidden(p) { return p[2] < 0 && p[0] * p[0] + p[1] * p[1] < 1; }

  var dots = [];
  for (var lat = -82.5; lat <= 82.5; lat += 7.5) {
    var n = Math.max(6, Math.round(64 * Math.cos(lat * D)));
    for (var i = 0; i < n; i++) dots.push([lat * D, (i / n) * 2 * Math.PI]);
  }
  function fresh(v) { return v === "e12" || v === "e3" || v === "e4"; }
  var orbits = [
    { inc: 97.5, raan: 0.9, r: 1.2, label: "RS-SSO", solid: fresh(c.dataset.rsSso), speed: 0.00021, ph: 0.4 },
    { inc: 45, raan: -0.5, r: 1.27, label: "RS-MID 45°", solid: fresh(c.dataset.rsMid), speed: 0.00019, ph: 2.2 }
  ];
  var T = { inc: 45, raan: -0.5, r1: 1.27, r2: 1.7 };                 // transfer from the mid-inclination orbit

  function orb(o, th, r) {                                             // point on an inclined circular orbit
    return view(ry(rx([Math.cos(th) * r, 0, Math.sin(th) * r], o.inc * D), o.raan));
  }
  function path(fn, n, style) {
    var prev = fn(0);
    for (var i = 1; i <= n; i++) {
      var p = fn(i / n);
      if (!(style.dash && i % 2) && !hidden(p) && !hidden(prev)) {
        var a = px(prev), b = px(p);
        ctx.strokeStyle = "rgba(" + style.rgb + "," + (p[2] < 0 ? style.a * 0.3 : style.a) + ")";
        ctx.lineWidth = style.w;
        ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
      }
      prev = p;
    }
  }
  function dot(p, rgb, r, label) {
    if (hidden(p)) return;
    var q = px(p);
    ctx.fillStyle = "rgba(" + rgb + "," + (p[2] < 0 ? 0.35 : 1) + ")";
    ctx.beginPath(); ctx.arc(q[0], q[1], r, 0, 6.2832); ctx.fill();
    if (label) {
      ctx.font = "500 10px 'Martian Mono', ui-monospace, monospace";
      ctx.fillStyle = "rgba(" + FG + ",.7)";
      ctx.fillText(label, q[0] + 9, q[1] - 7);
    }
  }
  function draw(now) {
    var t = still ? 40000 : now - t0 + 40000;
    ctx.clearRect(0, 0, W, H);
    var spin = t * 0.00005;
    for (var i = 0; i < dots.length; i++) {
      var la = dots[i][0], lo = dots[i][1] + spin;
      var p = view([Math.cos(la) * Math.cos(lo), Math.sin(la), Math.cos(la) * Math.sin(lo)]);
      if (p[2] <= 0) continue;
      var q = px(p);
      ctx.fillStyle = "rgba(" + FG + "," + (0.2 + 0.7 * p[2]) + ")";
      ctx.fillRect(q[0] - 0.8, q[1] - 0.8, 1.6, 1.6);
    }
    ctx.strokeStyle = "rgba(" + FG + ",.22)"; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(W / 2, H / 2, R, 0, 6.2832); ctx.stroke();

    orbits.forEach(function (o) {
      path(function (f) { return orb(o, f * 6.2832, o.r); }, 180,
        { rgb: o.solid ? FG : AMB, a: o.solid ? 0.8 : 0.75, w: 1.1, dash: !o.solid });
      dot(orb(o, o.ph + t * o.speed, o.r), o.solid ? FG : AMB, 3, o.label);
    });
    // target orbit and the transfer ellipse (focus at Earth's centre)
    path(function (f) { return orb(T, f * 6.2832, T.r2); }, 240, { rgb: FG, a: 0.28, w: 1, dash: true });
    var a = (T.r1 + T.r2) / 2, e = (T.r2 - T.r1) / (T.r2 + T.r1);
    function tr(f) { var nu = f * Math.PI; return orb(T, nu + 1.1, a * (1 - e * e) / (1 + e * Math.cos(nu))); }
    path(tr, 90, { rgb: ACC, a: 0.95, w: 1.4 });
    dot(tr(0), ACC, 2.2); dot(tr(1), ACC, 2.2);
    dot(tr((t * 0.00007) % 1), ACC, 3.2, "Δv");
  }
  function loop(now) {
    if (visible) draw(now);
    if (!still) requestAnimationFrame(loop);
  }
  size();
  window.addEventListener("resize", function () { size(); if (still) draw(0); });
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(function (e) { visible = e[0].isIntersecting; }).observe(c);
  }
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { if (still) draw(0); });
  requestAnimationFrame(loop);
})();
