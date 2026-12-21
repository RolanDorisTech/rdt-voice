#!/usr/bin/env python3
"""RDT Connect 1D47: execute the served /pair script, not just grep it.

curl 200 + markers + nonce match prove delivery. They do not prove the script
runs. This renders PAIR_REDEEM_HTML exactly as GET /pair serves it (nonce
injected) and runs its script in a stub DOM under an iPhone Safari user agent.
It also pins the CSP directives the page needs so a blocked inline style cannot
turn the page into an unstyled white document. No network, no secrets.
"""
import ast
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2] / "backend" / "apple" / "server.py"
SRC = SERVER.read_text(encoding="utf-8")
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")

HARNESS = r"""
const vm = require('vm'), fs = require('fs');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const els = {}, listeners = {};
const mk = (id) => ({ id, textContent: '', hidden: false, disabled: false, value: 'current', style: {},
  handlers: [], addEventListener(n, f) { this.handlers.push(n); }, setAttribute() {}, append() {}, select() {}, remove() {} });
const document = { getElementById: (id) => els[id] || (els[id] = mk(id)), querySelector: () => mk('m'),
  createElement: () => mk('x'), body: mk('body'), title: 't' };
const window = { location: { hash: cfg.hash, href: 'https://phone.invalid/pair' + cfg.hash, pathname: '/pair', search: '' },
  addEventListener: (n, f) => { listeners[n] = f; } };
window.window = window;
const ctx = vm.createContext({ window, document, navigator: { userAgent: cfg.ua, platform: 'iPhone', maxTouchPoints: 5 },
  history: { replaceState() {} }, crypto: { getRandomValues: (a) => a }, setTimeout, Date, String, Uint8Array,
  btoa: (s) => Buffer.from(s, 'binary').toString('base64'), fetch: async () => ({}) });
let threw = null;
try { vm.runInContext(cfg.js, ctx); } catch (e) { threw = e.name + ': ' + e.message; }
console.log(JSON.stringify({ threw, detected: (els.detected || {}).textContent || '', status: (els.status || {}).textContent || '',
  buttonHandlers: (els.requestAccess || {}).handlers || [], buttonDisabled: !!(els.requestAccess || {}).disabled,
  errorHandlerRegistered: !!listeners.error && !!listeners.unhandledrejection }));
"""


def pair_template() -> str:
    for node in ast.parse(SRC).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "PAIR_REDEEM_HTML" for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("PAIR_REDEEM_HTML not found")


def served_html(nonce: str = "TESTNONCE") -> str:
    # Mirrors pair_landing_page(): first <script> receives the nonce.
    return pair_template().replace("<script>", f'<script nonce="{nonce}">', 1)


def served_script(html: str) -> str:
    match = re.search(r"<script nonce=\"[^\"]+\">\n(.*?)</script>", html, re.S)
    assert match, "served page has no nonce script"
    return match.group(1)


def run(js: str, hash_value: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        harness, cfg = Path(tmp, "h.js"), Path(tmp, "c.json")
        harness.write_text(HARNESS, encoding="utf-8")
        cfg.write_text(json.dumps({"js": js, "hash": hash_value, "ua": IPHONE}), encoding="utf-8")
        out = subprocess.run(["node", str(harness), str(cfg)], capture_output=True, text=True, timeout=20, check=True)
    return json.loads(out.stdout)


class PhonePageRuntimeTests(unittest.TestCase):
    def test_exactly_one_script_so_nonce_injection_covers_all_js(self):
        self.assertEqual(len(re.findall(r"<script\b", pair_template(), re.I)), 1)
        self.assertIn('<script nonce="TESTNONCE">', served_html())

    def test_visible_content_is_static_and_styled_without_javascript(self):
        html = pair_template()
        body = html.split("</style></head><body>", 1)[1].split("<script>", 1)[0]
        for needle in ('id="requestAccess"', 'id="status"', "Request approval", "Ready to request approval."):
            self.assertIn(needle, body)
        self.assertIn("background:#101116", html)  # dark page: a white blank page is not this document

    def test_csp_allows_the_inline_style_and_data_logo_the_page_needs(self):
        route = SRC[SRC.index('@app.get("/pair"'):]
        route = route[: route.index("def _require_same_origin_admin_mutation")]
        self.assertRegex(route, r"style-src 'unsafe-inline'")
        self.assertRegex(route, r"img-src data:")
        self.assertRegex(route, r"script-src 'nonce-\{nonce\}'")

    @unittest.skipUnless(shutil.which("node"), "node is required to execute the phone script")
    def test_script_executes_on_iphone_safari_with_valid_fragment(self):
        result = run(served_script(served_html()), "#" + "a" * 43)
        self.assertIsNone(result["threw"], result["threw"])
        self.assertEqual(result["detected"], "Detected: iPhone \u00b7 Safari")
        self.assertIn("click", result["buttonHandlers"])
        self.assertFalse(result["buttonDisabled"])
        self.assertTrue(result["errorHandlerRegistered"])

    @unittest.skipUnless(shutil.which("node"), "node is required to execute the phone script")
    def test_script_reports_missing_fragment_instead_of_failing_silently(self):
        result = run(served_script(served_html()), "")
        self.assertIsNone(result["threw"], result["threw"])
        self.assertIn("missing or expired", result["status"])
        self.assertTrue(result["buttonDisabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
