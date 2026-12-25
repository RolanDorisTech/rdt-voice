#!/usr/bin/env python3
"""Package an already-built RDT Connect .app into the approved custom DMG."""

from pathlib import Path
from datetime import datetime
import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import struct
import sys


def _is_obsolete_guide_archive_asset(asset_reference):
    """Recognize only the superseded macOS guide ZIP manifest entry."""
    from pathlib import PurePosixPath

    archive_name = "RDT_Connect_Installation_Guide_HTML_v8_Centered_Larger_Steps_20261016.zip"

    def values(value):
        if isinstance(value, dict):
            for key in ("path", "relative_path", "asset", "file", "filename", "name"):
                if key in value:
                    yield from values(value[key])
        elif isinstance(value, (tuple, list)):
            for item in value:
                yield from values(item)
        elif value is not None:
            yield str(value)

    for raw in values(asset_reference):
        normalized = raw.replace("\\", "/")
        path = PurePosixPath(normalized)
        if path.name == archive_name and "Source_Packages" in path.parts:
            return True
    return False



def _require_extracted_guide_assets(
    source_guide,
    expected_guide_sha256="b732975eed0d62e126a84b1fac3425c65a980a154cee292ba6cbfd4721baac37",
    expected_sidecar_tree_sha256="e5fc36304bb29e4f7561cada5baa2e24c42bdc2d7d623dc3ac06a1f394e3b047",
    require_canonical=True,
):
    """Require the checked-in guide and its adjacent, integrity-pinned offline assets."""
    import hashlib
    from pathlib import Path

    guide = Path(source_guide).resolve()
    canonical = (ROOT / "assets" / "macos-dmg-template" / "Installation_Guide.html").resolve()

    if require_canonical and guide != canonical:
        raise RuntimeError(
            "Installation Guide source must be the permanent repository asset: "
            f"{canonical}; received {guide}"
        )

    if not guide.is_file() or guide.stat().st_size == 0:
        raise RuntimeError(f"permanent Installation Guide HTML is missing or empty: {guide}")

    def sha256(path):
        digest = hashlib.sha256()
        with Path(path).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    guide_hash = sha256(guide)
    if expected_guide_sha256 and guide_hash != expected_guide_sha256:
        raise RuntimeError(
            "permanent Installation Guide HTML integrity mismatch: "
            f"expected {expected_guide_sha256}; found {guide_hash}: {guide}"
        )

    sidecar = guide.parent / ".rdt-connect-install-guide-assets"
    if not sidecar.is_dir():
        raise RuntimeError(
            f"permanent Installation Guide screenshot sidecar is missing: {sidecar}"
        )

    required_screenshots = {
        "Open Anyway Step 1.png": "211d59f061f6c4d80c738d555f51147d378fb1d03c114ae86fa0ca0dbf3fa4d1",
        "Open Anyway Step 2.png": "f07f150a6235ca79b55ca1bb5d7fd4bf706c518689b863bdb095403e180d4256",
        "Open Anyway Step 3.png": "c6d046c9d28e3c7b2dd1f3c0ca9e0b154b1fa94a4aaa0e0d991b55b966200b84",
    }

    for name, expected_hash in required_screenshots.items():
        image = sidecar / name
        if not image.is_file() or image.stat().st_size == 0:
            raise RuntimeError(f"permanent Installation Guide screenshot is missing: {image}")
        actual_hash = sha256(image)
        if expected_guide_sha256 and actual_hash != expected_hash:
            raise RuntimeError(
                f"Installation Guide screenshot integrity mismatch: {image}; "
                f"expected {expected_hash}; found {actual_hash}"
            )

    tree_digest = hashlib.sha256()
    for item in sorted(sidecar.rglob("*")):
        if item.is_symlink():
            raise RuntimeError(
                f"symlinks are not allowed in the permanent guide sidecar: {item}"
            )
        if item.is_file():
            relative = item.relative_to(sidecar).as_posix()
            tree_digest.update(relative.encode("utf-8"))
            tree_digest.update(sha256(item).encode("ascii"))

    actual_tree_hash = tree_digest.hexdigest()
    if expected_sidecar_tree_sha256 and actual_tree_hash != expected_sidecar_tree_sha256:
        raise RuntimeError(
            "permanent Installation Guide sidecar integrity mismatch: "
            f"expected {expected_sidecar_tree_sha256}; found {actual_tree_hash}: {sidecar}"
        )

    print(f"PASS: permanent Installation Guide: {guide}")
    print(f"  HTML SHA-256: {guide_hash}")
    print(f"PASS: adjacent offline screenshot sidecar: {sidecar}")
    print(f"  Sidecar tree SHA-256: {actual_tree_hash}")
    return sidecar



ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
ASSETS = Path.home() / "rdt_connect" / "DMG_Build_Assets"
TEMPLATE = BUILD / "custom-dmg-template" / "Installation_Guide.html"
CONFIG = ROOT / "src-tauri" / "tauri.conf.json"
MARKER_FILE = ROOT / "scripts" / "build-id-sequence.txt"


def stop(message):
    raise SystemExit(f"STOP: {message}")


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def run(command):
    """Run build tools with explicit macOS system paths and local compatibility."""
    import os
    import shutil
    import subprocess
    from pathlib import Path

    arguments = list(map(str, command))
    if not arguments:
        raise ValueError("run() received an empty command")

    # Do not depend on a caller's PATH retaining Apple's system utility paths.
    child_env = os.environ.copy()
    original_path = child_env.get("PATH", "")
    standard_paths = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]

    def merge_path(*groups):
        entries = []
        seen = set()
        for group in groups:
            for entry in group:
                if not entry:
                    continue
                if entry not in seen:
                    entries.append(entry)
                    seen.add(entry)
        return os.pathsep.join(entries)

    child_env["PATH"] = merge_path(
        standard_paths,
        original_path.split(os.pathsep),
    )

    # Apple system utilities used by this builder. These fallbacks also protect
    # verification and mounting when the inherited environment has a restricted PATH.
    system_tool_fallbacks = {
        "hdiutil": "/usr/bin/hdiutil",
        "ditto": "/usr/bin/ditto",
        "diskutil": "/usr/sbin/diskutil",
        "xattr": "/usr/bin/xattr",
        "codesign": "/usr/bin/codesign",
        "plutil": "/usr/bin/plutil",
        "sips": "/usr/bin/sips",
        "osascript": "/usr/bin/osascript",
        "open": "/usr/bin/open",
    }

    if arguments[0] == "swift":
        xcrun = "/usr/bin/xcrun"
        if not os.path.isfile(xcrun) or not os.access(xcrun, os.X_OK):
            raise RuntimeError(
                "macOS xcrun is unavailable; cannot resolve the Swift SDK"
            )

        sdk_result = subprocess.run(
            [xcrun, "--sdk", "macosx", "--show-sdk-path"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        sdk_path = sdk_result.stdout.strip()

        if (
            sdk_result.returncode != 0
            or not sdk_path
            or not os.path.isdir(sdk_path)
        ):
            detail = sdk_result.stderr.strip() or sdk_result.stdout.strip()
            raise RuntimeError(
                "Could not resolve a valid macOS SDK using xcrun. "
                f"{detail or f'xcrun exited {sdk_result.returncode}'}"
            )

        swift_result = subprocess.run(
            [xcrun, "--sdk", "macosx", "--find", "swift"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        swift_path = swift_result.stdout.strip()

        if (
            swift_result.returncode != 0
            or not swift_path
            or not os.path.isfile(swift_path)
            or not os.access(swift_path, os.X_OK)
        ):
            detail = swift_result.stderr.strip() or swift_result.stdout.strip()
            raise RuntimeError(
                "Could not resolve Swift using xcrun. "
                f"{detail or f'xcrun exited {swift_result.returncode}'}"
            )

        arguments = [swift_path, "-sdk", sdk_path, *arguments[1:]]

    elif Path(arguments[0]).name == "dmgbuild":
        # dmgbuild 2.0.0 invokes GNU `sync --file-system <mount-point>`.
        # Prepend a local shim that translates this to native macOS sync.
        tooling_root = Path(arguments[0]).resolve().parents[2]
        compat_bin = tooling_root / "compat-bin"
        compat_bin.mkdir(parents=True, exist_ok=True)

        shim_source = Path(__file__).resolve().with_name(
            "dmgbuild-macos-sync-compat.sh"
        )

        if not shim_source.is_file():
            raise RuntimeError(
                f"Required macOS sync compatibility shim is missing: {shim_source}"
            )

        sync_shim = compat_bin / "sync"
        expected_contents = shim_source.read_bytes()

        if sync_shim.exists():
            if sync_shim.read_bytes() != expected_contents:
                raise RuntimeError(
                    "Unexpected existing dmgbuild sync shim; refusing to overwrite: "
                    f"{sync_shim}"
                )
        else:
            shutil.copy2(shim_source, sync_shim)

        sync_shim.chmod(0o755)

        child_env["PATH"] = merge_path(
            [str(compat_bin)],
            standard_paths,
            original_path.split(os.pathsep),
        )

    else:
        executable = arguments[0]

        if not os.path.isabs(executable) and "/" not in executable:
            resolved = shutil.which(executable, path=child_env["PATH"])

            if not resolved:
                fallback = system_tool_fallbacks.get(executable)
                if (
                    fallback
                    and os.path.isfile(fallback)
                    and os.access(fallback, os.X_OK)
                ):
                    resolved = fallback

            if resolved:
                arguments[0] = resolved

    print("+ " + " ".join(arguments), flush=True)
    subprocess.run(arguments, check=True, env=child_env)


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        stop(f"cannot read valid JSON from {path}: {exc}")


def verify_canonical_versions(root, expected):
    package = load_json(root / "package.json")
    tauri = load_json(root / "src-tauri" / "tauri.conf.json")
    cargo_text = (root / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
    lock_text = (root / "src-tauri" / "Cargo.lock").read_text(encoding="utf-8")

    section = re.search(r"(?ms)^\[package\]\s*(.*?)(?=^\[|\Z)", cargo_text)
    cargo_match = re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', section.group(1)) if section else None
    lock_match = re.search(
        r'(?ms)^\[\[package\]\]\s*\nname = "rdt-connect-desktop"\s*\nversion = "([^"]+)"',
        lock_text,
    )
    versions = {
        "package.json": package.get("version"),
        "tauri.conf.json": tauri.get("version"),
        "Cargo.toml": cargo_match.group(1) if cargo_match else None,
        "Cargo.lock": lock_match.group(1) if lock_match else None,
    }
    if any(value != expected for value in versions.values()):
        stop(f"canonical version mismatch; expected {expected!r}, found {versions}")


def find_dmgbuild(candidate_groups=None, override=None):
    """Select one tested dmgbuild executable deterministically.

    Priority:
      1. Explicit DMGBUILD_BIN override.
      2. Tooling isolated for the current build marker.
      3. The active Python interpreter's scripts directory.
      4. The executable found on PATH.
      5. Other retained project-local dmgbuild tool environments, newest first.

    Multiple valid executables at the same priority fail closed rather than
    silently selecting an arbitrary Python environment.
    """
    import os
    import shutil
    import subprocess
    import sys
    import sysconfig
    from pathlib import Path

    explicit = override if override is not None else os.environ.get("DMGBUILD_BIN")

    def normalize(value):
        if value is None:
            return None
        raw = str(value)
        candidate = Path(raw).expanduser()
        if not candidate.exists() and not candidate.is_absolute():
            located = shutil.which(raw)
            if located:
                candidate = Path(located)
        try:
            return candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            return None

    def valid_executable(value):
        candidate = normalize(value)
        if candidate is None or not candidate.is_file() or not os.access(candidate, os.X_OK):
            return None

        try:
            result = subprocess.run(
                [str(candidate), "--help"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None

        output = (result.stdout or "").lower()
        if result.returncode != 0 or not (
            "usage:" in output or "dmgbuild" in output
        ):
            return None
        return candidate

    if explicit:
        selected = valid_executable(explicit)
        if selected is None:
            raise RuntimeError(
                "DMGBUILD_BIN was explicitly set but is not a working dmgbuild "
                f"executable: {explicit}"
            )
        print(f"PASS: dmgbuild selected from DMGBUILD_BIN: {selected}")
        return str(selected)

    if candidate_groups is None:
        marker = MARKER_FILE.read_text(encoding="utf-8").strip()
        active_tooling = BUILD / f"dmg-custom-tooling-{marker}"

        groups = []
        if active_tooling.is_dir():
            groups.append(sorted(active_tooling.rglob("dmgbuild")))

        python_group = []
        scripts_dir = sysconfig.get_path("scripts")
        if scripts_dir:
            python_group.append(Path(scripts_dir) / "dmgbuild")
        python_group.append(Path(sys.executable).resolve().parent / "dmgbuild")
        groups.append(python_group)

        path_tool = shutil.which("dmgbuild")
        groups.append([Path(path_tool)] if path_tool else [])

        retained_tooling = [
            item for item in BUILD.glob("dmg-custom-tooling-*")
            if item.is_dir() and item != active_tooling
        ]
        retained_tooling.sort(
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        for tooling_dir in retained_tooling:
            groups.append(sorted(tooling_dir.rglob("dmgbuild")))
    else:
        groups = candidate_groups

    attempted = []
    for priority, group in enumerate(groups, start=1):
        normalized = []
        seen = set()
        for value in group:
            candidate = normalize(value)
            if candidate is None or candidate in seen:
                continue
            seen.add(candidate)
            attempted.append(str(candidate))
            normalized.append(candidate)

        working = []
        for candidate in normalized:
            selected = valid_executable(candidate)
            if selected is not None and selected not in working:
                working.append(selected)

        if len(working) == 1:
            selected = working[0]
            print(f"PASS: dmgbuild selected at priority {priority}: {selected}")
            return str(selected)

        if len(working) > 1:
            paths = "\n".join(f"  {item}" for item in working)
            raise RuntimeError(
                "multiple working dmgbuild executables exist at the same "
                f"priority {priority}; refusing arbitrary selection:\n{paths}\n"
                "Set DMGBUILD_BIN only when an explicit override is genuinely required."
            )

    raise RuntimeError(
        "no working dmgbuild executable was found in the active build tooling, "
        "the running Python environment, PATH, or retained project tooling. "
        "Candidates checked:\n  " + "\n  ".join(attempted)
    )



def resolve_app_bundle(product, marker, app_override=None, cargo_target_dir=None):
    """Resolve the marker-isolated app bundle; never default to shared src-tauri/target."""
    if app_override:
        return Path(app_override).expanduser().resolve()

    target_root = (
        Path(cargo_target_dir).expanduser().resolve()
        if cargo_target_dir
        else BUILD / f"rdt-connect-{marker}-cargo-target"
    )
    return target_root / "release" / "bundle" / "macos" / f"{product}.app"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run", action="store_true",
        help="validate inputs and print the intended output; create no DMG"
    )
    args = parser.parse_args()

    config = load_json(CONFIG)
    manifest = load_json(ASSETS / "assets-manifest.json")
    policy = load_json(ASSETS / "distribution-policy.json")
    layout = load_json(ASSETS / "layout.json")

    classification = "LOCAL_ONLY_BUILD_INPUTS_NEVER_PUBLISH_SEPARATELY"
    if manifest.get("classification") != classification:
        stop("asset manifest classification differs from the approved policy.")
    if policy.get("classification") != classification:
        stop("distribution policy classification differs from the approved policy.")
    manifest_upload = manifest.get("upload_policy", {})
    repository_policy = policy.get("repository_policy", {})
    if manifest_upload.get("upload_asset_library_to_github") is not False:
        stop("asset manifest does not explicitly prohibit uploading the asset library.")
    if repository_policy.get("upload_asset_library_to_github") is not False:
        stop("distribution policy does not explicitly prohibit uploading the asset library.")
    if repository_policy.get("commit_loose_assets") is not False:
        stop("distribution policy does not explicitly prohibit committing loose assets.")

    verified_assets = 0
    for item in manifest.get("files", []):
        if _is_obsolete_guide_archive_asset(item):
            _require_extracted_guide_assets(
                ROOT / "assets" / "macos-dmg-template" / "Installation_Guide.html"
            )
            verified_assets += 1
            print("PASS: extracted Installation Guide HTML and sidecar replace the obsolete ZIP input.")
            continue
        p = ASSETS / item["path"]
        if not p.is_file():
            if item.get("required", True):
                stop(f"required asset missing: {p}")
            continue
        if sha256(p) != item.get("sha256"):
            stop(f"approved asset hash mismatch: {p}")
        verified_assets += 1

    source_guide = ROOT / "assets" / "macos-dmg-template" / "Installation_Guide.html"
    if not source_guide.is_file():
        stop(f"approved repository Installation_Guide.html is missing: {source_guide}")
    TEMPLATE.parent.mkdir(parents=True, exist_ok=True)
    # Repository source defines guide content, not machine-local Finder metadata.
    # Stage identical HTML bytes, then create Finder metadata on the staged file.
    def read_xattr_bytes(path, attr, label):
        result = subprocess.run(
            ["/usr/bin/xattr", "-px", attr, str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            stop(f"{label} is missing required metadata: {attr}")
        try:
            return bytes.fromhex(result.stdout)
        except ValueError:
            stop(f"could not decode {attr} metadata for {label}")

    # Remove only the generated staging file so stale attributes cannot pass.
    if TEMPLATE.is_symlink() or TEMPLATE.is_file():
        TEMPLATE.unlink()
    elif TEMPLATE.exists():
        stop(f"generated guide staging path is not a regular file: {TEMPLATE}")

    copy_result = subprocess.run(
        [
            "/usr/bin/ditto", "--rsrc", "--extattr", "--acl",
            str(source_guide), str(TEMPLATE),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if copy_result.returncode != 0:
        stop(f"could not stage Installation_Guide.html: {copy_result.stderr.strip()}")

    if not TEMPLATE.is_file() or TEMPLATE.read_bytes() != source_guide.read_bytes():
        stop("staged guide HTML is not byte-identical to the approved repository source.")

    print("PASS: staged Installation Guide HTML is byte-identical to repository source.")
    print(f"Staged approved Installation Guide: {TEMPLATE}")
    # Apply the permanent repository icon to the staged guide, never Downloads.
    guide_icon = ROOT / "assets" / "macos-dmg-template" / "rdt_connect_guide_icon_240.png"
    icon_helper = ROOT / "scripts" / "apply-macos-file-icon.swift"
    if not guide_icon.is_file():
        stop(f"permanent Installation Guide icon is missing: {guide_icon}")
    if not icon_helper.is_file():
        stop(f"native Finder icon helper is missing: {icon_helper}")

    icon_bytes = guide_icon.read_bytes()
    if len(icon_bytes) < 24 or icon_bytes[:8] != bytes.fromhex("89504e470d0a1a0a"):
        stop("Installation Guide icon is not a valid PNG.")
    icon_width = int.from_bytes(icon_bytes[16:20], "big")
    icon_height = int.from_bytes(icon_bytes[20:24], "big")
    if (icon_width, icon_height) != (240, 240):
        stop(f"expected the permanent 240x240 guide icon, got {icon_width}x{icon_height}.")

    run(["swift", str(icon_helper), str(guide_icon), str(TEMPLATE)])

    finder_info = read_xattr_bytes(TEMPLATE, "com.apple.FinderInfo", "iconized staged guide")
    if len(finder_info) != 32 or not (int.from_bytes(finder_info[8:10], "big") & 0x0400):
        stop("staged Installation Guide does not have Finder's custom-icon flag.")

    resource_fork = read_xattr_bytes(TEMPLATE, "com.apple.ResourceFork", "iconized staged guide")
    if len(resource_fork) < 28:
        stop("staged Installation Guide custom icon resource fork is missing.")
    data_offset, map_offset, data_length, map_length = struct.unpack(">IIII", resource_fork[:16])
    if data_offset + data_length > len(resource_fork) or map_offset + map_length > len(resource_fork):
        stop("staged Installation Guide custom icon resource fork has invalid bounds.")
    resource_map = resource_fork[map_offset:map_offset + map_length]
    type_base = int.from_bytes(resource_map[24:26], "big")
    if type_base + 2 > len(resource_map):
        stop("staged Installation Guide custom icon resource map is invalid.")
    type_count = int.from_bytes(resource_map[type_base:type_base + 2], "big") + 1
    icon_verified = False
    for index in range(type_count):
        entry = type_base + 2 + index * 8
        if entry + 8 > len(resource_map):
            stop("staged Installation Guide resource type list is truncated.")
        kind = resource_map[entry:entry + 4]
        count = int.from_bytes(resource_map[entry + 4:entry + 6], "big") + 1
        refs = type_base + int.from_bytes(resource_map[entry + 6:entry + 8], "big")
        if kind != b"icns":
            continue
        for item in range(count):
            ref = refs + item * 12
            if ref + 12 > len(resource_map):
                stop("staged Installation Guide ICNS reference is truncated.")
            resource_id = int.from_bytes(resource_map[ref:ref + 2], "big", signed=True)
            relative = int.from_bytes(resource_map[ref + 5:ref + 8], "big")
            position = data_offset + relative
            if position + 4 > len(resource_fork):
                stop("staged Installation Guide ICNS resource offset is invalid.")
            payload_size = int.from_bytes(resource_fork[position:position + 4], "big")
            payload = resource_fork[position + 4:position + 4 + payload_size]
            if resource_id == -16455 and payload[:4] == b"icns" and int.from_bytes(payload[4:8], "big") == len(payload):
                icon_verified = True
    if not icon_verified:
        stop("staged Installation Guide is missing Finder's valid custom ICNS resource.")
    print("PASS: permanent 240x240 PNG applied; Finder flag and ICNS resource verified.")

    guide_assets = _require_extracted_guide_assets(source_guide)
    background = ASSETS / layout["background"]

    if not TEMPLATE.is_file():
        stop(f"iconized guide template missing: {TEMPLATE}")
    if sha256(TEMPLATE) != sha256(source_guide):
        stop("iconized guide HTML differs from approved source; refresh the icon template.")
    for p in (guide_assets, background):
        if not p.exists():
            stop(f"required installer input missing: {p}")

    expected_locations = {
        "RDT Connect.app": [484, 140],
        "Applications": [176, 134],
        "Installation_Guide.html": [330, 250],
    }
    expected_visible = [
        "RDT Connect.app", "Applications", "Installation_Guide.html"
    ]
    if layout.get("filesystem") != "APFS" or layout.get("format") != "UDZO":
        stop("layout filesystem/format no longer matches approved APFS/UDZO.")
    if layout.get("window", {}).get("width") != 660 or \
       layout.get("window", {}).get("height") != 400:
        stop("approved Finder window is no longer 660 × 400.")
    if layout.get("icon_size") != 96 or layout.get("text_size") != 12:
        stop("approved Finder icon/text sizes have changed.")
    if layout.get("icon_locations") != expected_locations:
        stop("approved Finder icon positions have changed.")
    if layout.get("visible_root_items") != expected_visible:
        stop("approved visible root items have changed.")

    version = config.get("version", "")
    product = config.get("productName", "")
    identifier = config.get("identifier", "")
    if not re.fullmatch(
        r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
        r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
        r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?",
        version,
    ) or not product or not identifier:
        stop(f"invalid canonical SemVer or app metadata: {version!r}")
    verify_canonical_versions(ROOT, version)

    marker = MARKER_FILE.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"1[A-Z]\d{2}", marker):
        stop(f"invalid build marker: {marker!r}")

    app_override = os.environ.get("RDT_DMG_APP")
    bundle = resolve_app_bundle(
        product,
        marker,
        app_override=app_override,
        cargo_target_dir=os.environ.get("RDT_CARGO_TARGET_DIR"),
    )
    if app_override and bundle.name != f"{product}.app":
        stop(f"RDT_DMG_APP must point to {product}.app: {bundle}")
    print(f"App bundle: {bundle}")
    info_path = bundle / "Contents" / "Info.plist"
    executable = bundle / "Contents" / "MacOS" / "rdt-connect-desktop"
    if not bundle.is_dir() or not info_path.is_file() or not executable.is_file():
        stop(f"built application is missing or incomplete: {bundle}")

    with info_path.open("rb") as f:
        info = plistlib.load(f)
    if info.get("CFBundleIdentifier") != identifier:
        stop("built app bundle identifier differs from tauri.conf.json.")
    schemes = [
        s for entry in info.get("CFBundleURLTypes", [])
        for s in entry.get("CFBundleURLSchemes", [])
    ]
    if "rdtconnect" not in schemes:
        stop("built app bundle does not register the rdtconnect URL scheme.")

    # Refuse to package an old .app left in target/ when the source marker has
    # advanced. BUILD_ID is embedded in the compiled Rust application response.
    try:
        executable_bytes = executable.read_bytes()
    except OSError as exc:
        stop(f"could not read the built RDT Connect executable: {exc}")
    if marker.encode("ascii") not in executable_bytes:
        stop(
            f"built app does not contain active build marker {marker}; "
            "rebuild the app with scripts/build-macos-with-marker.sh before packaging."
        )

    run([__import__("sys").executable, str(ROOT / "scripts" / "verify-custom-dmg-payload.py"), str(bundle), marker])
    dmgbuild = find_dmgbuild()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output = BUILD / f"dmg-custom-{marker}-{stamp}"
    if output.exists():
        stop(f"output folder already exists; refusing to overwrite: {output}")
    dmg = output / f"RDT_Connect_{version}_aarch64.dmg"

    print(f"Validated local asset hashes: {verified_assets}")
    print(f"Internal version: {version}")
    print(f"Canonical SemVer: {version}")
    print(f"Active build marker: {marker}")
    print(f"Registered URL scheme: rdtconnect")
    print(f"dmgbuild: {dmgbuild}")
    print(f"Output: {dmg}")

    if args.dry_run:
        print("PASS: dry-run validation complete; no DMG or output directory created.")
        return

    staging = output / "staging"
    mount = output / "mount"
    output.mkdir(parents=True)
    staging.mkdir()
    mount.mkdir()
    staged_app = staging / f"{product}.app"
    staged_guide = staging / "Installation_Guide.html"
    staged_assets = staging / ".rdt-connect-install-guide-assets"

    run(["/usr/bin/ditto", "--rsrc", "--extattr", "--acl", bundle, staged_app])
    run([__import__("sys").executable, str(__import__("pathlib").Path(__file__).resolve().parent / "dedupe-macos-mlx-dylibs.py"), str(__import__("pathlib").Path(staged_app) / "Contents" / "Resources" / "rdt_voice_backend" / "_internal")])
    # RDT Connect staged-app MLX normalization v1
    # ditto may materialize relative metallib symlinks as regular files.
    # Normalize only the disposable DMG staging copy, never the built app.
    mlx_tool = ROOT / "scripts" / "dedupe-macos-mlx-metallib.py"
    if not mlx_tool.is_file():
        stop(f"required MLX metallib normalizer is missing: {mlx_tool}")
    run([__import__("sys").executable, str(mlx_tool), str(staged_app)])
    run([__import__("sys").executable, str(mlx_tool), str(staged_app), "--verify-only"])

    run(["/usr/bin/ditto", "--rsrc", "--extattr", "--acl", TEMPLATE, staged_guide])
    run(["/usr/bin/ditto", "--rsrc", "--extattr", "--acl", guide_assets, staged_assets])

    def pystr(value):
        return repr(str(value))

    settings = f'''application = {pystr(staged_app)}
guide = {pystr(staged_guide)}
assets = {pystr(staged_assets)}
background_image = {pystr(background)}

files = [application, guide, assets]
symlinks = {{"Applications": "/Applications"}}
hide = [".rdt-connect-install-guide-assets"]

format = "UDZO"
filesystem = "APFS"
background = background_image
window_rect = ((100, 100), (660, 400))
default_view = "icon-view"
include_icon_view_settings = True
arrange_by = None
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
show_icon_preview = False
icon_size = 96
text_size = 12
label_pos = "bottom"

icon_locations = {{
    "RDT Connect.app": (484, 140),
    "Applications": (176, 134),
    "Installation_Guide.html": (330, 250),
}}
'''
    settings_path = output / "dmgbuild-settings.py"
    settings_path.write_text(settings, encoding="utf-8")

    run([dmgbuild, "-s", settings_path, f"RDT Connect {version}", dmg])
    run(["hdiutil", "verify", dmg])

    mounted = False
    try:
        run(["hdiutil", "attach", "-readonly", "-nobrowse",
             "-mountpoint", mount, dmg])
        mounted = True

        mounted_app = mount / f"{product}.app"
        run([__import__("sys").executable, str(ROOT / "scripts" / "verify-custom-dmg-payload.py"), str(mounted_app), marker])
        mounted_guide = mount / "Installation_Guide.html"

        # Verify the actual mounted distribution, not only the source app.
        mlx_check = subprocess.run(
            [
                __import__("sys").executable,
                str(ROOT / "scripts" / "dedupe-macos-mlx-metallib.py"),
                str(mounted_app),
                "--verify-only",
                "--max-app-mib",
                "590",
            ],
            check=False,
        )
        if mlx_check.returncode != 0:
            stop("mounted custom DMG failed the MLX metallib layout/size invariant.")
        print("PASS: mounted custom DMG contains one physical MLX metallib and two relative symlinks.")
        mounted_assets = mount / ".rdt-connect-install-guide-assets"
        mounted_exec = mounted_app / "Contents" / "MacOS" / "rdt-connect-desktop"

        for p in (
            mounted_app, mounted_guide, mounted_assets,
            mounted_assets / "Open Anyway Step 1.png",
            mounted_assets / "Open Anyway Step 2.png",
            mounted_assets / "Open Anyway Step 3.png",
            mount / ".DS_Store", mount / ".background.tiff",
        ):
            if not p.exists():
                stop(f"expected custom installer content missing: {p}")
        if not (mount / "Applications").is_symlink():
            stop("Applications item is not a symbolic link.")
        if sha256(executable) != sha256(mounted_exec):
            stop("mounted app executable hash differs from the built app.")

        with (mounted_app / "Contents" / "Info.plist").open("rb") as f:
            mounted_info = plistlib.load(f)
        mounted_schemes = [
            s for entry in mounted_info.get("CFBundleURLTypes", [])
            for s in entry.get("CFBundleURLSchemes", [])
        ]
        if "rdtconnect" not in mounted_schemes:
            stop("the mounted app does not register rdtconnect.")

        for attr in ("com.apple.FinderInfo", "com.apple.ResourceFork"):
            staged_value = read_xattr_bytes(TEMPLATE, attr, "iconized staged guide")
            mounted_value = read_xattr_bytes(mounted_guide, attr, "mounted DMG guide")
            if staged_value != mounted_value:
                stop(f"custom guide icon metadata differs after DMG packaging: {attr}")
        print("PASS: mounted guide FinderInfo and ResourceFork match iconized staged guide.")

        print("PASS: disk image verified, app hash matches, URL scheme present,")
        print("      Applications link, Finder background, guide and icon metadata checked.")
    finally:
        if mounted:
            import sys
            active_exception = sys.exc_info()[0] is not None
            try:
                run(["hdiutil", "detach", str(mount), "-quiet"])
            except Exception as detach_error:
                if not active_exception:
                    raise
                print(
                    f"WARNING: cleanup could not detach temporary DMG at {mount}: {detach_error}",
                    flush=True,
                )

    digest = sha256(dmg)
    report = output / "VERIFICATION.txt"
    report.write_text(
        f"RDT Connect custom DMG verification\n"
        f"Build marker: {marker}\n"
        f"Internal version: {version}\n"
        f"Canonical SemVer: {version}\n"
        f"DMG filename: {dmg.name}\n"
        f"DMG SHA-256: {digest}\n"
        f"DMG bytes: {dmg.stat().st_size}\n"
        f"Built app executable SHA-256: {sha256(executable)}\n"
        f"URL scheme: rdtconnect\n"
        f"Approved input asset hashes checked: {verified_assets}\n"
        f"Disk image verification: PASS\n"
        f"Mounted installer content checks: PASS\n"
        f"Publication status: NOT PUBLISHED\n",
        encoding="utf-8",
    )
    print(f"PASS: custom DMG verified locally: {dmg}")
    print(f"SHA-256: {digest}")
    print(f"Verification report: {report}")
    print("NOT PUBLISHED. This script never deploys or uploads artifacts.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        stop(f"command failed with exit code {exc.returncode}: {exc.cmd}")
