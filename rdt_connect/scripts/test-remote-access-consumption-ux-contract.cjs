#!/usr/bin/env node
"use strict";

// Regression contract for one-time remote pairing QR lifecycle.
// No backend is started and no pairing token is generated or redeemed.

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");

const appRoot = path.resolve(__dirname, "..");
const mainPath = path.join(appRoot, "src", "main.ts");
const htmlPath = path.join(appRoot, "index.html");
const cssCandidates = [
  path.join(appRoot, "src", "style.css"),
  path.join(appRoot, "src", "styles.css"),
];

function need(value, message) {
  assert.ok(value, message);
}

function readRequired(file, label) {
  need(fs.existsSync(file), label + " is missing: " + file);
  return fs.readFileSync(file, "utf8");
}

const main = readRequired(mainPath, "Application entry point");
const html = readRequired(htmlPath, "Application HTML");
const cssPath = cssCandidates.find((file) => fs.existsSync(file));
need(cssPath, "Application stylesheet");
const css = fs.readFileSync(cssPath, "utf8");

// 1. Current QR state must expose its consumed status to the shared validator.
need(
  main.includes("pairingQrConsumed"),
  "Frontend must track whether the current QR has been consumed",
);
need(
  main.includes("consumed: pairingQrConsumed"),
  "PairingLink snapshot must carry the consumed flag",
);
need(
  main.includes("function currentPairingLink()"),
  "Current PairingLink snapshot helper is missing",
);
need(
  main.includes("function pairingQrUsable()"),
  "Pairing QR usability helper is missing",
);
need(
  main.includes("pairingLinkValid(") &&
    main.includes("currentPairingLink()"),
  "QR usability must delegate to the shared validator and current link snapshot",
);

// 2. Execute the actual TypeScript validator, including its consumed-link rule.
const readinessCandidates = [
  path.join(appRoot, "src", "remote_readiness.ts"),
  path.join(appRoot, "src", "remote-readiness.ts"),
];
const readinessPath = readinessCandidates.find((file) => fs.existsSync(file));
need(readinessPath, "Shared remote-readiness TypeScript module");

const ts = require("typescript");
const readinessSource = fs.readFileSync(readinessPath, "utf8");
const transpiled = ts.transpileModule(readinessSource, {
  compilerOptions: {
    module: ts.ModuleKind.CommonJS,
    target: ts.ScriptTarget.ES2022,
  },
  reportDiagnostics: true,
});

const errors = (transpiled.diagnostics || []).filter(
  (item) => item.category === ts.DiagnosticCategory.Error,
);
need(
  errors.length === 0,
  "Shared validator TypeScript transpilation failed: " +
    errors.map((item) => ts.flattenDiagnosticMessageText(item.messageText, "\n")).join("; "),
);

const readinessModule = new Module(readinessPath, module);
readinessModule.filename = readinessPath;
readinessModule.paths = Module._nodeModulePaths(path.dirname(readinessPath));
readinessModule._compile(transpiled.outputText, readinessPath);

const pairingLinkValid = readinessModule.exports.pairingLinkValid;
need(
  typeof pairingLinkValid === "function",
  "Shared pairingLinkValid export is not available",
);

const origin = "https://mac.tail1234.ts.net:8444";
const identity = "1:1:8888";
const now = 50;
const validLink = {
  origin,
  identity,
  expiresAt: 100,
  consumed: false,
  url: origin + "/pair#" + "a".repeat(43),
};
const readyState = {
  kind: "ready",
  origin,
  identity,
};

assert.equal(
  pairingLinkValid(readyState, validLink, now),
  true,
  "A current, unconsumed, unexpired link should be valid",
);
assert.equal(
  pairingLinkValid(readyState, { ...validLink, consumed: true }, now),
  false,
  "A consumed QR link must be rejected",
);
assert.equal(
  pairingLinkValid(readyState, validLink, validLink.expiresAt),
  false,
  "An expired QR link must be rejected",
);
assert.equal(
  pairingLinkValid(
    readyState,
    { ...validLink, identity: "1:2:8888" },
    now,
  ),
  false,
  "A link for a different backend identity must be rejected",
);
assert.equal(
  pairingLinkValid(
    { ...readyState, origin: "https://other.tail1234.ts.net:8444" },
    validLink,
    now,
  ),
  false,
  "A link for a different readiness origin must be rejected",
);
assert.equal(
  pairingLinkValid({ ...readyState, kind: "checking" }, validLink, now),
  false,
  "A link must be rejected while remote readiness is not ready",
);
assert.equal(
  pairingLinkValid(
    readyState,
    {
      ...validLink,
      url: "https://evil.tail1234.ts.net:8444/pair#" + "a".repeat(43),
    },
    now,
  ),
  false,
  "A link whose embedded URL origin differs must be rejected",
);

// 3. Consumption must retire the QR presentation and disable copy.
need(
  main.includes("markPairingQrUsed") || main.includes("pairingQrConsumed = true"),
  "QR consumption transition function is missing",
);
need(
  main.includes("pairingQrConsumed = true"),
  "QR consumption transition must set the consumed flag",
);
need(
  main.includes('qrImage.classList.add("expired")'),
  "Consumed QR must be visibly retired in the standard presentation",
);
need(
  main.includes('qrExpandedImage.classList.add("expired")'),
  "Consumed QR must be visibly retired in the enlarged presentation",
);
need(
  main.includes("updatePairingQrControls()"),
  "QR control availability must be recalculated after state changes",
);

// 4. Polling must distinguish newly arrived requests from the initial baseline.
const loadStart = main.indexOf("async function loadPairRequests()");
need(loadStart >= 0, "Pair-request polling function is missing");

const possibleEnds = [
  main.indexOf("\nasync function ", loadStart + 1),
  main.indexOf("\nfunction ", loadStart + 1),
].filter((position) => position >= 0);
need(possibleEnds.length > 0, "Unable to locate end of request-polling function");

const loadRequests = main.slice(loadStart, Math.min(...possibleEnds));
need(
  loadRequests.includes("list_pair_requests"),
  "Request polling must retrieve pending pairing requests",
);
need(
  loadRequests.includes("knownPendingRequestIds"),
  "Request polling must retain a known-request baseline",
);
need(
  loadRequests.includes("markPairingQrUsed"),
  "New pending requests must transition the QR into consumed state",
);

// 5. A fresh QR generation must seed the request baseline before minting.
const generateStart = main.indexOf('generateQrButton.addEventListener("click"');
need(generateStart >= 0, "QR generation handler is missing");
const copyStart = main.indexOf('copyLinkButton.addEventListener("click"', generateStart);
need(copyStart > generateStart, "Copy Link handler boundary is missing");

const generateHandler = main.slice(generateStart, copyStart);
const baselineAt = generateHandler.indexOf("loadPairRequests()");
const mintAt = generateHandler.indexOf("generate_pairing_qr");
need(
  baselineAt >= 0 && mintAt > baselineAt,
  "Existing pending requests must be baselined before minting a fresh QR",
);
need(
  generateHandler.includes("pairingQrConsumed = false"),
  "Minting a new QR must initialize its consumed state",
);

// 6. Copy and operator actions retain explicit freshness and approval boundaries.
const copyHandler = main.slice(copyStart, copyStart + 1800);
need(
  copyHandler.includes("pairingQrUsable") ||
    copyHandler.includes("pairingLinkValid"),
  "Copy Link handler must revalidate QR usability",
);
need(
  main.includes("approve_pair_request"),
  "Explicit native approval action must remain available",
);
need(
  main.includes("deny_pair_request"),
  "Explicit native denial action must remain available",
);

// 7. Expanded QR remains dismissible and has a consumed/expired visual state.
for (const id of [
  "pairing-qr",
  "expand-qr",
  "qr-expanded-image",
  "close-expanded-qr",
]) {
  need(
    html.includes('id="' + id + '"'),
    "Required QR UI element is missing: #" + id,
  );
}
need(
  html.includes("qr-expanded-overlay") ||
    html.includes("qr-expanded-dialog"),
  "Expanded QR overlay/dialog is missing",
);
need(
  main.includes("closeExpandedQr") && main.includes("Escape"),
  "Expanded QR must retain close and Escape-key behavior",
);
need(
  css.includes(".expired"),
  "Expired/consumed QR styling is missing",
);

// 8. Retiring a QR clears the old QR object and enlarged image contents.
need(
  main.includes("pairingQr = null"),
  "QR retirement must clear the previous pairing object",
);
need(
  main.includes('qrExpandedImage.removeAttribute("src")') ||
    main.includes('qrExpandedImage.src = ""'),
  "QR retirement must clear the enlarged image source",
);

console.log("PASS: current PairingLink snapshot propagates consumed state.");
console.log("PASS: real TypeScript validator rejects consumed, expired and stale links.");
console.log("PASS: request polling tracks pending-request baseline and QR consumption.");
console.log("PASS: fresh QR generation baselines requests before minting.");
console.log("PASS: Copy Link revalidates and Mac-side approve/deny remain explicit.");
console.log("PASS: enlarged QR dismissal, expiry styling and retirement checks passed.");
console.log("PASS: consumed-QR UX contract completed.");
