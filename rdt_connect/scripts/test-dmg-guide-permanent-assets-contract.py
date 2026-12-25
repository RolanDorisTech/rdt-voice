#!/usr/bin/env python3
from pathlib import Path
import hashlib

root = Path(__file__).resolve().parents[1]
assets = root / "assets" / "macos-dmg-template"
guide = assets / "Installation_Guide.html"
sidecar = assets / ".rdt-connect-install-guide-assets"
builder = (root / "scripts" / "build-custom-dmg.py").read_text(encoding="utf-8")

expected = {
    "Installation_Guide.html": "b732975eed0d62e126a84b1fac3425c65a980a154cee292ba6cbfd4721baac37",
    ".rdt-connect-install-guide-assets/Open Anyway Step 1.png": "211d59f061f6c4d80c738d555f51147d378fb1d03c114ae86fa0ca0dbf3fa4d1",
    ".rdt-connect-install-guide-assets/Open Anyway Step 2.png": "f07f150a6235ca79b55ca1bb5d7fd4bf706c518689b863bdb095403e180d4256",
    ".rdt-connect-install-guide-assets/Open Anyway Step 3.png": "c6d046c9d28e3c7b2dd1f3c0ca9e0b154b1fa94a4aaa0e0d991b55b966200b84",
}

for relative, digest in expected.items():
    path = assets / relative
    assert path.is_file() and path.stat().st_size > 0, f"missing permanent asset: {path}"
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    assert actual == digest, f"SHA-256 mismatch: {path}"
    print(f"PASS: {relative}")

assert 'source_guide = ROOT / "assets" / "macos-dmg-template" / "Installation_Guide.html"' in builder
assert 'guide_assets = ROOT / "assets" / "macos-dmg-template" / ".rdt-connect-install-guide-assets"' in builder
assert 'TEMPLATE = BUILD / "custom-dmg-template" / "Installation_Guide.html"' in builder
assert '"/usr/bin/ditto", "--rsrc", "--extattr", "--acl", guide_assets, staged_assets' in builder

print("PASS: custom DMG builder uses permanent repository guide and sidecar.")
