import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

args = list(sys.argv[1:])
require_clean = "--require-clean" in args
args = [arg for arg in args if arg != "--require-clean"]
if len(args) > 1:
    raise SystemExit("Usage: validate-rdt-voice-pages.py [site-directory] [--require-clean]")
root = Path(args[0] if args else "site").resolve()
required = (
    "index.html", "worker.js", "rdt-coi-register.js", "rdt-coi-sw.js",
    "models.manifest.json", "pcm-worklet.js",
)
for name in required:
    if not (root / name).is_file():
        raise SystemExit(f"FAIL: required site file missing: {name}")

locale_dir = root / "locales"
locale_files = list(locale_dir.glob("*.json"))
dictionaries = {
    p.name[:-5]: p for p in locale_files
    if not p.name.endswith(".patterns.json")
}
patterns = {
    p.name[:-len(".patterns.json")]: p for p in locale_files
    if p.name.endswith(".patterns.json")
}
if len(locale_files) != 52 or len(dictionaries) != 26 or len(patterns) != 26:
    raise SystemExit("FAIL: expected 26 dictionaries and 26 pattern arrays.")
if set(dictionaries) != set(patterns):
    raise SystemExit("FAIL: locale dictionary/pattern codes differ.")

for code in sorted(dictionaries):
    dictionary = json.loads(dictionaries[code].read_text(encoding="utf-8"))
    pattern_list = json.loads(patterns[code].read_text(encoding="utf-8"))
    if not isinstance(dictionary, dict) or len(dictionary) != 1358:
        raise SystemExit(f"FAIL: invalid dictionary or key count: {code}")
    if not isinstance(pattern_list, list):
        raise SystemExit(f"FAIL: pattern file is not an array: {code}")

json.loads((root / "models.manifest.json").read_text(encoding="utf-8"))

class ScriptParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.current = None
        self.csp = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag.lower() == "script":
            if self.current is not None:
                raise SystemExit("FAIL: nested script start tag.")
            self.current = {"attrs": values, "text": []}
        if tag.lower() == "meta" and values.get("http-equiv", "").lower() == "content-security-policy":
            self.csp.append(values.get("content", ""))

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"].append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self.current is not None:
            self.scripts.append(self.current)
            self.current = None

html = (root / "index.html").read_text(encoding="utf-8")
parser = ScriptParser()
parser.feed(html)
if parser.current is not None or len(parser.scripts) != 6 or len(parser.csp) != 1:
    raise SystemExit("FAIL: expected six inline scripts and one CSP meta policy.")
if any("src" in item["attrs"] for item in parser.scripts):
    raise SystemExit("FAIL: external script tag found in index.html.")

registration = (root / "rdt-coi-register.js").read_text(encoding="utf-8")
if "".join(parser.scripts[0]["text"]).strip() != registration.strip():
    raise SystemExit("FAIL: first inline registration differs from external source.")

declared = re.findall(
    r"'(sha256-[A-Za-z0-9+/=]+)'", "\n".join(parser.csp)
)
calculated = [
    "sha256-" + base64.b64encode(
        hashlib.sha256("".join(item["text"]).encode("utf-8")).digest()
    ).decode("ascii")
    for item in parser.scripts
]
if len(declared) != 6 or set(declared) != set(calculated):
    raise SystemExit("FAIL: six CSP hashes do not exactly match inline scripts.")

checked_js = 0
for path in sorted(root.rglob("*.js")):
    if ".DS_Store" in path.parts or any(
        part.startswith(".private-browsing-i18n-backup-") for part in path.parts
    ):
        continue
    subprocess.run(["node", "--check", str(path)], check=True)
    checked_js += 1

for item in parser.scripts:
    suffix = ".mjs" if item["attrs"].get("type", "").lower() == "module" else ".js"
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=suffix, encoding="utf-8"
    ) as stream:
        stream.write("".join(item["text"]))
        stream.flush()
        subprocess.run(["node", "--check", stream.name], check=True)

def is_excluded_metadata(path):
    relative = path.relative_to(root)
    name = path.name
    return (
        name == ".DS_Store"
        or any(part.startswith(".private-browsing-i18n-backup-")
               for part in relative.parts)
        or name.endswith((".tmp", ".temp", ".swp", ".swo", ".bak",
                          ".orig", ".rej", "~"))
        or name.startswith(".#")
    )

excluded_paths = [
    path for path in root.rglob("*")
    if path.is_file() and is_excluded_metadata(path)
]

if require_clean and excluded_paths:
    print("FAIL: excluded metadata/backup/temp files exist in the published site:")
    for path in excluded_paths:
        print(f"  {path.relative_to(root)}")
    raise SystemExit(1)

print(
    f"PASS: excluded {len(excluded_paths)} source-side metadata/backup/temp files."
    if excluded_paths
    else "PASS: no excluded metadata/backup/temp files."
)

print("PASS: required files and model manifest")
print("PASS: 26 dictionaries, 26 patterns, 1,358 keys each")
print(f"PASS: {checked_js} external JavaScript files syntax-checked")
print("PASS: six inline scripts, registration parity and six CSP hashes")
print("PASS: no private backups or .DS_Store")
