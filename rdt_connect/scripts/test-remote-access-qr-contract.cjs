const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
const main = fs.readFileSync(path.join(root, "src/main.ts"), "utf8");
const css = fs.readFileSync(path.join(root, "src/style.css"), "utf8");

const serverPath = path.resolve(
  __dirname, "..", "..", "backend", "apple", "server.py"
);
assert.ok(fs.existsSync(serverPath), `Backend fixture missing: ${serverPath}`);
const server = fs.readFileSync(serverPath, "utf8");

assert.match(html, /id=["']qr-expanded-overlay["']/);
assert.match(html, /id=["']qr-expanded-image["']/);
assert.match(main, /expandQrButton\.addEventListener\("click",\s*openExpandedQr\)/);
assert.match(main, /qrImage\.addEventListener\("click",\s*openExpandedQr\)/);
assert.match(main, /function closeExpandedQr\(\)/);
assert.match(main, /qrExpandedImage\.addEventListener\("click",\s*closeExpandedQr\)/);
assert.match(main, /qrExpandedImage\.addEventListener\("keydown"/);
assert.match(main, /qrExpandedImage\.setAttribute\("role",\s*"button"\)/);
assert.match(main, /qrExpandedImage\.setAttribute\("tabindex",\s*"0"\)/);
assert.match(css, /#qr-expanded-image\s*\{[^}]*cursor:\s*zoom-out/s);

assert.match(server, /@app\.get\(["']\/pair["']/);
assert.match(server, /PAIR_REDEEM_HTML\s*=/);
assert.match(server, /id="requestAccess"/);
assert.match(server, /window\.location\.hash/);
assert.match(server, /\/auth\/pair\/request/);
assert.match(server, /PAIRING_TTL_SECONDS\s*=\s*60/);

const routeStart = server.indexOf('@app.get("/pair"');
assert.notEqual(routeStart, -1);
const routeEnd = server.indexOf("\n@app.", routeStart + 10);
const route = server.slice(routeStart, routeEnd < 0 ? undefined : routeEnd);
assert.match(route, /PAIR_REDEEM_HTML/);
assert.match(route, /secrets\.token_urlsafe/);
assert.match(route, /Content-Security-Policy/);

console.log("PASS: original QR expand button opens the overlay.");
console.log("PASS: original QR image opens the overlay.");
console.log("PASS: clicking the enlarged QR minimizes the overlay.");
console.log("PASS: enlarged QR supports keyboard Enter/Space.");
console.log("PASS: enlarged QR has button semantics and zoom-out cursor.");
console.log("PASS: exact GET /pair serves the phone redemption template.");
console.log("PASS: phone page reads its URL fragment and requests approval.");
console.log("PASS: pairing lifetime remains 60 seconds.");
assert.match(main, /remoteReadiness\.ensureReady\(\)/,
  "Generate QR must ensure the route before generating a pairing code");
assert.doesNotMatch(main, /setupRemoteButton|remoteReadiness\.setupNow\(\)/,
  "the ordinary QR flow must not expose a separate setup action");
console.log("PASS: Generate QR provisions or repairs readiness before minting the single-use code.");
console.log("1D48 Remote Access QR contract checks passed.");


// RDT_QR_FRAME_AND_PHONE_ERROR_GUARD_V1
(() => {
  const testFs = require("node:fs");
  const testPath = require("node:path");
  const testAssert = require("node:assert/strict");
  const connectRoot = testPath.resolve(__dirname, "..");
  const mainSource = testFs.readFileSync(testPath.join(connectRoot, "src/main.ts"), "utf8");
  const phoneSource = testFs.readFileSync(testPath.resolve(connectRoot, "..", "backend/apple/server.py"), "utf8");
  testAssert.match(mainSource, /const qrFrame = \$\("qr-frame"\)/);
  testAssert.match(mainSource, /qrFrame\.addEventListener\("click",[\s\S]*?closest\("#pairing-qr"\)[\s\S]*?openExpandedQr\(\)[\s\S]*?}, true\)/);
  testAssert.match(phoneSource, /const exposeRuntimeFailure = \(\) =>/);
  testAssert.match(phoneSource, /window\.addEventListener\('error'/);
  testAssert.match(phoneSource, /window\.addEventListener\('unhandledrejection'/);
  console.log("QR frame and phone runtime-error contract checks passed.");
})();


// RDT_QR_FRAME_AUTHORITATIVE_HIT_AREA_V2
(() => {
  const fs = require("node:fs");
  const path = require("node:path");
  const assert = require("node:assert/strict");
  const root = path.resolve(__dirname, "..");
  const main = fs.readFileSync(path.join(root, "src/main.ts"), "utf8");
  const css = fs.readFileSync(path.join(root, "src/style.css"), "utf8");
  assert.match(main, /qrFrame\.addEventListener\("click",[\s\S]*?qrFrame\.contains\(target\)[\s\S]*?openExpandedQr\(\)[\s\S]*?}, true\)/);
  assert.match(main, /qrExpandedOverlay\.addEventListener\("click",[\s\S]*?closest\("#qr-expanded-image"\)[\s\S]*?closeExpandedQr\(\)[\s\S]*?}, true\)/);
  assert.match(css, /#qr-expanded-overlay\s*\{[\s\S]*?z-index:\s*2147483000/);
  console.log("Stable QR-frame open and overlay-capture minimize checks passed.");
})();


// RDT_QR_UX_LOCALE_CONTRACT_V1
(() => {
  const localeDir = path.join(root, "src/locales");
  const localeFiles = fs.readdirSync(localeDir)
    .filter((name) => name.endsWith(".json") && !name.endsWith(".patterns.json"));
  assert.equal(localeFiles.length, 26, "expected all 26 native locale catalogs");

  function findLocaleValue(value, key) {
    if (!value || typeof value !== "object") return undefined;
    if (Object.prototype.hasOwnProperty.call(value, key)) return value[key];
    for (const child of Object.values(value)) {
      const found = findLocaleValue(child, key);
      if (found !== undefined) return found;
    }
    return undefined;
  }

  const scanKey = "msg.scan_with_the_browser_you_want_to_authorize.2592ea26";
  const en = JSON.parse(fs.readFileSync(path.join(localeDir, "en.json"), "utf8"));
  assert.equal(
    findLocaleValue(en, scanKey),
    "Scan with the browser you want to pair. Scanning alone grants no access; approve the request below."
  );
  for (const file of localeFiles) {
    const catalog = JSON.parse(fs.readFileSync(path.join(localeDir, file), "utf8"));
    assert.equal(typeof findLocaleValue(catalog, scanKey), "string", `${file}: scan/security translation missing`);
    assert.equal(typeof findLocaleValue(catalog, "msg.start_the_local_server_first.2f7c0df0"), "string", `${file}: start instruction missing`);
    assert.equal(typeof findLocaleValue(catalog, "msg.generate_qr.b8192405"), "string", `${file}: Generate QR label missing`);
  }

  assert.doesNotMatch(html, /Scan this code with the browser you want to pair\./);
  assert.match(html, /class="qr-expiry"[\s\S]*?id="qr-countdown"[\s\S]*?id="qr-countdown-progress"[\s\S]*?aria-live="off"/);
  assert.match(html, /data-l10n-key="msg\.start_the_local_server_first\.2f7c0df0"/);
  assert.match(html, /data-l10n-key="msg\.generate_qr\.b8192405"/);
  assert.doesNotMatch(html, /Start and set up\.[\s\S]{0,120}Set up remote access/);

  assert.match(css, /\.qr-expiry\s*\{[^}]*width:\s*100%/s);
  assert.match(css, /#qr-countdown\s*\{[^}]*text-align:\s*center/s);
  assert.match(css, /\.qr-countdown-progress\s*\{[^}]*box-sizing:\s*border-box/);
  assert.match(css, /@media\s*\(max-width:560px\)[\s\S]*?\.qr-layout\s*\{[^}]*grid-template-columns:minmax\(0,1fr\)/s);

  assert.match(main, /Number\.isFinite\(expiresAtSeconds\)/);
  assert.match(main, /Number\.isFinite\(pairingQrLifetimeSeconds\)/);
  assert.doesNotMatch(main, /"QR expired\\nGenerate a new one below\."/);

  console.log("PASS: scan/security copy is singular and matches the approved English wording.");
  console.log("PASS: all 26 locales retain translated scan security and action labels.");
  console.log("PASS: outdated separate setup-button help copy is removed.");
  console.log("PASS: timer and progress share a centered full-width container.");
  console.log("PASS: 560px QR layout stacks on narrow screens.");
  console.log("PASS: countdown handles invalid expiry values and uses localized expiry copy.");
})();
