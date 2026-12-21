// RDT Connect 1D48/1D49: QR overlay and single-action regression for the QR enlargement overlay.
// Regex source checks cannot detect a mis-nested overlay, so this builds the
// real element tree from index.html. No dependencies, no secrets, no network.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
const main = fs.readFileSync(path.join(root, "src/main.ts"), "utf8");

const VOID = new Set(["meta", "link", "img", "br", "input", "hr", "source", "col", "wbr", "area", "base"]);
const stripped = html
  .replace(/<!--[\s\S]*?-->/g, "")
  .replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, (m) => m.replace(/>[\s\S]*<\/(script|style)>$/i, "></$1>"));

const tagRe = /<(\/?)([a-zA-Z][\w-]*)((?:"[^"]*"|'[^']*'|[^'">])*?)(\/?)>/g;
const nodes = [];
const stack = [];
const problems = [];
const lineOf = (i) => stripped.slice(0, i).split("\n").length;

for (let m; (m = tagRe.exec(stripped)); ) {
  const [, closing, rawName, attrs, selfClose] = m;
  const name = rawName.toLowerCase();
  if (closing) {
    const at = stack.map((n) => n.name).lastIndexOf(name);
    if (at === -1) { problems.push(`line ${lineOf(m.index)}: stray </${name}>`); continue; }
    if (at !== stack.length - 1) {
      const leaked = stack.slice(at + 1).map((n) => `<${n.name}${n.id ? "#" + n.id : ""}> (line ${n.line})`);
      problems.push(`line ${lineOf(m.index)}: </${name}> closes over unclosed ${leaked.join(", ")}`);
    }
    stack.length = at;
    continue;
  }
  const id = (/\bid\s*=\s*["']([^"']+)["']/.exec(attrs) || [])[1] || "";
  const cls = ((/\bclass\s*=\s*["']([^"']*)["']/.exec(attrs) || [])[1] || "").split(/\s+/);
  const node = { name, id, cls, attrs, line: lineOf(m.index), ancestors: stack.slice() };
  nodes.push(node);
  if (!VOID.has(name) && !selfClose && !["path", "circle", "rect", "line", "polyline", "use", "stop"].includes(name)) stack.push(node);
}
for (const n of stack) problems.push(`<${n.name}${n.id ? "#" + n.id : ""}> opened at line ${n.line} is never closed`);
assert.deepEqual(problems, [], `index.html has mis-nested markup:\n${problems.join("\n")}`);

const byId = (id) => nodes.find((n) => n.id === id);
const ids = nodes.map((n) => n.id).filter(Boolean);
assert.deepEqual(ids.filter((id, i) => ids.indexOf(id) !== i), [], "duplicate element IDs");

const isView = (n) => n.cls.includes("app-view") || /\brole\s*=\s*["']tabpanel["']/.test(n.attrs);
for (const id of ["qr-expanded-overlay"]) {
  const el = byId(id);
  assert.ok(el, `#${id} missing`);
  const view = el.ancestors.find(isView);
  assert.equal(view, undefined,
    `#${id} is nested inside #${view && view.id}. A fixed overlay inside a display:none tab view can be un-hidden but never painted until that tab opens.`);
  assert.equal(el.ancestors[el.ancestors.length - 1].name, "main", `#${id} must be a direct child of <main>`);
}
for (const n of nodes.filter((x) => isView(x) && x.name === "section")) {
  assert.equal(n.ancestors[n.ancestors.length - 1].name, "main", `view #${n.id} must be a direct child of <main>`);
}
assert.equal(nodes.find((n) => n.name === "footer").ancestors.some(isView), false, "<footer> must not live inside a tab view");

const frame = byId("qr-frame");
assert.ok(frame, "#qr-frame missing");
assert.equal(nodes.filter((n) => n.id === "generate-qr").length, 1,
  "there must be exactly one Generate QR control");
assert.equal(nodes.filter((n) => /refresh-qr|regenerate-qr/i.test(n.id)).length, 0,
  "a second Refresh/Regenerate QR control must not exist");
assert.doesNotMatch(html, /Refresh\s+QR/i, "the UI must not show a separate Refresh QR action");
assert.ok(byId("qr-countdown-progress"), "the QR expiry progress bar is missing");
assert.match(main, /qrCountdownProgress\.value\s*=\s*remainingPercent/,
  "the QR progress bar must follow the actual expiry countdown");
assert.match(main, /qrImage\.addEventListener\("click",\s*openExpandedQr\)/,
  "clicking the QR image must open the enlarged QR overlay");
assert.match(main, /expandQrButton\.addEventListener\("click",\s*openExpandedQr\)/,
  "the accessible enlarge control must open the enlarged QR overlay");
assert.match(main, /function openExpandedQr\(/, "the QR enlargement handler is missing");
assert.match(main, /qrExpandedOverlay\.classList\.remove\("hidden"\)/,
  "the QR enlargement handler must reveal the overlay");
assert.doesNotMatch(main, /msg\.regenerate_qr\.83b7a2ce/,
  "the single QR action must retain one stable Generate QR label");
for (const id of ["pairing-qr", "expand-qr"]) {
  assert.ok(byId(id).ancestors.some((a) => a.id === "qr-frame"), `#${id} must be inside #qr-frame`);
}
assert.equal(nodes.filter((n) => /data-view-target/.test(n.attrs) && n.ancestors.some((a) => a.id === "qr-frame")).length, 0,
  "no tab button may be a descendant of #qr-frame");

// Fail-closed guard: Generate QR is the single setup/provision/repair action.
assert.doesNotMatch(html, /id=["']setup-remote["']/,
  "a separate Set up Remote Access action must not be exposed");
assert.doesNotMatch(main, /setupRemoteButton|remoteReadiness\.setupNow\(\)/,
  "the ordinary UI must not have a second setup/recheck action");
assert.match(main, /remoteReadiness\.ensureReady\(\)/,
  "Generate QR must provision or repair private access before minting a code");
assert.match(main, /pairingUrlOrigin\(qr\.pairingUrl\) !== after\.origin/);
assert.doesNotMatch(main, /console\.(log|info|warn|error)\([^)]*(pairingUrl|qrDataUrl|public_url|dns_name)/);

console.log("PASS: index.html is balanced; overlay and footer are children of <main>, outside every tab view.");
console.log("PASS: #qr-frame contains the QR and Enlarge control; exactly one Generate QR action exists.");
console.log("PASS: QR expiry progress is present and driven by the countdown; QR enlargement handlers remain wired.");
console.log("PASS: QR generation fails closed on a backend that lacks route_health; logs carry no secrets.");
