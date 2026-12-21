import hashlib
import importlib.util
from pathlib import Path

import pytest


HELPER = Path(__file__).with_name("normalize_updater_checksum_sidecars.py")
SPEC = importlib.util.spec_from_file_location(
    "normalize_updater_checksum_sidecars",
    HELPER,
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_sidecar(path: Path, payload: bytes, recorded_name: str) -> None:
    path.write_text(
        f"{digest(payload)}  {recorded_name}\n",
        encoding="ascii",
    )


def test_canonicalizes_payload_and_signature_sidecar_names(tmp_path):
    payload = b"verified AppImage bytes"
    signature = b"verified detached signature bytes"
    payload_path = tmp_path / "RDT.Connect_5L002.AppImage"
    signature_path = tmp_path / (payload_path.name + ".sig")
    payload_path.write_bytes(payload)
    signature_path.write_bytes(signature)

    payload_sidecar = tmp_path / (payload_path.name + ".sha256")
    signature_sidecar = tmp_path / (signature_path.name + ".sha256")
    write_sidecar(
        payload_sidecar,
        payload,
        "/runner/work/old-name/RDT Connect_5L002.AppImage",
    )
    write_sidecar(
        signature_sidecar,
        signature,
        "RDT Connect_5L002.AppImage.sig",
    )

    checked, changed = MODULE.normalize_sidecars(tmp_path)

    assert (checked, changed) == (2, 2)
    assert payload_sidecar.read_text("ascii") == (
        f"{digest(payload)}  {payload_path.name}\n"
    )
    assert signature_sidecar.read_text("ascii") == (
        f"{digest(signature)}  {signature_path.name}\n"
    )
    assert payload_path.read_bytes() == payload
    assert signature_path.read_bytes() == signature


def test_correct_sidecars_are_idempotent(tmp_path):
    payload = b"payload"
    path = tmp_path / "asset.exe"
    path.write_bytes(payload)
    sidecar = tmp_path / "asset.exe.sha256"
    write_sidecar(sidecar, payload, path.name)
    original = sidecar.read_bytes()

    assert MODULE.normalize_sidecars(tmp_path) == (1, 0)
    assert sidecar.read_bytes() == original


def test_digest_mismatch_fails_before_any_sidecar_is_modified(tmp_path):
    good_payload = b"good"
    bad_payload = b"changed after checksum"
    good_path = tmp_path / "good.AppImage"
    bad_path = tmp_path / "bad.AppImage"
    good_path.write_bytes(good_payload)
    bad_path.write_bytes(bad_payload)

    good_sidecar = tmp_path / "good.AppImage.sha256"
    bad_sidecar = tmp_path / "bad.AppImage.sha256"
    write_sidecar(good_sidecar, good_payload, "/old/path/good.AppImage")
    write_sidecar(bad_sidecar, b"previous bytes", "/old/path/bad.AppImage")
    before = {
        good_sidecar: good_sidecar.read_bytes(),
        bad_sidecar: bad_sidecar.read_bytes(),
    }

    with pytest.raises(ValueError, match="digest mismatch"):
        MODULE.normalize_sidecars(tmp_path)

    assert all(path.read_bytes() == content for path, content in before.items())


def test_malformed_sidecar_fails_closed(tmp_path):
    payload = tmp_path / "asset.exe"
    payload.write_bytes(b"payload")
    sidecar = tmp_path / "asset.exe.sha256"
    sidecar.write_text("not-a-checksum\n", encoding="ascii")

    with pytest.raises(ValueError, match="malformed"):
        MODULE.normalize_sidecars(tmp_path)

    assert sidecar.read_text("ascii") == "not-a-checksum\n"


def test_missing_payload_fails_closed(tmp_path):
    sidecar = tmp_path / "missing.exe.sha256"
    sidecar.write_text(("0" * 64) + "  missing.exe\n", encoding="ascii")

    with pytest.raises(ValueError, match="missing or symlinked"):
        MODULE.normalize_sidecars(tmp_path)


def test_empty_directory_fails_closed(tmp_path):
    with pytest.raises(ValueError, match="no SHA-256 sidecars"):
        MODULE.normalize_sidecars(tmp_path)
