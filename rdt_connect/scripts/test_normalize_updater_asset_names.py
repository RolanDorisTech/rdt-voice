import hashlib
import importlib.util
from pathlib import Path

import pytest


HELPER = Path(__file__).with_name("normalize_updater_asset_names.py")
SPEC = importlib.util.spec_from_file_location(
    "normalize_updater_asset_names",
    HELPER,
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


@pytest.mark.parametrize(
    ("platform", "old_name", "new_name"),
    [
        (
            "windows",
            "RDT Connect_0.2.0-dev.12.2A08_arm64-setup.exe",
            "RDT.Connect_0.2.0-dev.12.2A08_arm64-setup.exe",
        ),
        (
            "windows",
            "RDT Connect_0.2.0-dev.12.3A04_x64-setup.exe",
            "RDT.Connect_0.2.0-dev.12.3A04_x64-setup.exe",
        ),
        (
            "linux",
            "RDT Connect_0.2.0-dev.12.4L002_aarch64.AppImage",
            "RDT.Connect_0.2.0-dev.12.4L002_aarch64.AppImage",
        ),
        (
            "linux",
            "RDT Connect_0.2.0-dev.12.5L002_amd64.AppImage",
            "RDT.Connect_0.2.0-dev.12.5L002_amd64.AppImage",
        ),
    ],
)
def test_renames_payload_and_existing_companions_without_changing_bytes(
    tmp_path,
    platform,
    old_name,
    new_name,
):
    payload_bytes = b"unchanged updater payload"
    signature_bytes = b"unchanged detached signature"
    checksum_bytes = b"checksum sidecar"
    signature_checksum_bytes = b"signature checksum sidecar"

    (tmp_path / old_name).write_bytes(payload_bytes)
    (tmp_path / (old_name + ".sig")).write_bytes(signature_bytes)
    (tmp_path / (old_name + ".sha256")).write_bytes(checksum_bytes)
    (tmp_path / (old_name + ".sig.sha256")).write_bytes(
        signature_checksum_bytes
    )

    previous, final = MODULE.normalize_asset_name(tmp_path, platform)

    assert previous == old_name
    assert final == new_name
    assert (tmp_path / new_name).read_bytes() == payload_bytes
    assert (tmp_path / (new_name + ".sig")).read_bytes() == signature_bytes
    assert (tmp_path / (new_name + ".sha256")).read_bytes() == checksum_bytes
    assert (tmp_path / (new_name + ".sig.sha256")).read_bytes() == (
        signature_checksum_bytes
    )
    assert not (tmp_path / old_name).exists()


@pytest.mark.parametrize(
    ("platform", "name"),
    [
        ("windows", "RDT.Connect_0.2.0-dev.12.2A08_arm64-setup.exe"),
        ("linux", "RDT.Connect_0.2.0-dev.12.5L002_amd64.AppImage"),
    ],
)
def test_final_name_is_idempotent(tmp_path, platform, name):
    payload = tmp_path / name
    payload.write_bytes(b"payload")

    assert MODULE.normalize_asset_name(tmp_path, platform) == (name, name)
    assert payload.read_bytes() == b"payload"


def test_collision_fails_without_moving_original_files(tmp_path):
    old_name = "RDT Connect_0.2.0-dev.12.3A04_x64-setup.exe"
    new_name = "RDT.Connect_0.2.0-dev.12.3A04_x64-setup.exe"
    old_payload = tmp_path / old_name
    new_payload = tmp_path / new_name
    old_payload.write_bytes(b"old source")
    new_payload.write_bytes(b"existing destination")

    with pytest.raises(ValueError, match="overwrite existing asset"):
        MODULE.normalize_asset_name(tmp_path, "windows")

    assert old_payload.read_bytes() == b"old source"
    assert new_payload.read_bytes() == b"existing destination"


def test_unknown_product_prefix_fails_closed(tmp_path):
    payload = tmp_path / "Unexpected_0.2.0-dev.12.5L002_amd64.AppImage"
    payload.write_bytes(b"payload")

    with pytest.raises(ValueError, match="unexpected updater payload basename"):
        MODULE.normalize_asset_name(tmp_path, "linux")


def test_multiple_payloads_fail_closed(tmp_path):
    (tmp_path / "RDT Connect_one-setup.exe").write_bytes(b"one")
    (tmp_path / "RDT Connect_two-setup.exe").write_bytes(b"two")

    with pytest.raises(ValueError, match="expected exactly one"):
        MODULE.normalize_asset_name(tmp_path, "windows")
