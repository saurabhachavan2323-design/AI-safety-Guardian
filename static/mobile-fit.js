/* mobile-fit.js  -  labels table cells for the phone card layout and stops chart tooltips sticking */
(function () {
  "use strict";
  var mq = window.matchMedia("(max-width: 760px)");
  var timer = null;

  function prepare() {
    if (!mq.matches) return;
    var tables = document.querySelectorAll("table.w-table");
    for (var t = 0; t < tables.length; t++) {
      var table = tables[t];
      var heads = [];
      var ths = table.querySelectorAll("thead th");
      for (var h = 0; h < ths.length; h++) heads.push((ths[h].textContent || "").trim());
      var cells = table.querySelectorAll("tbody td:not([data-mf])");
      for (var c = 0; c < cells.length; c++) {
        var td = cells[c];
        td.setAttribute("data-mf", "1");
        if (td.colSpan > 1) continue;
        var idx = td.cellIndex;
        td.setAttribute("data-label", heads[idx] || "");
        if (!td.querySelector(":scope > .tdv")) {
          var wrap = document.createElement("span");
          wrap.className = "tdv";
          while (td.firstChild) wrap.appendChild(td.firstChild);
          td.appendChild(wrap);
        }
      }
    }
  }
  function schedule() {
    if (timer) return;
    timer = setTimeout(function () { timer = null; prepare(); }, 120);
  }

  new MutationObserver(schedule).observe(document.documentElement, { childList: true, subtree: true });
  if (mq.addEventListener) mq.addEventListener("change", schedule);
  document.addEventListener("DOMContentLoaded", schedule);

  /* the pie-chart tooltip ("No Safety Vest: 5 (31.3%)") stays on screen after a touch: hide it quickly */
  var tipTimer = null;
  function watchTip() {
    var tip = document.getElementById("pieTooltip");
    if (!tip) return;
    new MutationObserver(function () {
      if (!tip.classList.contains("show")) return;
      clearTimeout(tipTimer);
      tipTimer = setTimeout(function () { tip.classList.remove("show"); }, 1800);
    }).observe(tip, { attributes: true, attributeFilter: ["class"] });
    ["scroll", "touchmove"].forEach(function (ev) {
      window.addEventListener(ev, function () { tip.classList.remove("show"); }, { passive: true, capture: true });
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", watchTip); else watchTip();
})();
