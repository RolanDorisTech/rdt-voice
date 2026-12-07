"use strict";

const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const html = fs.readFileSync(process.argv[2], "utf8");
const marker = "/* RDT_CONNECT_REMOTE_ORIGIN_V1 */";
const start = html.indexOf(marker);
const end = html.indexOf("function detectChipFromGpu", start);

assert(start >= 0, "remote-origin marker missing");
assert(end > start, "could not isolate remote-origin helpers");

const helpers = html.slice(start, end);
for (const name of [
  "function rdtDefaultLocalBackendUrl(",
  "function rdtIsRemoteBackendPage(",
  "function rdtDefaultBackendUrl("
]) {
  assert(helpers.includes(name), "missing helper: " + name);
}

assert(
  html.includes("if(rdtIsRemoteBackendPage() && u.origin === window.location.origin) return true;"),
  "exact same-origin allow rule missing"
);
console.log("PASS: exact same-origin allow rule exists");

function runtime(pageUrl) {
  const page = new URL(pageUrl);
  const context = {
    URL,
    window: {
      location: {
        protocol: page.protocol,
        hostname: page.hostname,
        pathname: page.pathname,
        origin: page.origin
      }
    }
  };

  vm.createContext(context);
  vm.runInContext(
    "const FALLBACK_PORT = 8888;\n" +
    helpers +
    "\nglobalThis.__rdt = {" +
    "defaultUrl:RDT_DEFAULT_BACKEND_URL," +
    "defaultBackend:rdtDefaultBackendUrl," +
    "isRemote:rdtIsRemoteBackendPage" +
    "};",
    context,
    { timeout: 1500 }
  );
  return context.__rdt;
}

let r = runtime("https://rolan-macbook-pro.tail619aca.ts.net:8444/pair");
assert.strictEqual(r.isRemote(), true);
assert.strictEqual(r.defaultUrl, "https://rolan-macbook-pro.tail619aca.ts.net:8444");
assert.strictEqual(r.defaultBackend(8892), r.defaultUrl);
console.log("PASS: remote HTTPS page uses exact current origin");

r = runtime("http://127.0.0.1:1420/");
assert.strictEqual(r.isRemote(), false);
assert.strictEqual(r.defaultUrl, "http://127.0.0.1:8888");
assert.strictEqual(r.defaultBackend(8892), "http://127.0.0.1:8892");
console.log("PASS: local HTTP retains loopback and configured port");

r = runtime("https://127.0.0.1:1420/");
assert.strictEqual(r.isRemote(), false);
assert.strictEqual(r.defaultUrl, "https://127.0.0.1:8888");
console.log("PASS: local HTTPS retains secure loopback");

r = runtime("https://rolandoristech.github.io/rdt-voice/");
assert.strictEqual(r.isRemote(), false);
assert.strictEqual(r.defaultUrl, "https://127.0.0.1:8888");
console.log("PASS: official GitHub Pages Voice retains local behavior");

assert(
  html.includes('name:rdtIsRemoteBackendPage() ? "RDT Voice" : "Local 8888"'),
  "initial default backend label missing"
);

const migrationStart = html.indexOf(
  'const b=localStorage.getItem("rdt_backends_v1a9")'
);
const selectedRestore = html.indexOf("setSelectedId(sid)", migrationStart);
assert(migrationStart >= 0 && selectedRestore > migrationStart);

const migration = html.slice(
  migrationStart,
  selectedRestore + "setSelectedId(sid)".length
);

for (const check of [
  "rdtDefaultBackendUrl(savedPort)",
  "if(RDT_LOOPBACK_HOSTS.includes(u.hostname))",
  "isAllowedBackendUrl(p.url)",
  "setBackends(migrated)",
  "setSelectedId(sid)",
  'name:rdtIsRemoteBackendPage() ? "RDT Voice"'
]) {
  assert(migration.includes(check), "migration check failed: " + check);
}
console.log("PASS: saved default migration preserves custom URLs and selected ID");

const portEffectMatch = html.match(
  /useEffect\(\(\)=>\{\s*setBackends\(prev=>prev\.map\(b=>\{\s*if\(b\.id==="default"\)\s*\{[\s\S]*?\}\s*return b;\s*\}\)\);\s*\},\s*\[\s*port\s*\]\s*\);/
);

assert(portEffectMatch, "precise default-backend port effect not found");

const portEffect = portEffectMatch[0];
const compactPortEffect = portEffect.replace(/\s+/g, "");

assert(compactPortEffect.includes("rdtDefaultBackendUrl(port)"));
assert(
  compactPortEffect.includes(
    "if(!RDT_LOOPBACK_HOSTS.includes(u.hostname))returnb;"
  ),
  "port effect must preserve non-loopback backend URLs"
);
console.log("PASS: port changes update the default and preserve custom remote URLs");

console.log("PASS: all remote backend origin regression tests");
