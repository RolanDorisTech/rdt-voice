from types import SimpleNamespace
from unittest.mock import patch

from backend.whisper_cpp.device_inventory import LinuxPciGpu
from backend.whisper_cpp.hardware.discovery import (
    _hardware_class_key,
    _normalize_pci_id,
    _pci_identity_fields,
    discover_hardware_candidates,
)
from backend.whisper_cpp.hardware.benchmark import _benchmark_cohort_key
from backend.whisper_cpp.windows_device_inventory import _record_from_dxgi


def test_pci_id_normalization_is_vendor_neutral():
    assert _normalize_pci_id("0x8086") == "8086"
    assert _normalize_pci_id("1002") == "1002"
    assert _normalize_pci_id(0x10DE) == "10de"
    assert _normalize_pci_id("1") == "0001"
    assert _normalize_pci_id(None) is None
    assert _normalize_pci_id(True) is None
    assert _normalize_pci_id("not-a-pci-id") is None

    assert _hardware_class_key("0x8086", "0x56a0") == "pci:8086:56a0"
    assert _hardware_class_key("1002", "744c") == "pci:1002:744c"
    assert _hardware_class_key("1234", "5678") == "pci:1234:5678"


def test_vendor_metadata_names_known_vendors_without_rejecting_others():
    assert _pci_identity_fields("8086", "56a0") == {
        "vendor_id": "8086",
        "device_id": "56a0",
        "vendor_name": "Intel",
        "hardware_class": "pci:8086:56a0",
    }
    assert _pci_identity_fields("1002", "744c") == {
        "vendor_id": "1002",
        "device_id": "744c",
        "vendor_name": "AMD",
        "hardware_class": "pci:1002:744c",
    }
    other = _pci_identity_fields("1234", "5678")
    assert other["vendor_id"] == "1234"
    assert other["vendor_name"] == "Other PCI vendor 0x1234"
    assert other["hardware_class"] == "pci:1234:5678"


def test_linux_vulkan_discovery_keeps_intel_amd_and_other_pci_vendors(tmp_path):
    worker = tmp_path / "rdt_whisper_worker_vulkan"
    worker.write_text("test worker placeholder", encoding="utf-8")
    worker.chmod(0o755)

    inventory = [
        LinuxPciGpu(
            pci_bdf="0000:03:00.0",
            vendor_id="8086",
            device_id="56a0",
            class_code="030000",
            driver="i915",
            driver_version="test-intel-driver",
        ),
        LinuxPciGpu(
            pci_bdf="0000:04:00.0",
            vendor_id="1002",
            device_id="744c",
            class_code="030000",
            driver="amdgpu",
            driver_version="test-amd-driver",
        ),
        LinuxPciGpu(
            pci_bdf="0000:05:00.0",
            vendor_id="1234",
            device_id="5678",
            class_code="030000",
            driver="test-driver",
            driver_version="test-other-driver",
        ),
    ]

    device_list = "\n".join((
        "DEVICE\t3\tvulkan\t0\tIntel GPU\tpci-bdf\t0000:03:00.0\t0\tdiscrete",
        "DEVICE\t3\tvulkan\t1\tAMD GPU\tpci-bdf\t0000:04:00.0\t0\tdiscrete",
        "DEVICE\t3\tvulkan\t2\tOther GPU\tpci-bdf\t0000:05:00.0\t0\tdiscrete",
    )) + "\n"

    fake_result = SimpleNamespace(
        returncode=0,
        stdout=device_list,
        stderr="",
    )
    with patch(
        "backend.whisper_cpp.hardware.discovery.subprocess.run",
        return_value=fake_result,
    ):
        candidates = discover_hardware_candidates(
            [worker],
            platform_name="linux",
            linux_inventory=inventory,
        )

    assert len(candidates) == 3
    by_vendor = {item["vendor_id"]: item for item in candidates}
    assert set(by_vendor) == {"8086", "1002", "1234"}

    expected = {
        "8086": ("Intel", "pci:8086:56a0", "0000:03:00.0"),
        "1002": ("AMD", "pci:1002:744c", "0000:04:00.0"),
        "1234": ("Other PCI vendor 0x1234", "pci:1234:5678", "0000:05:00.0"),
    }
    context = {
        "os": "linux",
        "architecture": "x86_64",
        "runtime_fingerprint": "cross-vendor-test",
        "worker_build": "cross-vendor-test",
        "model_id": "test-model",
        "model_sha256": "a" * 64,
        "fixture_sha256": "b" * 64,
        "repetitions": 2,
        "language": "en",
        "decode_config": {},
    }

    for vendor_id, (name, hardware_class, bdf) in expected.items():
        candidate = by_vendor[vendor_id]
        assert candidate["provider"] == "vulkan"
        assert candidate["vendor_name"] == name
        assert candidate["hardware_class"] == hardware_class
        assert candidate["identity_kind"] == "pci-bdf"
        assert candidate["identity_value"] == bdf
        assert candidate["eligible"] is True
        assert candidate["fallback_usable"] is True

        candidate.update({
            "worker_sha256": "c" * 64,
            "worker_variant": "vulkan",
            "driver": "test-vulkan-driver",
            "driver_version": "1.0",
            "runtime_version": "1.3",
        })
        assert _benchmark_cohort_key(candidate, context) is not None


def test_windows_dxgi_retains_intel_and_amd_pci_vendor_ids():
    cases = (
        ("Intel adapter", 0x8086, 0x56A0, "8086", "56a0"),
        ("AMD adapter", 0x1002, 0x744C, "1002", "744c"),
        ("Other adapter", 0x1234, 0x5678, "1234", "5678"),
    )
    for index, (description, vendor, device, expected_vendor, expected_device) in enumerate(cases):
        adapter = _record_from_dxgi(
            {
                "description": description,
                "vendor_id_raw": vendor,
                "device_id_raw": device,
                "subsystem_id_raw": 0x12345678,
                "revision_raw": 1,
                "dedicated_memory_bytes": 8 * 1024 * 1024 * 1024,
                "luid_low": index + 1,
                "luid_high": 0,
            },
            f"0000:0{index + 3}:00.0",
        )
        assert adapter.vendor_id == expected_vendor
        assert adapter.device_id == expected_device
        assert adapter.pci_bdf == f"0000:0{index + 3}:00.0"
        assert adapter.hardware_signature
