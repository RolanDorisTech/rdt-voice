import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
HELPER_PATH = ROOT / ".github/scripts/repair-packaged-linux-ffmpeg-symlinks.py"
SPEC = importlib.util.spec_from_file_location("rdt_ffmpeg_symlink_repair", HELPER_PATH)
REPAIR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REPAIR)


ALIASES = {
    "libavcodec.so": "libavcodec.so.63.24.100",
    "libavcodec.so.63": "libavcodec.so.63.24.100",
    "libavdevice.so": "libavdevice.so.63.5.100",
    "libavdevice.so.63": "libavdevice.so.63.5.100",
    "libavfilter.so": "libavfilter.so.12.8.100",
    "libavfilter.so.12": "libavfilter.so.12.8.100",
    "libavformat.so": "libavformat.so.63.5.100",
    "libavformat.so.63": "libavformat.so.63.5.100",
}


def make_fixture(tmp_path, already_linked=()):
    package_root = tmp_path / "package-root"
    backend = package_root / "usr/lib/RDT Connect/rdt_voice_backend"
    lib = backend / "ffmpeg/lib"
    debian = package_root / "DEBIAN"
    lib.mkdir(parents=True)
    debian.mkdir()

    target_bytes = {}
    manifest_files = {}
    for alias, target_name in ALIASES.items():
        payload = (target_name + "\nverified FFmpeg runtime target\n").encode()
        target_bytes[target_name] = payload

    for target_name, payload in target_bytes.items():
        target_path = lib / target_name
        target_path.write_bytes(payload)
        manifest_files[f"ffmpeg/lib/{target_name}"] = {
            "type": "file",
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }

    for alias, target_name in ALIASES.items():
        alias_path = lib / alias
        if alias in already_linked:
            alias_path.symlink_to(target_name)
        else:
            alias_path.write_bytes(target_bytes[target_name])
        manifest_files[f"ffmpeg/lib/{alias}"] = {
            "type": "symlink",
            "link_target": target_name,
            "resolved_path": f"lib/{target_name}",
            "resolved_size_bytes": len(target_bytes[target_name]),
            "resolved_sha256": hashlib.sha256(target_bytes[target_name]).hexdigest(),
        }

    manifest = {
        "schema": "rdt-linux-backend-bundle-v2",
        "ffmpeg": {
            "version": "9.1",
            "files": manifest_files,
        },
    }
    (backend / "rdt-linux-backend-bundle.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )

    records = []
    backend_relative = backend.relative_to(package_root)
    for alias in ALIASES:
        alias_path = lib / alias
        digest = hashlib.md5(alias_path.read_bytes(), usedforsecurity=False).hexdigest()
        relative = (backend_relative / "ffmpeg/lib" / alias).as_posix()
        records.append(f"{digest}  {relative}")
    (debian / "md5sums").write_text("\n".join(records) + "\n", encoding="utf-8")

    return package_root, backend, lib


def test_repair_restores_every_manifest_symlink_and_checks_debian_md5sums(tmp_path):
    package_root, backend, lib = make_fixture(tmp_path)

    repaired = REPAIR.repair_symlinks(backend)
    assert repaired == len(ALIASES)
    assert REPAIR.verify_symlinks(backend) == len(ALIASES)
    assert REPAIR.verify_deb_md5sums(backend, package_root) == len(ALIASES)

    for alias, target in ALIASES.items():
        path = lib / alias
        assert path.is_symlink()
        assert path.readlink().as_posix() == target


def test_repair_is_idempotent_and_preserves_existing_correct_links(tmp_path):
    _, backend, _ = make_fixture(tmp_path, already_linked={"libavcodec.so"})
    assert REPAIR.repair_symlinks(backend) == len(ALIASES) - 1
    assert REPAIR.repair_symlinks(backend) == 0
    assert REPAIR.verify_symlinks(backend) == len(ALIASES)


def test_repair_refuses_flattened_alias_with_different_bytes(tmp_path):
    _, backend, lib = make_fixture(tmp_path)
    (lib / "libavfilter.so").write_bytes(b"not the verified target")
    with pytest.raises(REPAIR.RepairError, match="different bytes"):
        REPAIR.repair_symlinks(backend)


def test_repair_refuses_missing_alias(tmp_path):
    _, backend, lib = make_fixture(tmp_path)
    (lib / "libavformat.so.63").unlink()
    with pytest.raises(REPAIR.RepairError, match="missing"):
        REPAIR.repair_symlinks(backend)


def test_repair_refuses_wrong_existing_symlink_target(tmp_path):
    _, backend, lib = make_fixture(tmp_path, already_linked={"libavfilter.so"})
    (lib / "libavfilter.so").unlink()
    (lib / "libavfilter.so").symlink_to("libavcodec.so.63.24.100")
    with pytest.raises(REPAIR.RepairError, match="unexpected existing"):
        REPAIR.repair_symlinks(backend)


def test_manifest_cannot_direct_a_link_outside_private_ffmpeg_root(tmp_path):
    _, backend, _ = make_fixture(tmp_path)
    manifest_path = backend / "rdt-linux-backend-bundle.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["ffmpeg"]["files"]["ffmpeg/lib/libavfilter.so"]["link_target"] = "../../../../outside"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(REPAIR.RepairError, match="broken or unsafe"):
        REPAIR.repair_symlinks(backend)


def test_appimage_listing_requires_every_manifest_symlink(tmp_path):
    _, backend, _ = make_fixture(tmp_path)
    REPAIR.repair_symlinks(backend)
    lines = [
        f"squashfs-root/usr/lib/RDT Connect/rdt_voice_backend/ffmpeg/lib/{alias} -> {target}"
        for alias, target in ALIASES.items()
    ]
    listing = tmp_path / "appimage-files.txt"
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert REPAIR.verify_appimage_listing(backend, listing) == len(ALIASES)

    listing.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(REPAIR.RepairError, match="missing or flattened"):
        REPAIR.verify_appimage_listing(backend, listing)
