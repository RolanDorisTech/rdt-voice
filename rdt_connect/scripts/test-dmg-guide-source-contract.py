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

# RDT_DEV13_PERMANENT_GUIDE_AND_DMGBUILD_CONTRACT
import hashlib as _rdt_hashlib
import os as _rdt_os
import runpy as _rdt_runpy
import tempfile as _rdt_tempfile

_rdt_canonical = root / "assets" / "macos-dmg-template"
_rdt_guide = _rdt_canonical / "Installation_Guide.html"
_rdt_sidecar = _rdt_canonical / ".rdt-connect-install-guide-assets"
_rdt_builder_path = root / "scripts" / "build-custom-dmg.py"
_rdt_builder = _rdt_builder_path.read_text(encoding="utf-8")

def _rdt_sha(path):
    return _rdt_hashlib.sha256(path.read_bytes()).hexdigest()

assert _rdt_guide.is_file()
assert _rdt_sha(_rdt_guide) == (
    "b732975eed0d62e126a84b1fac3425c65a980a154cee292ba6cbfd4721baac37"
)
assert _rdt_sidecar.is_dir()

_rdt_expected_images = {
    "Open Anyway Step 1.png": "211d59f061f6c4d80c738d555f51147d378fb1d03c114ae86fa0ca0dbf3fa4d1",
    "Open Anyway Step 2.png": "f07f150a6235ca79b55ca1bb5d7fd4bf706c518689b863bdb095403e180d4256",
    "Open Anyway Step 3.png": "c6d046c9d28e3c7b2dd1f3c0ca9e0b154b1fa94a4aaa0e0d991b55b966200b84",
}
for _rdt_name, _rdt_digest in _rdt_expected_images.items():
    _rdt_image = _rdt_sidecar / _rdt_name
    assert _rdt_image.is_file(), f"permanent guide image missing: {_rdt_image}"
    assert _rdt_sha(_rdt_image) == _rdt_digest, (
        f"permanent guide image hash changed: {_rdt_image}"
    )

assert 'source_guide = ROOT / "assets" / "macos-dmg-template" / "Installation_Guide.html"' in _rdt_builder
assert 'TEMPLATE = BUILD / "custom-dmg-template" / "Installation_Guide.html"' in _rdt_builder
assert "TEMPLATE.parent.mkdir(parents=True, exist_ok=True)" in _rdt_builder
assert "_require_extracted_guide_assets(source_guide)" in _rdt_builder
assert "guide_assets = _require_extracted_guide_assets(source_guide)" in _rdt_builder
assert "approved repository Installation_Guide.html is missing" in _rdt_builder
assert "DMGBUILD_BIN" in _rdt_builder
assert "def find_dmgbuild(" in _rdt_builder
assert "DMGBUILD_BIN" in _rdt_builder
assert "candidate_groups" in _rdt_builder
assert "override" in _rdt_builder

_rdt_namespace = _rdt_runpy.run_path(str(_rdt_builder_path))
_rdt_resolver = _rdt_namespace["find_dmgbuild"]

def _rdt_fake_dmgbuild(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\nprintf '%s\\n' 'usage: dmgbuild'\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path

with _rdt_tempfile.TemporaryDirectory(prefix="rdt-dmgbuild-contract-") as _rdt_temp:
    _rdt_base = Path(_rdt_temp)
    _rdt_project = _rdt_fake_dmgbuild(_rdt_base / "project-tools" / "bin" / "dmgbuild")
    _rdt_system = _rdt_fake_dmgbuild(_rdt_base / "python-tools" / "bin" / "dmgbuild")

    _rdt_selected = _rdt_resolver(
        candidate_groups=[[_rdt_project], [_rdt_system]],
        override="",
    )
    assert Path(_rdt_selected) == _rdt_project.resolve()

    _rdt_override = _rdt_resolver(
        candidate_groups=[],
        override=str(_rdt_system),
    )
    assert Path(_rdt_override) == _rdt_system.resolve()

    _rdt_second = _rdt_fake_dmgbuild(_rdt_base / "project-tools-2" / "bin" / "dmgbuild")
    try:
        _rdt_resolver(candidate_groups=[[_rdt_project, _rdt_second]], override="")
    except RuntimeError as _rdt_error:
        assert "same priority" in str(_rdt_error)
    else:
        raise AssertionError("ambiguous dmgbuild executables were accepted")

print("PASS: permanent guide source, screenshot hashes, and generated build template contract.")
from pathlib import Path as _DmgToolContractPath
_dmg_req = _DmgToolContractPath(__file__).with_name("requirements-dmgbuild.txt")
_dmg_setup = _DmgToolContractPath(__file__).with_name("setup-custom-dmg-tooling.sh")
assert _dmg_req.is_file()
assert _dmg_req.read_text(encoding="utf-8").strip() == "dmgbuild==2.0.0"
assert _dmg_setup.is_file()
_dmg_setup_text = _dmg_setup.read_text(encoding="utf-8")
assert "dmgbuild-venv" in _dmg_setup_text
assert '"$BASE_PYTHON" -m venv "$VENV"' in _dmg_setup_text
assert "pip install" in _dmg_setup_text
print("PASS: pinned dmgbuild dependency and reproducible tooling bootstrap contract.")

print("PASS: dmgbuild priority, override, and ambiguity regression tests.")
