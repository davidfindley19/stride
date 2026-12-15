/* Settings › App info. The version and build are rendered into the page by the
   server; tapping the button shows details from /api/version and warns when the
   server is running a newer build than this page (reload to pick it up). */
(function () {
  "use strict";
  function init() {
    var btn = document.getElementById("sgAppInfoBtn"), info = document.getElementById("sgAppInfo");
    if (!btn || !info) return;
    var pageBuild = btn.getAttribute("data-build"), filled = false;

    btn.addEventListener("click", function () {
      var open = info.hidden;
      info.hidden = !open;
      btn.setAttribute("aria-expanded", String(open));
      if (!open || filled) return;
      info.textContent = "Loading…";
      fetch("/api/version", { credentials: "same-origin", cache: "no-store" })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          filled = true;
          info.textContent = "";
          [["Version", j.version], ["Build", j.build], ["Python", j.python], ["Flask", j.flask],
           ["Stack", j.stack], ["Built by", j.built_by ? j.built_by + (j.year ? " · " + j.year : "") : null]]
            .forEach(function (row) {
              if (!row[1]) return;
              var dt = document.createElement("dt"); dt.textContent = row[0];
              var dd = document.createElement("dd"); dd.textContent = row[1];
              info.appendChild(dt); info.appendChild(dd);
            });
          var stale = document.createElement("p");
          stale.className = "sg-appinfo__note";
          if (j.build && pageBuild && j.build !== pageBuild) {
            stale.textContent = "The server is on a newer build (" + j.build + "). ";
            var a = document.createElement("a"); a.href = "/"; a.textContent = "Reload";
            a.addEventListener("click", function (e) { e.preventDefault(); location.reload(); });
            stale.appendChild(a);
          } else {
            stale.textContent = "You're on the latest build.";
          }
          info.appendChild(stale);
        })
        .catch(function () { info.textContent = "Couldn't reach the server."; });
    });

    // The old topbar "v" button still calls this: send it to Settings › App info.
    window.toggleVersionPanel = function () {
      var s = document.getElementById("sgSettings");
      if (s && s.showModal && !s.open) s.showModal();
      if (info.hidden) btn.click();
    };
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
