const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = process.cwd();
const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
const main = fs.readFileSync(path.join(root, "src/main.ts"), "utf8");
const css = fs.readFileSync(path.join(root, "src/style.css"), "utf8");

assert.match(
  html,
  /<span id="generate-qr-tooltip-wrap"[\s\S]*?<button id="generate-qr"[\s\S]*?<span id="generate-qr-tooltip"[^>]*><\/span>[\s\S]*?<\/span>\s*<button id="copy-link"/,
  "disabled Generate QR control must have a tooltip wrapper and tooltip text node",
);

assert.match(
  main,
  /function updateGenerateQrAvailability\(_locked = busy\)[\s\S]{0,300}const disabled =\s*!backend\.running[\s\S]{0,160}generateQrButton\.disabled = disabled/,
  "Generate QR remains enabled for a running backend while route provisioning is needed",
);
assert.doesNotMatch(
  main,
  /remoteActionHelp\.textContent\s*\|\||String\(\s*remoteActionHelp\.textContent/,
  "UI state must never be derived by reading text back from DOM nodes",
);
assert.match(main, /copyRemoteUrlButton\.disabled = busy \|\| !r\.copyUrlEnabled/, "remote URL copy requires verified readiness");
assert.match(main, /updateGenerateQrAvailability\(value\)/, "settings lock updates must refresh disabled state and tooltip");
assert.match(main, /updateGenerateQrAvailability\(busy\)/, "remote status updates must refresh disabled state and tooltip");
assert.match(
  main,
  /generateQrButton\.addEventListener\("click"[\s\S]*?remoteReadiness\.ensureReady\(\)[\s\S]*?ready\.kind !== "ready"[\s\S]*?throw new Error/,
  "the click handler must ensure and independently verify readiness before QR creation",
);

assert.match(
  css,
  /\.qr-generate-tooltip-wrap\[data-disabled="true"\]:hover[\s\S]*?\.qr-generate-tooltip/,
  "pointer hover must reveal the disabled-state tooltip",
);

assert.match(
  css,
  /\.qr-generate-tooltip-wrap\[data-disabled="true"\]:focus-visible[\s\S]*?\.qr-generate-tooltip/,
  "keyboard focus must reveal the disabled-state tooltip",
);

console.log("PASS: Generate QR is available when the local backend is running, including while route setup is needed.");
console.log("PASS: Remote URL display/copy also requires a verified HTTPS route.");
console.log("PASS: Disabled QR control exposes its reason on hover and keyboard focus.");
console.log("PASS: Existing click-handler route verification remains fail-closed.");
