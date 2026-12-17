"""Discover benchmark candidates from the packaged native worker binaries."""
from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path
from typing import Any, Iterable
import re


_PCI_VENDOR_NAMES = {
    "10de": "NVIDIA",
    "1002": "AMD",
    "8086": "Intel",
}


def _normalize_pci_id(value: Any) -> str | None:
    """Normalize a PCI vendor/device ID to four lowercase hexadecimal digits.

    Linux sysfs, DXGI and Vulkan-derived OS inventory values are kept in the
    PCI ID namespace. Unknown vendors are valid and must not be filtered.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        if not 0 <= value <= 0xFFFF:
            return None
        return f"{value:04x}"

    token = str(value).strip().lower()
    if token.startswith("0x"):
        token = token[2:]
    if not 1 <= len(token) <= 4:
        return None
    if any(character not in "0123456789abcdef" for character in token):
        return None
    return token.zfill(4)


def _hardware_class_key(vendor_id: Any, device_id: Any) -> str | None:
    vendor = _normalize_pci_id(vendor_id)
    device = _normalize_pci_id(device_id)
    if vendor is None or device is None:
        return None
    return f"pci:{vendor}:{device}"


def _pci_identity_fields(vendor_id: Any, device_id: Any) -> dict[str, Any]:
    """Return normalized, vendor-neutral PCI identity for a GPU candidate."""
    vendor = _normalize_pci_id(vendor_id)
    device = _normalize_pci_id(device_id)
    if vendor is None:
        vendor_name = "Unknown PCI vendor"
    else:
        vendor_name = _PCI_VENDOR_NAMES.get(
            vendor, f"Other PCI vendor 0x{vendor}"
        )
    return {
        "vendor_id": vendor,
        "device_id": device,
        "vendor_name": vendor_name,
        "hardware_class": _hardware_class_key(vendor, device),
    }


def _provider_from_worker(path: Path) -> str:
    name = path.name.lower()
    if "cuda" in name:
        return "cuda"
    if "vulkan" in name:
        return "vulkan"
    return "cpu"



def _parse_device_list(stdout: str, expected_provider: str) -> list[dict[str, Any]]:
    devices = []
    seen_indices = set()

    for raw in stdout.splitlines():
        if not raw.startswith("DEVICE\t"):
            continue

        parts = raw.split("\t")
        protocol = parts[1] if len(parts) > 1 else ""
        vendor_id = None
        device_id = None
        driver_id = None
        driver_version = None

        if len(parts) == 8 and protocol == "2":
            (
                _, _, provider, index_text, name, identity_kind,
                identity_value, memory_text,
            ) = parts
            device_type = "unknown"
        elif len(parts) == 9 and protocol == "3":
            (
                _, _, provider, index_text, name, identity_kind,
                identity_value, memory_text, device_type,
            ) = parts
        elif len(parts) == 13 and protocol == "4":
            (
                _, _, provider, index_text, name, identity_kind,
                identity_value, vendor_text, device_text, driver_id_text,
                driver_version_text, memory_text, device_type,
            ) = parts
            if provider != "vulkan" or expected_provider != "vulkan":
                raise ValueError("benchmark_device_list_protocol_invalid")
            if (
                not re.fullmatch(r"[0-9a-f]{4}", vendor_text)
                or not re.fullmatch(r"[0-9a-f]{4}", device_text)
                or vendor_text == "0000"
                or device_text == "0000"
            ):
                raise ValueError("benchmark_device_list_vulkan_pci_id_invalid")
            if (
                not driver_id_text.isascii()
                or not driver_id_text.isdecimal()
                or not driver_version_text.isascii()
                or not driver_version_text.isdecimal()
            ):
                raise ValueError("benchmark_device_list_vulkan_driver_invalid")
            driver_id = int(driver_id_text, 10)
            driver_version = int(driver_version_text, 10)
            if driver_id > 0xffffffff or driver_version > 0xffffffff:
                raise ValueError("benchmark_device_list_vulkan_driver_invalid")
            vendor_id = _normalize_pci_id(vendor_text)
            device_id = _normalize_pci_id(device_text)
        else:
            raise ValueError("benchmark_device_list_protocol_invalid")

        device_type = device_type.strip().lower()
        if device_type not in {"discrete", "integrated", "unknown"}:
            raise ValueError("benchmark_device_list_device_type_invalid")
        if provider != expected_provider or not name.strip():
            raise ValueError("benchmark_device_list_provider_or_name_invalid")
        if not index_text.isascii() or not index_text.isdecimal():
            raise ValueError("benchmark_device_list_index_invalid")

        index = int(index_text, 10)
        if index in seen_indices:
            raise ValueError("benchmark_device_list_duplicate_index")
        seen_indices.add(index)

        if not memory_text.isascii() or not memory_text.isdecimal():
            raise ValueError("benchmark_device_list_memory_invalid")
        memory = int(memory_text, 10)

        if protocol == "4":
            if identity_kind == "pci-bdf":
                if not re.fullmatch(
                    r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]",
                    identity_value,
                ):
                    raise ValueError("benchmark_device_list_identity_invalid")
            elif identity_kind == "vulkan-device-uuid":
                if (
                    not re.fullmatch(r"[0-9a-f]{32}", identity_value)
                    or identity_value == "0" * 32
                ):
                    raise ValueError("benchmark_device_list_vulkan_uuid_invalid")
            else:
                raise ValueError("benchmark_device_list_identity_kind_invalid")
        else:
            if identity_kind == "pci-bdf":
                if not re.fullmatch(
                    r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]",
                    identity_value,
                ):
                    raise ValueError("benchmark_device_list_identity_invalid")
            elif identity_kind == "cpu":
                if provider != "cpu" or identity_value != "host":
                    raise ValueError("benchmark_device_list_identity_invalid")
            elif identity_kind == "unavailable":
                if identity_value != "-":
                    raise ValueError(
                        "benchmark_device_list_unavailable_identity_invalid"
                    )
            else:
                raise ValueError("benchmark_device_list_identity_kind_invalid")

        devices.append({
            "provider": provider,
            "runtime_index": index,
            "device": name.strip(),
            "device_type": device_type,
            "runtime_identity_kind": identity_kind,
            "runtime_identity_value": identity_value,
            "runtime_vendor_id": vendor_id,
            "runtime_device_id": device_id,
            "runtime_driver_id": driver_id,
            "runtime_driver_version": driver_version,
            "dedicated_memory_bytes": memory,
        })

    return devices



def _linux_inventory(inventory: Iterable[Any] | None) -> list[Any]:
    if inventory is not None:
        return list(inventory)
    from backend.whisper_cpp.device_inventory import discover_linux_pci_gpus
    return list(discover_linux_pci_gpus())


def discover_hardware_candidates(
    worker_paths: Iterable[str | Path] | None = None,
    *,
    platform_name: str | None = None,
    linux_inventory: Iterable[Any] | None = None,
    windows_adapters: Iterable[Any] | None = None,
    windows_pci_lookup=None,
    timeout_seconds: float = 20.0,
    deadline_monotonic: float | None = None,
) -> list[dict[str, Any]]:
    """Enumerate packaged workers and reconcile GPU identities without guessing."""
    platform_name = (platform_name or sys_platform()).lower()
    if platform_name not in {"linux", "win32", "windows"}:
        return []

    if worker_paths is None:
        try:
            from backend.whisper_cpp.engine import PersistentWhisperEngine
            worker_paths = PersistentWhisperEngine.worker_candidates()
        except Exception:
            return []

    inventory = _linux_inventory(linux_inventory) if platform_name == "linux" else []
    dxgi_adapters = []
    if platform_name in {"win32", "windows"}:
        try:
            if windows_adapters is None:
                from backend.whisper_cpp.windows_device_inventory import enumerate_windows_adapters
                dxgi_adapters = list(enumerate_windows_adapters())
            else:
                dxgi_adapters = list(windows_adapters)
        except (OSError, RuntimeError, ValueError):
            dxgi_adapters = []
    candidates = []

    for raw_path in worker_paths:
        remaining = (float(deadline_monotonic) - __import__("time").monotonic()) if deadline_monotonic is not None else float(timeout_seconds)
        if remaining <= 0.01:
            break
        worker = Path(raw_path).expanduser()
        if not worker.is_file() or not os.access(worker, os.X_OK):
            continue
        provider = _provider_from_worker(worker)
        env = os.environ.copy()
        for key in (
            "RDT_WHISPER_PROVIDER", "RDT_WHISPER_DEVICE_SELECTOR",
            "RDT_WHISPER_DEVICE_INDEX", "RDT_WHISPER_WORKER_EXE",
            "CUDA_VISIBLE_DEVICES", "GGML_VK_VISIBLE_DEVICES", "GGML_CUDA_DEVICES",
        ):
            env.pop(key, None)
        env["RDT_WHISPER_PROVIDER"] = "auto"

        try:
            result = subprocess.run(
                [str(worker), "--list-devices"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=min(float(timeout_seconds), remaining),
                check=False,
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode != 0:
            continue

        for device in _parse_device_list(result.stdout, provider):
            index = device["runtime_index"]
            runtime_kind = device["runtime_identity_kind"]
            runtime_value = device["runtime_identity_value"]
            candidate = {
                "candidate_id": f"{worker.stem}:{index}",
                "provider": provider,
                "device": device["device"],
                "worker_path": str(worker.resolve()),
                "runtime_selector": None,
                "runtime_selector_kind": None,
                "identity_kind": "unavailable",
                "identity_value": "-",
                "eligible": True,
                "fallback_usable": False,
                "hardware_class": "cpu" if provider == "cpu" else None,
                "device_type": "cpu" if provider == "cpu" else device["device_type"],
                "device_memory_bytes": device["dedicated_memory_bytes"],
                "dedicated_memory_bytes": (
                    device["dedicated_memory_bytes"]
                    if device["device_type"] == "discrete" else 0
                ),
                "runtime_identity_kind": runtime_kind,
                "runtime_identity_value": runtime_value,
                "runtime_vendor_id": device.get("runtime_vendor_id"),
                "runtime_device_id": device.get("runtime_device_id"),
                "runtime_driver_id": device.get("runtime_driver_id"),
                "runtime_driver_version": device.get("runtime_driver_version"),
            }

            if provider == "cpu":
                candidate.update({
                    "identity_kind": "cpu",
                    "identity_value": "host",
                    "candidate_id": f"{worker.stem}:cpu:host",
                    "fallback_usable": True,
                })
            else:
                candidate["runtime_selector"] = str(index)
                candidate["runtime_selector_kind"] = (
                    "cuda-ordinal" if provider == "cuda" else "vulkan-ordinal"
                )
                if runtime_kind == "vulkan-device-uuid" and provider == "vulkan":
                    fields = _pci_identity_fields(
                        device["runtime_vendor_id"],
                        device["runtime_device_id"],
                    )
                    driver_id = device["runtime_driver_id"]
                    driver_version = device["runtime_driver_version"]
                    driver_known = (
                        driver_id is not None and driver_id > 0
                        and driver_version is not None and driver_version > 0
                    )
                    candidate.update({
                        "candidate_id": f"{worker.stem}:vulkan:{runtime_value}",
                        "identity_kind": "vulkan-device-uuid",
                        "identity_value": runtime_value,
                        "fallback_usable": bool(fields.get("hardware_class")),
                        "driver": (
                            f"vulkan-driver-id-{driver_id}"
                            if driver_known else "unreported"
                        ),
                        "driver_version": (
                            str(driver_version) if driver_known else "unreported"
                        ),
                        **fields,
                    })
                    if not fields.get("hardware_class"):
                        candidate["exclusion_reason"] = (
                            "vulkan_uuid_hardware_class_unavailable"
                        )
                elif runtime_kind == "pci-bdf" and platform_name == "linux":
                    matches = [
                        item for item in inventory
                        if str(getattr(item, "pci_bdf", "") or "").lower() == runtime_value
                    ]
                    if len(matches) == 1:
                        matched_device = matches[0]
                        candidate.update({
                            "candidate_id": f"{worker.stem}:{provider}:{runtime_value}",
                            "identity_kind": "pci-bdf",
                            "identity_value": runtime_value,
                            "fallback_usable": True,
                            "driver": getattr(matched_device, "driver", None),
                            "driver_version": getattr(matched_device, "driver_version", None),
                            **_pci_identity_fields(
                                getattr(matched_device, "vendor_id", None),
                                getattr(matched_device, "device_id", None),
                            ),
                        })
                    else:
                        candidate["exclusion_reason"] = (
                            "linux_pci_identity_missing_or_ambiguous"
                        )
                elif platform_name in {"win32", "windows"}:
                    from backend.whisper_cpp.windows_device_inventory import (
                        match_windows_runtime_pci_identity,
                    )
                    matched = match_windows_runtime_pci_identity(
                        dxgi_adapters,
                        runtime_value,
                        pci_lookup=windows_pci_lookup,
                    )
                    if matched.status == "matched" and matched.adapter is not None:
                        adapter = matched.adapter
                        vendor_id = getattr(adapter, "vendor_id", None)
                        device_id = getattr(adapter, "device_id", None)
                        candidate.update({
                            "identity_kind": "pci-bdf",
                            "identity_value": runtime_value,
                            "fallback_usable": True,
                            "dxgi_adapter_luid": adapter.adapter_luid,
                            "hardware_signature": adapter.hardware_signature,
                            **_pci_identity_fields(vendor_id, device_id),
                            "dedicated_memory_bytes": (
                                max(
                                    int(getattr(adapter, "dedicated_memory_bytes", 0) or 0),
                                    int(device["dedicated_memory_bytes"] or 0),
                                )
                                if device["device_type"] == "discrete" else 0
                            ),
                            "candidate_id": (
                                f"{worker.stem}:{runtime_value}:"
                                f"{adapter.hardware_signature}"
                            ),
                        })
                    else:
                        candidate["exclusion_reason"] = matched.reason
                else:
                    candidate["exclusion_reason"] = "runtime_pci_identity_unavailable"

            candidates.append(candidate)

    return candidates


def sys_platform() -> str:
    import sys
    return sys.platform


MANUAL_HARDWARE_SELECTOR_MIN_PHYSICAL_CHOICES = 3


def count_distinct_physical_hardware_choices(
    candidates: Iterable[dict[str, Any]],
) -> int:
    """Count verified physical devices, not provider-specific candidate rows."""
    identities: set[tuple[str, str]] = set()
    for candidate in candidates:
        if not isinstance(candidate, dict) or candidate.get("eligible", True) is False:
            continue

        kind = str(candidate.get("identity_kind", "")).strip().lower()
        value = str(candidate.get("identity_value", "")).strip().lower()
        if not value or value == "-" or kind == "unavailable":
            continue

        if kind == "cpu" and value == "host":
            identities.add(("cpu", "host"))
        elif kind == "pci-bdf":
            identities.add((kind, value))

    return len(identities)


def should_show_manual_hardware_selector(
    candidates: Iterable[dict[str, Any]],
) -> bool:
    """The selector is for manual runs with at least three physical choices."""
    return (
        count_distinct_physical_hardware_choices(candidates)
        >= MANUAL_HARDWARE_SELECTOR_MIN_PHYSICAL_CHOICES
    )
