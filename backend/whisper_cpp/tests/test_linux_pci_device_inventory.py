from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from backend.whisper_cpp.device_inventory import discover_linux_pci_gpus
from backend.whisper_cpp.hardware.discovery import discover_hardware_candidates


@unittest.skipUnless(os.name == "posix", "Linux sysfs fixtures require POSIX paths")
class LinuxPciDeviceInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sysfs = self.root / "sys" / "bus" / "pci" / "devices"
        self.sysfs.mkdir(parents=True)
        self.proc = self.root / "proc" / "driver" / "nvidia"
        self.proc.mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def add_device(
        self,
        bdf: str,
        *,
        vendor: str = "0x10de",
        device: str = "0x2684",
        class_code: str = "0x030000",
    ) -> Path:
        path = self.sysfs / bdf
        path.mkdir()
        (path / "vendor").write_text(vendor, encoding="ascii")
        (path / "device").write_text(device, encoding="ascii")
        (path / "class").write_text(class_code, encoding="ascii")
        return path

    def test_discovers_display_devices_and_normalizes_stable_pci_identity(self):
        self.add_device("0000:02:00.0", vendor="0x1002", device="0x744c")
        self.add_device("0000:01:00.0")
        self.add_device("0000:00:1f.0", class_code="0x060100")

        drivers = {"0000:01:00.0": "nvidia", "0000:02:00.0": "amdgpu"}
        with patch(
            "backend.whisper_cpp.device_inventory._bound_driver",
            side_effect=lambda path: drivers.get(path.name),
        ):
            devices = discover_linux_pci_gpus(
                sysfs_root=self.sysfs,
                nvidia_proc_root=self.proc,
            )

        self.assertEqual(
            [item.pci_bdf for item in devices],
            ["0000:01:00.0", "0000:02:00.0"],
        )
        nvidia, amd = devices
        self.assertEqual((nvidia.vendor_id, nvidia.device_id), ("10de", "2684"))
        self.assertEqual(nvidia.driver, "nvidia")
        self.assertEqual((amd.vendor_id, amd.device_id), ("1002", "744c"))
        self.assertEqual(amd.driver, "amdgpu")

    def test_attaches_nvidia_kernel_driver_version_only_to_bound_nvidia_device(self):
        self.add_device("0000:01:00.0")
        self.add_device("0000:02:00.0", vendor="0x1002", device="0x744c")
        (self.proc / "version").write_text(
            "NVRM version: NVIDIA UNIX x86_64 Kernel Module  580.95.05  Release Build\n",
            encoding="ascii",
        )

        drivers = {"0000:01:00.0": "nvidia", "0000:02:00.0": "amdgpu"}
        with patch(
            "backend.whisper_cpp.device_inventory._bound_driver",
            side_effect=lambda path: drivers.get(path.name),
        ):
            devices = discover_linux_pci_gpus(
                sysfs_root=self.sysfs,
                nvidia_proc_root=self.proc,
            )

        self.assertEqual(devices[0].driver_version, "580.95.05")
        self.assertIsNone(devices[1].driver_version)

    def test_includes_unbound_display_device_but_does_not_invent_driver(self):
        self.add_device("0000:03:00.0")

        devices = discover_linux_pci_gpus(
            sysfs_root=self.sysfs,
            nvidia_proc_root=self.proc,
        )

        self.assertEqual(len(devices), 1)
        self.assertIsNone(devices[0].driver)
        self.assertIsNone(devices[0].driver_version)

    def test_ignores_malformed_or_incomplete_sysfs_entries(self):
        self.add_device("not-a-bdf")
        malformed = self.sysfs / "0000:04:00.0"
        malformed.mkdir()
        (malformed / "vendor").write_text("not-hex", encoding="ascii")
        (malformed / "device").write_text("0x1234", encoding="ascii")
        (malformed / "class").write_text("0x030000", encoding="ascii")
        self.add_device("0000:05:00.0", class_code="0x020000")

        devices = discover_linux_pci_gpus(
            sysfs_root=self.sysfs,
            nvidia_proc_root=self.proc,
        )

        self.assertEqual(devices, [])

    def test_missing_sysfs_root_returns_empty_inventory(self):
        devices = discover_linux_pci_gpus(
            sysfs_root=self.root / "missing",
            nvidia_proc_root=self.proc,
        )
        self.assertEqual(devices, [])

    def test_cuda_candidate_is_reconciled_with_inventory_by_pci_bdf(self):
        self.add_device("0000:01:00.0")
        with patch(
            "backend.whisper_cpp.device_inventory._bound_driver",
            return_value="nvidia",
        ):
            inventory = discover_linux_pci_gpus(
                sysfs_root=self.sysfs,
                nvidia_proc_root=self.proc,
            )
        worker = self.root / "rdt_whisper_worker_cuda"
        worker.write_bytes(b"test executable placeholder")
        device_line = (
            "DEVICE\t2\tcuda\t0\tNVIDIA T4\tpci-bdf\t"
            "0000:01:00.0\t17179869184\n"
        )
        completed = subprocess.CompletedProcess(
            args=[str(worker), "--list-devices"],
            returncode=0,
            stdout=device_line,
            stderr="",
        )

        with (
            patch(
                "backend.whisper_cpp.device_inventory.discover_linux_pci_gpus",
                return_value=inventory,
            ),
            patch(
                "backend.whisper_cpp.hardware.discovery.os.access",
                return_value=True,
            ),
            patch(
                "backend.whisper_cpp.hardware.discovery.subprocess.run",
                return_value=completed,
            ),
        ):
            candidates = discover_hardware_candidates(
                worker_paths=[worker],
                platform_name="linux",
            )

        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["provider"], "cuda")
        self.assertEqual(candidate["identity_kind"], "pci-bdf")
        self.assertEqual(candidate["identity_value"], "0000:01:00.0")
        self.assertEqual(candidate["runtime_selector_kind"], "cuda-ordinal")
        self.assertEqual(candidate["runtime_selector"], "0")
        self.assertTrue(candidate["fallback_usable"])
        self.assertEqual(candidate["driver"], "nvidia")


    def test_vulkan_discovery_reconciles_intel_and_amd_as_distinct_pci_candidates(self):
        # These are vendor-ID fixtures, not assertions about retail device IDs.
        self.add_device(
            "0000:03:00.0", vendor="0x8086", device="0x0001"
        )
        self.add_device(
            "0000:04:00.0", vendor="0x1002", device="0x0002"
        )
        drivers = {
            "0000:03:00.0": "xe",
            "0000:04:00.0": "amdgpu",
        }
        with patch(
            "backend.whisper_cpp.device_inventory._bound_driver",
            side_effect=lambda device_path: drivers.get(device_path.name),
        ):
            inventory = discover_linux_pci_gpus(
                sysfs_root=self.sysfs,
                nvidia_proc_root=self.proc,
            )

        worker = self.root / "rdt_whisper_worker_vulkan"
        worker.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' "
            "'DEVICE\t3\tvulkan\t0\tIntel Arc B-series fixture\tpci-bdf\t0000:03:00.0\t8589934592\tdiscrete' "
            "'DEVICE\t3\tvulkan\t1\tAMD Radeon fixture\tpci-bdf\t0000:04:00.0\t17179869184\tdiscrete'\n",
            encoding="utf-8",
        )
        worker.chmod(0o755)

        with patch(
            "backend.whisper_cpp.device_inventory.discover_linux_pci_gpus",
            return_value=inventory,
        ):
            candidates = discover_hardware_candidates(
                worker_paths=[worker],
                platform_name="linux",
            )

        self.assertEqual(len(candidates), 2)
        by_vendor = {item["vendor_id"]: item for item in candidates}
        self.assertEqual(set(by_vendor), {"8086", "1002"})

        intel = by_vendor["8086"]
        self.assertEqual(intel["provider"], "vulkan")
        self.assertEqual(intel["identity_kind"], "pci-bdf")
        self.assertEqual(intel["identity_value"], "0000:03:00.0")
        self.assertEqual(intel["runtime_selector_kind"], "vulkan-ordinal")
        self.assertEqual(intel["runtime_selector"], "0")
        self.assertEqual(intel["hardware_class"], "pci:8086:0001")
        self.assertEqual(intel["device_type"], "discrete")
        self.assertEqual(intel["driver"], "xe")
        self.assertTrue(intel["fallback_usable"])

        amd = by_vendor["1002"]
        self.assertEqual(amd["provider"], "vulkan")
        self.assertEqual(amd["identity_kind"], "pci-bdf")
        self.assertEqual(amd["identity_value"], "0000:04:00.0")
        self.assertEqual(amd["runtime_selector_kind"], "vulkan-ordinal")
        self.assertEqual(amd["runtime_selector"], "1")
        self.assertEqual(amd["device_type"], "discrete")
        self.assertEqual(amd["hardware_class"], "pci:1002:0002")
        self.assertEqual(amd["driver"], "amdgpu")
        self.assertTrue(amd["fallback_usable"])


if __name__ == "__main__":
    unittest.main()
