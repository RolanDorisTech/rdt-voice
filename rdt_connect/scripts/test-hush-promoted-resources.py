#!/usr/bin/env python3
"""Verify promoted Hush resources, original backups, build identity, and runtime health."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path


EXPECTED_BACKEND_SHA = "beac3e869f99a1e17fdb3427d3326ef39b30189260539cdef85fb215ae3ce4b8"
EXPECTED_MANIFEST_SHA = "c746de7a945b732f5cc45a1b556b0a277da1d09af99ab16b887f2f0d61e9121d8"

TARGETS = (
    "rdt_voice_backend",
    "rdt_voice_web",
    "rdt_voice_web_manifest.json",
    "third_party_notices",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inventory(path: Path):
    if not path.exists() and not path.is_symlink():
        return None

    if path.is_symlink():
        return {
            ".": {
                "kind": "symlink",
                "target": os.readlink(path),
                "mode": path.lstat().st_mode & 0o7777,
            }
        }

    if path.is_file():
        return {
            ".": {
                "kind": "file",
                "sha256": sha256(path),
                "size": path.stat().st_size,
                "mode": path.stat().st_mode & 0o7777,
            }
        }

    result = {
        ".": {
            "kind": "directory",
            "mode": path.stat().st_mode & 0o7777,
        }
    }

    for current, directories, files in os.walk(path, followlinks=False):
        current_path = Path(current)

        for name in list(directories):
            item = current_path / name
            relative = item.relative_to(path).as_posix()

            if item.is_symlink():
                result[relative] = {
                    "kind": "symlink",
                    "target": os.readlink(item),
                    "mode": item.lstat().st_mode & 0o7777,
                }
                directories.remove(name)
            else:
                result[relative] = {
                    "kind": "directory",
                    "mode": item.stat().st_mode & 0o7777,
                }

        for name in files:
            item = current_path / name
            relative = item.relative_to(path).as_posix()

            if item.is_symlink():
                result[relative] = {
                    "kind": "symlink",
                    "target": os.readlink(item),
                    "mode": item.lstat().st_mode & 0o7777,
                }
            else:
                result[relative] = {
                    "kind": "file",
                    "sha256": sha256(item),
                    "size": item.stat().st_size,
                    "mode": item.stat().st_mode & 0o7777,
                }

    return result


def normalize_old_snapshot(raw):
    """Normalize legacy JSON-serialized inventory records recursively."""
    if not isinstance(raw, dict):
        raise RuntimeError(
            "Pre-promotion target inventory must be a JSON object."
        )

    def normalize_value(value, location):
        if value is None:
            return None

        if isinstance(value, dict):
            return {
                key: normalize_value(item, f"{location}/{key}")
                for key, item in value.items()
            }

        if isinstance(value, list):
            if value and value[0] == "file":
                if len(value) != 4:
                    raise RuntimeError(
                        f"Malformed legacy file record at {location}: {value!r}"
                    )
                _, digest, size, mode = value
                if (
                    not isinstance(digest, str)
                    or len(digest) != 64
                    or any(c not in "0123456789abcdefABCDEF" for c in digest)
                    or not isinstance(size, int)
                    or isinstance(size, bool)
                    or not isinstance(mode, int)
                    or isinstance(mode, bool)
                ):
                    raise RuntimeError(
                        f"Invalid legacy file record at {location}: {value!r}"
                    )
                return {
                    "kind": "file",
                    "sha256": digest.lower(),
                    "size": size,
                    "mode": mode,
                }

            if value and value[0] == "directory":
                if (
                    len(value) != 2
                    or not isinstance(value[1], int)
                    or isinstance(value[1], bool)
                ):
                    raise RuntimeError(
                        f"Malformed legacy directory record at "
                        f"{location}: {value!r}"
                    )
                return {"kind": "directory", "mode": value[1]}

            return [
                normalize_value(item, f"{location}[{index}]")
                for index, item in enumerate(value)
            ]

        return value

    return {
        relative: normalize_value(value, str(relative))
        for relative, value in raw.items()
    }


def non_target_inventory(root: Path):
    ignored = set(TARGETS)
    result = {}

    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)

        for name in list(directories):
            item = current_path / name
            relative = item.relative_to(root).as_posix()

            if relative.split("/", 1)[0] in ignored:
                directories.remove(name)
                continue

            if item.is_symlink():
                result[relative] = {
                    "kind": "symlink",
                    "target": os.readlink(item),
                    "mode": item.lstat().st_mode & 0o7777,
                }
                directories.remove(name)
            else:
                result[relative] = {
                    "kind": "directory",
                    "mode": item.stat().st_mode & 0o7777,
                }

        for name in files:
            item = current_path / name
            relative = item.relative_to(root).as_posix()

            if relative.split("/", 1)[0] in ignored:
                continue

            if item.is_symlink():
                result[relative] = {
                    "kind": "symlink",
                    "target": os.readlink(item),
                    "mode": item.lstat().st_mode & 0o7777,
                }
            else:
                result[relative] = {
                    "kind": "file",
                    "sha256": sha256(item),
                    "size": item.stat().st_size,
                    "mode": item.stat().st_mode & 0o7777,
                }

    return result


def compare_non_targets(root: Path, expected: dict, label: str):
    actual = non_target_inventory(root)
    if actual != expected:
        changed = [
            name
            for name in set(actual) | set(expected)
            if actual.get(name) != expected.get(name)
        ]
        raise RuntimeError(
            f"{label} non-target resource inventory differs: {changed[:20]}"
        )

    print(
        f"PASS: {label} preserves all {len(expected)} pre-existing non-target entries.",
        flush=True,
    )




def _hush_backup_resource_roots(old_root):
    """Return the archive root and explicit nested Resources directories."""
    from pathlib import Path

    root = Path(old_root)
    if not root.is_dir() or root.is_symlink():
        raise RuntimeError(
            f"Unsafe or missing previous resource archive: {root}"
        )

    roots = [root]
    for path in root.rglob("*"):
        if (
            path.is_dir()
            and not path.is_symlink()
            and path.name.casefold() == "resources"
        ):
            roots.append(path)

    unique = []
    seen = set()
    for item in roots:
        resolved = item.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(item)

    return unique


def _hush_archive_wrapper_is_clean(root, selected):
    """Reject unrelated siblings outside a nested archived Resources root."""
    root = Path(root)
    selected = Path(selected)
    cursor = selected

    while cursor != root:
        parent = cursor.parent
        if parent == cursor or root not in parent.parents and parent != root:
            raise RuntimeError(
                f"Selected archive root escaped its archive: {selected}"
            )

        siblings = [
            item.name
            for item in parent.iterdir()
            if item != cursor
        ]
        if siblings:
            raise RuntimeError(
                "Unexpected content outside selected archived Resources root "
                f"{selected}: {siblings!r}"
            )
        cursor = parent


def resolve_non_target_backup_root(old_root, expected):
    """Find exactly one complete non-target resource tree in the archive."""
    from pathlib import Path

    root = Path(old_root)
    roots = _hush_backup_resource_roots(root)

    relative_paths = []
    for relative in expected:
        item = Path(relative)
        if item.is_absolute() or ".." in item.parts:
            raise RuntimeError(
                f"Unsafe relative path in original non-target inventory: {relative!r}"
            )
        relative_paths.append(item)

    if not relative_paths:
        raise RuntimeError(
            "Original non-target inventory is unexpectedly empty."
        )

    complete = [
        candidate
        for candidate in roots
        if all((candidate / relative).exists() for relative in relative_paths)
    ]

    if len(complete) > 1:
        raise RuntimeError(
            "Ambiguous complete pre-promotion non-target resource roots: "
            + repr([str(item) for item in complete])
        )

    if len(complete) == 1:
        selected = complete[0]
        _hush_archive_wrapper_is_clean(root, selected)
        return selected

    # Search every directory for a partial copy. A partial archive must not
    # be misclassified as target-only merely because it lacks one expected file.
    directories = [root]
    directories.extend(
        path
        for path in root.rglob("*")
        if path.is_dir() and not path.is_symlink()
    )

    partial = []
    for candidate in directories:
        present = [
            str(relative)
            for relative in relative_paths
            if (candidate / relative).exists()
        ]
        if present:
            partial.append({
                "root": str(candidate),
                "present": present,
            })

    if partial:
        raise RuntimeError(
            "Prior resource archive contains a partial non-target inventory; "
            "failing closed: " + repr(partial)
        )

    return None


def verify_prior_non_target_backup(old_root, expected):
    """Verify full backup layout or a strictly target-only archive."""
    from pathlib import Path

    root = Path(old_root)
    selected = resolve_non_target_backup_root(root, expected)

    if selected is not None:
        compare_non_targets(
            selected,
            expected,
            "Full pre-promotion backup",
        )
        print(
            "PASS: archived pre-promotion non-target entries match the "
            "original inventory."
        )
        if selected != root:
            print(
                "Verified nested archived Resources root: "
                f"{selected}"
            )
        return

    allowed_targets = {
        "rdt_voice_backend",
        "rdt_voice_web",
        "rdt_voice_web_manifest.json",
        "third_party_notices",
    }

    target_only_roots = []
    unexpected_by_root = []

    for candidate in _hush_backup_resource_roots(root):
        entries = list(candidate.iterdir())
        if not entries:
            continue

        unexpected = [
            entry.name
            for entry in entries
            if entry.name not in allowed_targets
        ]

        if unexpected:
            unexpected_by_root.append({
                "root": str(candidate),
                "unexpected": sorted(unexpected),
            })
            continue

        target_only_roots.append(candidate)

    if len(target_only_roots) > 1:
        raise RuntimeError(
            "Ambiguous target-only archive roots: "
            + repr([str(item) for item in target_only_roots])
        )

    if len(target_only_roots) == 1:
        selected = target_only_roots[0]
        _hush_archive_wrapper_is_clean(root, selected)

        print(
            "PASS: previous archive has a target-only layout; "
            "all archived top-level entries belong to the known resource targets."
        )
        if selected != root:
            print(
                "Target-only archive Resources root: "
                f"{selected}"
            )
        print(
            "PASS: original non-target entries were retained in the live "
            "Tauri Resources tree and verified against the pre-promotion inventory."
        )
        return

    raise RuntimeError(
        "Previous archive is neither a complete non-target resource backup "
        "nor a valid target-only archive. Unexpected or missing layout: "
        + repr(unexpected_by_root)
    )


def test_hush_backup_layout_contract():
    """Focused regression cases for the previous resource archive layouts."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    expected = {
        "Credits.html": {},
        "benchmark/fixture.json": {},
    }

    with TemporaryDirectory(prefix="rdt-hush-backup-layout-") as temporary:
        base = Path(temporary)

        # Case 1: the old Resources tree is the archive root.
        exact = base / "exact-root"
        (exact / "benchmark").mkdir(parents=True)
        (exact / "Credits.html").write_text("credits", encoding="utf-8")
        (exact / "benchmark/fixture.json").write_text("{}", encoding="utf-8")
        assert resolve_non_target_backup_root(exact, expected) == exact
        print("PASS: exact-root full backup layout.")

        # Case 2: a full Resources tree is nested inside the archive.
        nested = base / "nested-backup"
        nested_resources = nested / "Resources"
        (nested_resources / "benchmark").mkdir(parents=True)
        (nested_resources / "Credits.html").write_text("credits", encoding="utf-8")
        (nested_resources / "benchmark/fixture.json").write_text("{}", encoding="utf-8")
        assert resolve_non_target_backup_root(nested, expected) == nested_resources
        print("PASS: nested Resources full backup layout.")

        # Case 3: the archive contains only known displaced resource targets.
        target_only = base / "target-only"
        target_only.mkdir()
        (target_only / "rdt_voice_web_manifest.json").write_text(
            "previous manifest", encoding="utf-8"
        )
        verify_prior_non_target_backup(target_only, expected)
        print("PASS: target-only archive layout.")

        # Case 4: a partial non-target archive is rejected.
        partial = base / "partial"
        partial.mkdir()
        (partial / "Credits.html").write_text("credits", encoding="utf-8")
        try:
            resolve_non_target_backup_root(partial, expected)
        except RuntimeError as error:
            assert "partial non-target inventory" in str(error)
        else:
            raise AssertionError("Partial archive was not rejected.")
        print("PASS: partial archive rejected.")

        # Case 5: unknown content in a target-only archive is rejected.
        unexpected = base / "unexpected-target-archive"
        unexpected.mkdir()
        (unexpected / "rdt_voice_web_manifest.json").write_text(
            "previous manifest", encoding="utf-8"
        )
        (unexpected / "unrelated-owner-file.txt").write_text(
            "preserve and reject", encoding="utf-8"
        )
        try:
            verify_prior_non_target_backup(unexpected, expected)
        except RuntimeError as error:
            assert "neither a complete non-target resource backup" in str(error)
        else:
            raise AssertionError(
                "Unexpected target-backup content was not rejected."
            )
        print("PASS: unexpected target-backup content rejected.")

    print("RDT_CONNECT_HUSH_BACKUP_LAYOUT_REGRESSION=PASS")




def verify_promoted_voice_manifest(
    resources,
    candidate_resources,
    expected_sha256="c746de7a945b732f5cc45a1b556b0a277da1d09af99ab16b887f2f0d61e9121d",
    expected_size=22850,
):
    """Require both promoted and candidate Connect manifests to match the pin."""
    import hashlib
    from pathlib import Path

    live_path = Path(resources) / "rdt_voice_web_manifest.json"
    candidate_path = Path(candidate_resources) / "rdt_voice_web_manifest.json"

    for label, path in (
        ("promoted", live_path),
        ("candidate", candidate_path),
    ):
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(
                f"STOP: {label} Voice manifest is missing or is not a regular file: {path}"
            )

    live_bytes = live_path.read_bytes()
    candidate_bytes = candidate_path.read_bytes()

    live_sha = hashlib.sha256(live_bytes).hexdigest()
    candidate_sha = hashlib.sha256(candidate_bytes).hexdigest()

    if len(live_bytes) != expected_size or len(candidate_bytes) != expected_size:
        raise RuntimeError(
            "STOP: promoted Voice manifest size mismatch: "
            f"promoted={len(live_bytes)} bytes; "
            f"candidate={len(candidate_bytes)} bytes; "
            f"expected={expected_size} bytes."
        )

    if live_sha != expected_sha256 or candidate_sha != expected_sha256:
        raise RuntimeError(
            "STOP: promoted Voice manifest SHA-256 mismatch: "
            f"promoted={live_sha}; candidate={candidate_sha}; "
            f"expected={expected_sha256}."
        )

    print(
        "PASS: promoted Voice manifest matches the exact candidate SHA-256 "
        f"{expected_sha256} ({expected_size} bytes)."
    )
    return live_sha


def test_promoted_voice_manifest_sha256_contract():
    """Prove the manifest checker accepts the pin and rejects either mutation."""
    import hashlib
    from pathlib import Path
    from tempfile import TemporaryDirectory

    payload = b"RDT Connect promoted manifest contract fixture"
    digest = hashlib.sha256(payload).hexdigest()

    with TemporaryDirectory(prefix="rdt-hush-manifest-contract-") as temporary:
        root = Path(temporary)
        live = root / "live"
        candidate = root / "candidate"
        live.mkdir()
        candidate.mkdir()

        live_file = live / "rdt_voice_web_manifest.json"
        candidate_file = candidate / "rdt_voice_web_manifest.json"
        live_file.write_bytes(payload)
        candidate_file.write_bytes(payload)

        actual = verify_promoted_voice_manifest(
            live,
            candidate,
            expected_sha256=digest,
            expected_size=len(payload),
        )
        if actual != digest:
            raise RuntimeError("Manifest contract returned an unexpected digest.")
        print("PASS: matching promoted and candidate manifest accepted.")

        live_file.write_bytes(payload + b" changed")
        try:
            verify_promoted_voice_manifest(
                live,
                candidate,
                expected_sha256=digest,
                expected_size=len(payload),
            )
        except RuntimeError as error:
            if "size mismatch" not in str(error) and "SHA-256 mismatch" not in str(error):
                raise
        else:
            raise RuntimeError("Mutated promoted manifest was incorrectly accepted.")
        print("PASS: mutated promoted manifest rejected.")

        live_file.write_bytes(payload)
        candidate_file.write_bytes(payload + b" changed")
        try:
            verify_promoted_voice_manifest(
                live,
                candidate,
                expected_sha256=digest,
                expected_size=len(payload),
            )
        except RuntimeError as error:
            if "size mismatch" not in str(error) and "SHA-256 mismatch" not in str(error):
                raise
        else:
            raise RuntimeError("Mutated candidate manifest was incorrectly accepted.")
        print("PASS: mutated candidate manifest rejected.")

    print("RDT_CONNECT_HUSH_PROMOTED_MANIFEST_SHA_CONTRACT=PASS")


def main() -> int:
    if len(sys.argv) != 12:
        raise SystemExit(
            "Usage: test-hush-promoted-resources.py "
            "RESOURCE_DIR RUNTIME_TEST PROVENANCE_TOOL SOURCE PATCHER BUILD_ID "
            "CANDIDATE_RESOURCES FULL_OLD_RESOURCE_BACKUP TARGET_INVENTORY "
            "NON_TARGET_INVENTORY OVERLAY_ARCHIVE"
        )

    resources = Path(sys.argv[1]).resolve(strict=True)
    runtime_test = Path(sys.argv[2]).resolve(strict=True)
    provenance_tool = Path(sys.argv[3]).resolve(strict=True)
    source = Path(sys.argv[4]).resolve(strict=True)
    patcher = Path(sys.argv[5]).resolve(strict=True)
    build_id = sys.argv[6]
    candidate_resources = Path(sys.argv[7]).resolve(strict=True)
    old_resource_backup = Path(sys.argv[8]).resolve(strict=True)
    target_inventory_path = Path(sys.argv[9]).resolve(strict=True)
    non_target_inventory_path = Path(sys.argv[10]).resolve(strict=True)
    overlay_archive = Path(sys.argv[11]).resolve(strict=True)

    if not re.fullmatch(r"1[A-KM-Z][0-9]{2}", build_id):
        raise SystemExit(f"STOP: invalid macOS build identity: {build_id}")
    if os.environ.get("RDT_BUILD_ID") != build_id:
        raise SystemExit("STOP: RDT_BUILD_ID is missing or mismatched.")

    raw_targets = json.loads(target_inventory_path.read_text(encoding="utf-8"))
    previous_targets = normalize_old_snapshot(raw_targets)

    if set(previous_targets) != set(TARGETS):
        raise SystemExit("STOP: pre-promotion target inventory is incomplete.")

    expected_non_targets = json.loads(
        non_target_inventory_path.read_text(encoding="utf-8")
    )

    print("========== VERIFY PROMOTED TARGET TREES ==========", flush=True)
    for name in TARGETS:
        expected_candidate = inventory(candidate_resources / name)
        actual_live = inventory(resources / name)

        if expected_candidate is None or actual_live != expected_candidate:
            raise SystemExit(
                f"STOP: promoted {name} does not exactly match the qualified candidate."
            )

        previous = previous_targets[name]
        full_backup = inventory(old_resource_backup / name)
        overlay_backup = inventory(overlay_archive / name)

        if previous is None:
            if full_backup is not None or overlay_backup is not None:
                raise SystemExit(
                    f"STOP: {name} did not exist before promotion but an old target was archived."
                )
            print(
                f"PASS: {name} matches candidate; it was absent before promotion.",
                flush=True,
            )
        else:
            if full_backup != previous:
                raise SystemExit(
                    f"STOP: full pre-promotion backup of {name} differs from original."
                )
            if overlay_backup != previous:
                raise SystemExit(
                    f"STOP: preserved overlay archive of {name} differs from original."
                )
            print(
                f"PASS: {name} matches candidate; previous copy is preserved in both backups.",
                flush=True,
            )

    print("========== VERIFY ORIGINAL NON-TARGET RESOURCES ==========", flush=True)
    compare_non_targets(resources, expected_non_targets, "Live Tauri resources")
    verify_prior_non_target_backup(old_resource_backup, expected_non_targets)

    backend_dir = resources / "rdt_voice_backend"
    backend = backend_dir / "rdt_voice_backend"
    provenance = backend_dir / "rdt_connect_backend_provenance.json"
    manifest = resources / "rdt_voice_web_manifest.json"
    web_root = resources / "rdt_voice_web"

    required = (
        backend,
        provenance,
        manifest,
        web_root / "index.html",
        web_root / "assets" / "opencc-js-1.4.2-full.js",
        web_root / "assets" / "logo.png",
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise SystemExit("STOP: promoted resource files missing:\n" + "\n".join(missing))

    if sha256(backend) != EXPECTED_BACKEND_SHA:
        raise SystemExit("STOP: promoted backend executable SHA-256 mismatch.")
    verify_promoted_voice_manifest(resources, candidate_resources)

    print(f"PASS: promoted build identity {build_id}", flush=True)
    print(f"PASS: promoted backend SHA-256 {EXPECTED_BACKEND_SHA}", flush=True)
    print(f"PASS: promoted Voice manifest SHA-256 {EXPECTED_MANIFEST_SHA}", flush=True)

    provenance_env = os.environ.copy()
    provenance_env["RDT_BUILD_ID"] = build_id

    print("========== VERIFY PROMOTED BACKEND PROVENANCE ==========", flush=True)
    result = subprocess.run(
        [
            sys.executable,
            str(provenance_tool),
            "verify",
            "--resource-dir",
            str(backend_dir),
            "--source",
            str(source),
            "--patcher",
            str(patcher),
        ],
        env=provenance_env,
        check=False,
    )
    if result.returncode:
        raise SystemExit(
            f"STOP: promoted backend provenance verification exited {result.returncode}."
        )

    print("========== VERIFY PROMOTED FROZEN BACKEND HEALTH ==========", flush=True)
    result = subprocess.run(
        [sys.executable, str(runtime_test), str(backend)],
        check=False,
    )
    if result.returncode:
        raise SystemExit(
            f"STOP: promoted frozen runtime test exited {result.returncode}."
        )

    print("RDT_CONNECT_HUSH_PROMOTED_RESOURCES=PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
