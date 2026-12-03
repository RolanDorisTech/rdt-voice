"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(process.argv[2] || "site");
const registerSource = fs.readFileSync(
  path.join(root, "rdt-coi-register.js"), "utf8"
);
const workerSource = fs.readFileSync(
  path.join(root, "rdt-coi-sw.js"), "utf8"
);

const versionMatch = workerSource.match(
  /const RDT_COI_SW_VERSION = "([^"]+)"/
);
assert.ok(versionMatch, "service-worker handshake version is required");
const version = versionMatch[1];
assert.ok(registerSource.includes(`var VERSION = "${version}"`));
assert.ok(registerSource.includes("controllerchange"));
assert.ok(registerSource.includes("controller-acquired"));
assert.ok(registerSource.includes("updateViaCache: \"none\""));

async function testServiceWorkerClaimHandler() {
  const handlers = new Map();
  let claimCount = 0;
  let acknowledgement = null;

  const self = {
    location: {
      href: "https://example.test/rdt-voice/rdt-coi-sw.js",
      origin: "https://example.test"
    },
    clients: {
      claim: async () => {
        claimCount += 1;
      }
    },
    skipWaiting: async () => {},
    addEventListener: (name, handler) => handlers.set(name, handler)
  };

  vm.runInNewContext(workerSource, {
    self,
    URL,
    Headers,
    Response,
    Promise,
    console
  });

  const activation = {
    waitUntil(promise) {
      this.promise = promise;
    }
  };
  handlers.get("activate")(activation);
  await activation.promise;
  assert.equal(claimCount, 1, "activate must claim matching clients");

  const message = {
    data: {
      type: "RDT_COI_CLAIM_AND_REPORT",
      version
    },
    ports: [{
      postMessage(value) {
        acknowledgement = value;
      }
    }],
    waitUntil(promise) {
      this.promise = promise;
    }
  };
  handlers.get("message")(message);
  await message.promise;

  assert.equal(claimCount, 2, "claim message must explicitly re-claim clients");
  assert.equal(acknowledgement.ok, true);
  assert.equal(acknowledgement.version, version);
}

function createStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem(key) {
      return values.has(key) ? values.get(key) : null;
    },
    setItem(key, value) {
      values.set(key, String(value));
    },
    removeItem(key) {
      values.delete(key);
    }
  };
}

class FakePort {
  constructor() {
    this.peer = null;
    this.onmessage = null;
    this.onmessageerror = null;
  }

  postMessage(data) {
    const callback = this.peer && this.peer.onmessage;
    if (callback) queueMicrotask(() => callback({ data }));
  }

  close() {}
}

class FakeMessageChannel {
  constructor() {
    this.port1 = new FakePort();
    this.port2 = new FakePort();
    this.port1.peer = this.port2;
    this.port2.peer = this.port1;
  }
}

async function testPageWaitsForExactController() {
  const scope = "https://example.test/rdt-voice/";
  const scriptURL = scope + "rdt-coi-sw.js";
  const listeners = new Set();
  let controller = null;
  let reloadCount = 0;

  const activeWorker = {
    scriptURL,
    state: "activated",
    postMessage(message, ports) {
      assert.equal(message.type, "RDT_COI_CLAIM_AND_REPORT");
      assert.equal(message.version, version);

      controller = this;
      for (const listener of [...listeners]) listener();

      ports[0].postMessage({ ok: true, version });
    }
  };

  const registration = {
    scope,
    active: activeWorker,
    installing: null,
    waiting: null,
    update: async () => {}
  };

  const serviceWorker = {
    get controller() {
      return controller;
    },
    addEventListener(name, callback) {
      if (name === "controllerchange") listeners.add(callback);
    },
    removeEventListener(name, callback) {
      if (name === "controllerchange") listeners.delete(callback);
    },
    register: async (url, options) => {
      assert.equal(url, "rdt-coi-sw.js");
      assert.equal(options.scope, scope);
      assert.equal(options.updateViaCache, "none");
      return registration;
    },
    ready: Promise.resolve(registration),
    getRegistrations: async () => [registration]
  };

  class HTMLIFrameElement {}
  HTMLIFrameElement.prototype.credentialless = true;

  const window = {
    crossOriginIsolated: false,
    isSecureContext: true,
    HTMLIFrameElement,
    __rdtCoi: null
  };
  const location = {
    protocol: "https:",
    search: "",
    reload() {
      reloadCount += 1;
    }
  };
  const localStorage = createStorage();
  const sessionStorage = createStorage({
    rdt_coi_reloaded: "1"
  });

  vm.runInNewContext(registerSource, {
    window,
    navigator: { serviceWorker },
    document: { baseURI: scope },
    location,
    localStorage,
    sessionStorage,
    HTMLIFrameElement,
    MessageChannel: FakeMessageChannel,
    URL,
    Promise,
    setTimeout,
    clearTimeout,
    console
  });

  await new Promise(resolve => setTimeout(resolve, 40));

  assert.equal(reloadCount, 1, "reload must occur once after control is acquired");
  assert.equal(
    sessionStorage.getItem("rdt_coi_reloaded_v2"),
    "1",
    "new reload guard must be written"
  );
  assert.equal(
    sessionStorage.getItem("rdt_coi_reloaded"),
    "1",
    "legacy guard must not block the new controller handshake"
  );
  assert.equal(window.__rdtCoi.status, "reloading");
  assert.equal(window.__rdtCoi.reason, "controller-acquired");
  assert.equal(controller, activeWorker);
}

(async () => {
  await testServiceWorkerClaimHandler();
  await testPageWaitsForExactController();
  console.log("PASS: COI worker claim handshake and controller-gated reload.");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
