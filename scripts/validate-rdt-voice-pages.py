#!/usr/bin/env python3
import argparse
import base64
import hashlib
import json
import re
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("site_directory", nargs="?", default="site")
ap.add_argument("--require-clean", action="store_true")
args = ap.parse_args()
root = Path(args.site_directory).resolve()
if not root.is_dir():
    raise SystemExit(f"FAIL: site directory missing: {root}")

EXCLUDED_DIRS = {
    ".git", "node_modules", "__pycache__", ".cache", ".wrangler", "build",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "__MACOSX",
}
EXCLUDED_SUFFIXES = (
    ".tmp", ".temp", ".swp", ".swo", ".bak", ".orig", ".rej", "~",
)

def excluded(relative):
    return any(
        part == ".DS_Store"
        or part in EXCLUDED_DIRS
        or part.startswith(".private-browsing-i18n-backup-")
        or part.startswith(".#")
        or part.endswith(EXCLUDED_SUFFIXES)
        for part in relative.parts
    )

entries = list(root.rglob("*"))
excluded_entries = [
    p for p in entries if excluded(p.relative_to(root))
]
if args.require_clean and excluded_entries:
    print("FAIL: excluded metadata/backup/cache entries in production site:")
    for p in excluded_entries[:20]:
        print(" ", p.relative_to(root).as_posix())
    raise SystemExit(1)
print(f"PASS: excluded source-side metadata entries: {len(excluded_entries)}")

for name in (
    "index.html", "worker.js", "rdt-coi-register.js",
    "rdt-coi-sw.js", "models.manifest.json", "pcm-worklet.js",
):
    p = root / name
    if not p.is_file() or p.is_symlink():
        raise SystemExit(f"FAIL: required regular file missing: {name}")

locale_dir = root / "locales"
locale_files = sorted(locale_dir.glob("*.json"))
dictionaries = {
    p.name[:-5]: p for p in locale_files
    if not p.name.endswith(".patterns.json")
}
patterns = {
    p.name[:-len(".patterns.json")]: p for p in locale_files
    if p.name.endswith(".patterns.json")
}
if (
    len(locale_files) != 52
    or len(dictionaries) != 26
    or len(patterns) != 26
    or set(dictionaries) != set(patterns)
):
    raise SystemExit("FAIL: expected 26 matching dictionary/pattern pairs.")

locale_key_counts = []
pattern_entry_counts = {}
pattern_contracts = {}

def pattern_json_shape(value):
    """Describe JSON structure without comparing translated leaf values."""
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise SystemExit("FAIL: pattern object has a non-string key.")
        return (
            "object",
            tuple(
                (key, pattern_json_shape(value[key]))
                for key in sorted(value)
            ),
        )
    if isinstance(value, list):
        return ("array", tuple(pattern_json_shape(item) for item in value))
    if value is None:
        return ("null",)
    if isinstance(value, bool):
        return ("boolean",)
    if isinstance(value, (int, float)):
        return ("number",)
    if isinstance(value, str):
        return ("string",)
    raise SystemExit(
        f"FAIL: unsupported pattern JSON value: {type(value).__name__}"
    )



if "en" not in dictionaries or "en" not in patterns:
    raise SystemExit("FAIL: canonical English dictionary/pattern pair is missing.")

for code in sorted(dictionaries):
    try:
        dictionary = json.loads(dictionaries[code].read_text(encoding="utf-8"))
        pattern_list = json.loads(patterns[code].read_text(encoding="utf-8"))
    except Exception as exc:
        raise SystemExit(f"FAIL: locale JSON {code}: {exc}")

    if not isinstance(dictionary, dict) or not dictionary:
        raise SystemExit(f"FAIL: invalid or empty dictionary: {code}")

    if not isinstance(pattern_list, list) or not pattern_list:
        raise SystemExit(f"FAIL: pattern JSON is not a non-empty array: {code}")

    locale_key_counts.append(len(dictionary))
    pattern_entry_counts[code] = len(pattern_list)

    pattern_contracts[code] = pattern_json_shape(pattern_list)

if len(set(locale_key_counts)) != 1:
    raise SystemExit("FAIL: locale dictionaries have inconsistent key counts.")

if len(set(pattern_entry_counts.values())) != 1:
    raise SystemExit(
        f"FAIL: locale pattern arrays have inconsistent entry counts: "
        f"{pattern_entry_counts}"
    )

reference_contract = pattern_contracts["en"]

for code, contract in sorted(pattern_contracts.items()):
    if contract != reference_contract:
        raise SystemExit(
            f"FAIL: locale pattern structure, IDs, field sets, order, or "
            f"regex definitions differ from English: {code}"
        )

locale_key_count = locale_key_counts[0]
pattern_entry_count = pattern_entry_counts["en"]

manifest = json.loads((root / "models.manifest.json").read_text(encoding="utf-8"))
if not isinstance(manifest, (dict, list)):
    raise SystemExit("FAIL: model manifest must be an object or array.")

class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items = []
        self.current = None
        self.csp = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag.lower() == "script":
            if self.current is not None:
                raise SystemExit("FAIL: nested script tag.")
            self.current = {"attrs": values, "text": []}
        if (
            tag.lower() == "meta"
            and values.get("http-equiv", "").lower() == "content-security-policy"
        ):
            self.csp.append(values.get("content", ""))

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"].append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self.current is not None:
            self.items.append(self.current)
            self.current = None

html = (root / "index.html").read_text(encoding="utf-8")
parser = Scripts()
parser.feed(html)
if parser.current is not None or len(parser.items) != 6 or len(parser.csp) != 1:
    raise SystemExit("FAIL: expected six inline scripts and one CSP policy.")
if any("src" in item["attrs"] for item in parser.items):
    raise SystemExit("FAIL: index.html contains an external script tag.")

inline = ["".join(item["text"]) for item in parser.items]
registration = (root / "rdt-coi-register.js").read_text(encoding="utf-8")
worker = (root / "rdt-coi-sw.js").read_text(encoding="utf-8")
if inline[0].strip() != registration.strip():
    raise SystemExit("FAIL: inline and external COI registration sources differ.")

page_version = re.search(r'\bvar VERSION\s*=\s*["\']([^"\']+)', inline[0])
worker_version = re.search(
    r'\bconst RDT_COI_SW_VERSION\s*=\s*["\']([^"\']+)', worker
)
if (
    not page_version or not worker_version
    or page_version.group(1) != worker_version.group(1)
    or "RDT_COI_CLAIM_AND_REPORT" not in inline[0]
    or "RDT_COI_CLAIM_AND_REPORT" not in worker
    or "controllerchange" not in inline[0]
):
    raise SystemExit("FAIL: COI worker handshake parity/version check.")

declared = re.findall(
    r"'(sha256-[A-Za-z0-9+/=]+)'", "\n".join(parser.csp)
)
calculated = [
    "sha256-" + base64.b64encode(
        hashlib.sha256(script.encode("utf-8")).digest()
    ).decode("ascii")
    for script in inline
]
if len(declared) != 6 or set(declared) != set(calculated):
    raise SystemExit("FAIL: six CSP hashes do not match the inline scripts.")

checked = 0
for p in sorted(root.rglob("*")):
    relative = p.relative_to(root)
    if excluded(relative) or not p.is_file():
        continue
    if p.is_symlink():
        raise SystemExit(f"FAIL: site symlink not allowed: {relative}")
    if p.suffix.lower() in {".js", ".mjs", ".cjs"}:
        subprocess.run(["node", "--check", str(p)], check=True)
        checked += 1

for item in parser.items:
    suffix = ".mjs" if item["attrs"].get("type", "").lower() == "module" else ".js"
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=suffix, encoding="utf-8"
    ) as stream:
        stream.write("".join(item["text"]))
        stream.flush()
        subprocess.run(["node", "--check", stream.name], check=True)

print("PASS: required files and model manifest")
print(f"PASS: 26 dictionaries and 26 pattern arrays; {locale_key_count:,} matching keys each")
print(f"PASS: {pattern_entry_count} pattern entries with matching fields, IDs, order, and regex definitions across all locales")
print(f"PASS: {checked} external JavaScript files and six inline scripts")
print("PASS: inline registration parity, versioned COI handshake and six CSP hashes")
