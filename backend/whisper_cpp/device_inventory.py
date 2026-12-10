"""Linux PCI display-device inventory used to verify physical GPU identity.

The worker reports PCI BDFs through its DEVICE/READY protocol. This module
independently inventories Linux sysfs so discovery can reconcile those runtime
identities with physical PCI devices instead of trusting an enumeration index.
It deliberately does not invoke lspci, nvidia-smi, or a vendor-specific CLI.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re


_PCI_BDF = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$")
_HEX4 = re.compile(r"^(?:0x)?([0-9a-fA-F]{4})$")
_HEX6 = re.compile(r"^(?:0x)?([0-9a-fA-F]{6})$")
_NVIDIA_KERNEL_VERSION = re.compile(
    r"Kernel Module\s+([0-9]+(?:\.[0-9]+){1,3})", re.IGNORECASE
)


@dataclass(frozen=True)
class LinuxPciGpu:
    """One PCI display-class device with a stable bus/device/function identity."""

    pci_bdf: str
    vendor_id: str
    device_id: str
    class_code: str
    driver: str | None
    driver_version: str | None


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii", errors="strict").strip()
    except (OSError, UnicodeError):
        return None


def _normalize_hex(value: str | None, pattern: re.Pattern[str]) -> str | None:
    if not value:
        return None
    match = pattern.fullmatch(value.strip())
    return match.group(1).lower() if match else None


def _bound_driver(device_path: Path) -> str | None:
    driver_link = device_path / "driver"
    try:
        resolved = driver_link.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    name = resolved.name.strip().lower()
    return name or None


def _nvidia_driver_version(proc_root: Path) -> str | None:
    version_text = _read_text(proc_root / "version")
    if not version_text:
        return None
    match = _NVIDIA_KERNEL_VERSION.search(version_text)
    return match.group(1) if match else None


def discover_linux_pci_gpus(
    *,
    sysfs_root: str | Path = "/sys/bus/pci/devices",
    nvidia_proc_root: str | Path = "/proc/driver/nvidia",
) -> list[LinuxPciGpu]:
    """Return PCI display-class devices, sorted by stable BDF.

    All display-class vendors are included because the shared discovery layer
    also reconciles Vulkan devices. NVIDIA driver metadata is attached only to
    a device actually bound to the ``nvidia`` kernel driver. Devices without a
    bound driver remain in the inventory but cannot be treated as usable CUDA
    candidates by the worker/runtime checks.

    The roots are injectable so unit tests can exercise sysfs parsing on macOS
    and Windows development hosts without requiring physical Linux hardware.
    """
    root = Path(sysfs_root)
    proc_root = Path(nvidia_proc_root)
    try:
        entries = sorted(root.iterdir(), key=lambda item: item.name.lower())
    except OSError:
        return []

    nvidia_version: str | None = None
    inventory: list[LinuxPciGpu] = []

    for device_path in entries:
        bdf = device_path.name.lower()
        if not _PCI_BDF.fullmatch(bdf):
            continue

        vendor = _normalize_hex(_read_text(device_path / "vendor"), _HEX4)
        device = _normalize_hex(_read_text(device_path / "device"), _HEX4)
        class_code = _normalize_hex(_read_text(device_path / "class"), _HEX6)
        if vendor is None or device is None or class_code is None:
            continue
        # PCI base class 0x03 covers VGA, 3D, and other display controllers.
        if not class_code.startswith("03"):
            continue

        driver = _bound_driver(device_path)
        driver_version = None
        if vendor == "10de" and driver == "nvidia":
            if nvidia_version is None:
                nvidia_version = _nvidia_driver_version(proc_root)
            driver_version = nvidia_version

        inventory.append(LinuxPciGpu(
            pci_bdf=bdf,
            vendor_id=vendor,
            device_id=device,
            class_code=class_code,
            driver=driver,
            driver_version=driver_version,
        ))

    return inventory
