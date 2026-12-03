/* Registers rdt-coi-sw.js once, then reloads once so the page is served with COOP/COEP.
   Skips safely (single-thread CPU) when unsupported. Opt out: localStorage rdt_coi_disable = "1". */
(function () {
  var s = window.__rdtCoi = { status: "init", reason: null };
  function done(st, why) { s.status = st; s.reason = why || null; }
  try {
    if (window.crossOriginIsolated) return done("isolated");
    if (location.protocol !== "https:" || !window.isSecureContext) return done("skipped", "not-https");
    if (!("serviceWorker" in navigator)) return done("skipped", "no-service-worker");
    var coep = ("credentialless" in HTMLIFrameElement.prototype) ? "credentialless" : "require-corp"; // Safari/iOS: require-corp
    try { if (/[?&]nocoi=1/.test(location.search)) localStorage.setItem("rdt_coi_disable", "1"); } catch (e) {}
    try { if (localStorage.getItem("rdt_coi_disable") === "1") {
      var expectedScope = new URL("./", document.baseURI).href;
      var expectedScript = new URL("rdt-coi-sw.js", document.baseURI);
      navigator.serviceWorker.getRegistrations().then(function (registrations) {
        var matches = registrations.filter(function (registration) {
          if (registration.scope !== expectedScope) return false;
          var workers = [registration.installing, registration.waiting, registration.active].filter(Boolean);
          return workers.some(function (worker) {
            try {
              var script = new URL(worker.scriptURL);
              return script.origin === expectedScript.origin &&
                script.pathname === expectedScript.pathname &&
                (script.search === "" || script.search === "?coep=require-corp") &&
                script.hash === "";
            } catch (e) { return false; }
          });
        });
        if (matches.length === 1) {
          Promise.resolve(matches[0].unregister()).then(function (removed) {
            done(removed === false ? "failed" : "skipped",
              removed === false ? "coi-unregister-failed" : "user-disabled");
          }, function () {
            done("failed", "coi-unregister-failed");
          });
        } else if (matches.length > 1) {
          done("failed", "ambiguous-coi-registration");
        } else {
          done("skipped", "user-disabled");
        }
      }).catch(function () {
        done("failed", "coi-unregister-failed");
      });
      return;
    } } catch (e) {}
    var KEY = "rdt_coi_reloaded";
    var tried = false; try { tried = sessionStorage.getItem(KEY) === "1"; } catch (e) {}
    if (tried) return done("failed", "still-not-isolated-after-reload");
    navigator.serviceWorker.register("rdt-coi-sw.js" + (coep === "require-corp" ? "?coep=require-corp" : "")).then(function () {
      return navigator.serviceWorker.ready;
    }).then(function () {
      try { sessionStorage.setItem(KEY, "1"); } catch (e) {}
      done("reloading");
      location.reload();
    }).catch(function (e) { done("failed", String(e && e.message || e).slice(0, 120)); });
  } catch (e) { done("failed", String(e && e.message || e).slice(0, 120)); }
})();
