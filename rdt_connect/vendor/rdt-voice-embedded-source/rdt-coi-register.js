/* Registers the RDT Voice COI worker and reloads only after it controls this page.
   Opt out: localStorage rdt_coi_disable = "1". */
(function () {
  var s = window.__rdtCoi = { status: "init", reason: null };
  var VERSION = "rdt-coi-controller-handshake-20261203";
  var KEY = "rdt_coi_reloaded_v2";
  var ACTIVATION_TIMEOUT_MS = 15000;
  var CONTROLLER_TIMEOUT_MS = 10000;

  function done(status, reason) {
    s.status = status;
    s.reason = reason || null;
  }

  function failure(error) {
    var reason = error && (error.code || error.message) || String(error);
    done("failed", String(reason).slice(0, 120));
  }

  function matchesWorker(worker, expectedScript) {
    if (!worker) return false;
    try {
      var script = new URL(worker.scriptURL);
      return script.origin === expectedScript.origin &&
        script.pathname === expectedScript.pathname &&
        (script.search === "" || script.search === "?coep=require-corp") &&
        script.hash === "";
    } catch (error) {
      return false;
    }
  }

  function waitForActiveWorker(registration) {
    return new Promise(function (resolve, reject) {
      var deadlineTimer = null;
      var pollTimer = null;
      var settled = false;

      function finish(error, worker) {
        if (settled) return;
        settled = true;
        if (deadlineTimer !== null) clearTimeout(deadlineTimer);
        if (pollTimer !== null) clearTimeout(pollTimer);
        if (error) reject(error);
        else resolve(worker);
      }

      function inspect() {
        var installing = registration.installing;
        var waiting = registration.waiting;
        var active = registration.active;

        if (installing && installing.state === "redundant") {
          finish(new Error("worker-install-became-redundant"));
          return;
        }

        if (waiting && waiting.state === "redundant") {
          finish(new Error("worker-waiting-became-redundant"));
          return;
        }

        if (!installing && !waiting && active && active.state === "activated") {
          finish(null, active);
          return;
        }

        pollTimer = setTimeout(inspect, 50);
      }

      deadlineTimer = setTimeout(function () {
        finish(new Error("worker-activation-timeout"));
      }, ACTIVATION_TIMEOUT_MS);

      inspect();
    });
  }

  function claimAndWaitForController(active, expectedScript) {
    return new Promise(function (resolve, reject) {
      var channel;
      var acknowledged = false;
      var settled = false;
      var timer = null;

      function finish(error, controller) {
        if (settled) return;
        settled = true;
        if (timer !== null) clearTimeout(timer);
        navigator.serviceWorker.removeEventListener(
          "controllerchange", checkController
        );
        if (channel) {
          try { channel.port1.close(); } catch (closeError) {}
          try { channel.port2.close(); } catch (closeError) {}
        }
        if (error) reject(error);
        else resolve(controller);
      }

      function checkController() {
        var controller = navigator.serviceWorker.controller;
        if (acknowledged && matchesWorker(controller, expectedScript)) {
          finish(null, controller);
        }
      }

      try {
        channel = new MessageChannel();
        channel.port1.onmessage = function (event) {
          var data = event.data || {};
          if (data.ok !== true) {
            finish(new Error(data.reason || "worker-claim-rejected"));
            return;
          }
          if (data.version !== VERSION) {
            finish(new Error("worker-version-mismatch"));
            return;
          }
          acknowledged = true;
          checkController();
        };
        channel.port1.onmessageerror = function () {
          finish(new Error("worker-claim-message-error"));
        };
      } catch (error) {
        reject(new Error("message-channel-unavailable"));
        return;
      }

      navigator.serviceWorker.addEventListener(
        "controllerchange", checkController
      );

      timer = setTimeout(function () {
        finish(new Error(
          acknowledged
            ? "controller-not-acquired-timeout"
            : "worker-claim-handshake-timeout"
        ));
      }, CONTROLLER_TIMEOUT_MS);

      try {
        active.postMessage({
          type: "RDT_COI_CLAIM_AND_REPORT",
          version: VERSION
        }, [channel.port2]);
      } catch (error) {
        finish(new Error("worker-claim-postmessage-failed"));
        return;
      }

      checkController();
    });
  }

  try {
    if (window.crossOriginIsolated) return done("isolated");
    if (location.protocol !== "https:" || !window.isSecureContext) {
      return done("skipped", "not-https");
    }
    if (!("serviceWorker" in navigator)) {
      return done("skipped", "no-service-worker");
    }

    var coep = ("credentialless" in HTMLIFrameElement.prototype)
      ? "credentialless" : "require-corp";

    try {
      if (/[?&]nocoi=1/.test(location.search)) {
        localStorage.setItem("rdt_coi_disable", "1");
      }
    } catch (error) {}

    try {
      if (localStorage.getItem("rdt_coi_disable") === "1") {
        var disabledScope = new URL("./", document.baseURI).href;
        var disabledScript = new URL("rdt-coi-sw.js", document.baseURI);

        navigator.serviceWorker.getRegistrations().then(function (registrations) {
          var matches = registrations.filter(function (registration) {
            if (registration.scope !== disabledScope) return false;
            var workers = [
              registration.installing,
              registration.waiting,
              registration.active
            ].filter(Boolean);

            return workers.some(function (worker) {
              return matchesWorker(worker, disabledScript);
            });
          });

          if (matches.length === 1) {
            Promise.resolve(matches[0].unregister()).then(function (removed) {
              done(
                removed === false ? "failed" : "skipped",
                removed === false ? "coi-unregister-failed" : "user-disabled"
              );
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
      }
    } catch (error) {}

    var expectedScope = new URL("./", document.baseURI).href;
    var expectedScript = new URL("rdt-coi-sw.js", document.baseURI);
    var scriptURL = "rdt-coi-sw.js" +
      (coep === "require-corp" ? "?coep=require-corp" : "");

    navigator.serviceWorker.register(scriptURL, {
      scope: expectedScope,
      updateViaCache: "none"
    }).then(function (registration) {
      if (registration.scope !== expectedScope) {
        throw new Error("unexpected-registration-scope");
      }
      return registration.update().then(function () {
        return waitForActiveWorker(registration);
      }).then(function (active) {
        if (!matchesWorker(active, expectedScript)) {
          throw new Error("active-worker-script-mismatch");
        }
        return claimAndWaitForController(active, expectedScript);
      });
    }).then(function () {
      var tried = false;
      try {
        tried = sessionStorage.getItem(KEY) === "1";
      } catch (error) {
        done("failed", "session-storage-unavailable");
        return;
      }

      if (tried) {
        done("failed", "controller-present-but-not-isolated-after-reload");
        return;
      }

      try {
        sessionStorage.setItem(KEY, "1");
      } catch (error) {
        done("failed", "session-storage-unavailable");
        return;
      }

      done("reloading", "controller-acquired");
      location.reload();
    }).catch(failure);
  } catch (error) {
    failure(error);
  }
})();
