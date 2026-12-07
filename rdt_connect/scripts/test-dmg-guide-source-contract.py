from pathlib import Path
import hashlib

root = Path(__file__).resolve().parents[1]
guide = root / "assets/macos-dmg-template/Installation_Guide.html"
icon = root / "assets/macos-dmg-template/rdt_connect_guide_icon_240.png"
helper = root / "scripts/apply-macos-file-icon.swift"
builder = (root / "scripts/build-custom-dmg.py").read_text(encoding="utf-8")

assert guide.is_file(), "repository-owned DMG guide missing"
html = guide.read_text(encoding="utf-8")
assert html.count("data:image/png;base64") == 5, "embedded guide images changed"

assert icon.is_file(), "permanent Installation Guide icon missing"
icon_bytes = icon.read_bytes()
assert hashlib.sha256(icon_bytes).hexdigest() == (
    "ecc4590c528f64f6dc60c0c1c17a0617f85504678592ad5682d106761774d982"
), "Installation Guide icon differs from approved original"
assert len(icon_bytes) >= 24 and icon_bytes[:8] == bytes.fromhex("89504e470d0a1a0a")
assert (
    int.from_bytes(icon_bytes[16:20], "big"),
    int.from_bytes(icon_bytes[20:24], "big"),
) == (240, 240), "Installation Guide icon must be 240x240"

assert helper.is_file(), "native Finder icon helper missing"
helper_text = helper.read_text(encoding="utf-8")
assert "import AppKit" in helper_text
assert "NSWorkspace.shared.setIcon(image, forFile: targetPath, options: [])" in helper_text

assert 'source_guide = ROOT / "assets" / "macos-dmg-template" / "Installation_Guide.html"' in builder
assert 'TEMPLATE = BUILD / "custom-dmg-template" / "Installation_Guide.html"' in builder
assert "TEMPLATE.parent.mkdir(parents=True, exist_ok=True)" in builder
assert '"/usr/bin/ditto", "--rsrc", "--extattr", "--acl",' in builder
assert "TEMPLATE.read_bytes() != source_guide.read_bytes()" in builder
assert "read_xattr_bytes(source_guide" not in builder, (
    "repository HTML must not be required to carry machine-local Finder metadata"
)

swift = 'run(["swift", str(icon_helper), str(guide_icon), str(TEMPLATE)])'
finder = 'finder_info = read_xattr_bytes(TEMPLATE, "com.apple.FinderInfo", "iconized staged guide")'
fork = 'resource_fork = read_xattr_bytes(TEMPLATE, "com.apple.ResourceFork", "iconized staged guide")'
assert swift in builder and finder in builder and fork in builder
assert builder.index(swift) < builder.index(finder)
assert builder.index(swift) < builder.index(fork)
assert "Finder's valid custom ICNS resource" in builder
assert "approved repository Installation_Guide.html is missing" in builder

print("PASS: guide source, exact icon, native helper and staged Finder metadata contract.")
