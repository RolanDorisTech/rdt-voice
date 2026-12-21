import importlib.util
import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rdt_connect/scripts/native_backend_bundle_artifact.py"
SPEC = importlib.util.spec_from_file_location(
    "native_backend_bundle_archive_under_test", SCRIPT
)
assert SPEC is not None and SPEC.loader is not None
BUNDLE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = BUNDLE
SPEC.loader.exec_module(BUNDLE)


def test_windows_bundle_uses_stored_entries_and_preserves_exact_bytes(tmp_path):
    roots = [
        "rdt_connect/src-tauri/resources/rdt_voice_backend",
        "rdt_connect/src-tauri/resources/windows-third-party-notices",
        "rdt_connect/src-tauri/resources/windows_installation_guide",
    ]
    payload = bytes(range(256)) * 1024

    for relative in roots:
        folder = tmp_path / relative
        folder.mkdir(parents=True)
        (folder / "payload.bin").write_bytes(payload)

    archive_path = tmp_path / "native-backend-bundle.zip"
    BUNDLE._archive_bundle(tmp_path, roots, archive_path, "windows")

    with zipfile.ZipFile(archive_path, "r") as archive:
        files = [item for item in archive.infolist() if not item.is_dir()]
        assert len(files) == len(roots)
        assert all(
            item.compress_type == zipfile.ZIP_STORED for item in files
        )
        assert all(
            archive.read(item.filename) == payload for item in files
        )

    members = BUNDLE._archive_members_safe(
        archive_path, "windows", roots
    )
    assert len(members) == len(roots) * 2
