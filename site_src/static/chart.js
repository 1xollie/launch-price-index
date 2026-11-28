// Hover readout for the weekly-print charts. The page is complete without this script:
// it only adds a cursor and a one-line readout, using the run-length data built with the chart.
(function () {
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  document.querySelectorAll(".plot[data-chart]").forEach(function (plot) {
    var data;
    try { data = JSON.parse(plot.getAttribute("data-chart")); } catch (e) { return; }
    var cursor = plot.querySelector(".cursor"), out = plot.querySelector(".readout");
    var d0 = new Date(data.d0 + "T00:00:00Z");
    function show(clientX) {
      var r = plot.getBoundingClientRect();
      var f = Math.min(Math.max((clientX - r.left) / r.width, 0), 0.99999);
      var i = Math.floor(f * data.n);
      var run = data.runs.find(function (x) { return i >= x[0] && i < x[1]; });
      if (!run) return;
      var d = new Date(d0.getTime() + i * 7 * 864e5);
      var left = ((i + 0.5) / data.n) * 100;
      cursor.style.left = left + "%";
      cursor.hidden = false;
      out.textContent = "Week of " + d.getUTCDate() + " " + MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear() + " · " + run[2] + " · " + run[3];
      out.hidden = false;
      out.classList.toggle("flip", left > 55);
      out.style.left = left > 55 ? "auto" : left + "%";
      out.style.right = left > 55 ? (100 - left) + "%" : "auto";
    }
    function hide() { cursor.hidden = true; out.hidden = true; }
    plot.addEventListener("pointermove", function (e) { show(e.clientX); });
    plot.addEventListener("pointerdown", function (e) { show(e.clientX); });
    plot.addEventListener("pointerleave", hide);
  });
})();
