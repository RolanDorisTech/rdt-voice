"""Exact Windows GPU identity reconciliation using DXGI and SetupAPI.

DXGI supplies the adapter LUID and PCI vendor/device identifiers. DisplayConfig
maps that exact LUID to an adapter device path; SetupAPI resolves the device
location to a full PCI segment:bus:device.function identity. If Windows cannot
provide that mapping, the adapter remains ineligible.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import re
from dataclasses import dataclass
from typing import Any, Mapping


_PCI_BDF = re.compile(
    r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$"
)
_DXGI_ERROR_NOT_FOUND = 0x887A0002
_DXGI_ADAPTER_FLAG_SOFTWARE = 0x2


@dataclass(frozen=True)
class WindowsAdapter:
    """A DXGI adapter with its exact Windows PCI identity, when available."""

    adapter_luid: str
    description: str
    vendor_id: str | None
    device_id: str | None
    subsystem_id: str | None
    revision: str | None
    dedicated_memory_bytes: int
    pci_bdf: str | None
    hardware_signature: str


@dataclass(frozen=True)
class WindowsPciMatch:
    status: str
    adapter: Any | None
    reason: str


class _LUID(ctypes.Structure):
    _fields_ = [
        ("LowPart", ctypes.c_uint32),
        ("HighPart", ctypes.c_int32),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _DXGI_ADAPTER_DESC1(ctypes.Structure):
    _fields_ = [
        ("Description", ctypes.c_uint16 * 128),
        ("VendorId", ctypes.c_uint32),
        ("DeviceId", ctypes.c_uint32),
        ("SubSysId", ctypes.c_uint32),
        ("Revision", ctypes.c_uint32),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuid", _LUID),
        ("Flags", ctypes.c_uint32),
    ]



class _DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("size", ctypes.c_uint32),
        ("adapterId", _LUID),
        ("id", ctypes.c_uint32),
    ]


class _DISPLAYCONFIG_ADAPTER_NAME(ctypes.Structure):
    _fields_ = [
        ("header", _DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("adapterDevicePath", ctypes.c_wchar * 128),
    ]


class _DEVPROPKEY(ctypes.Structure):
    _fields_ = [
        ("fmtid", _GUID),
        ("pid", ctypes.c_uint32),
    ]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("InterfaceClassGuid", _GUID),
        ("Flags", ctypes.c_uint32),
        ("Reserved", ctypes.c_size_t),
    ]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("ClassGuid", _GUID),
        ("DevInst", ctypes.c_uint32),
        ("Reserved", ctypes.c_size_t),
    ]


_LOCATION_INFO_KEY = _DEVPROPKEY(
    _GUID(
        0xA45C254E,
        0xDF1C,
        0x4EFD,
        (ctypes.c_ubyte * 8)(
            0x80, 0x20, 0x67, 0xD1, 0x46, 0xA8, 0x50, 0xE0
        ),
    ),
    15,
)
_DEVPROP_TYPE_STRING = 0x00000012
_DISPLAYCONFIG_DEVICE_INFO_GET_ADAPTER_NAME = 4
_ERROR_INSUFFICIENT_BUFFER = 122

def _is_windows_platform() -> bool:
    return os.name == "nt"


def _normalise_pci_bdf(value: Any) -> str | None:
    text = str(value or "").strip()
    if not _PCI_BDF.fullmatch(text):
        return None
    return text.lower()


def _format_pci_bdf(
    bus_number: int,
    device_number: int,
    function_number: int,
    segment_number: int = 0,
) -> str | None:
    """Format a validated full PCI segment:bus:device.function address."""
    try:
        segment = int(segment_number)
        bus = int(bus_number)
        device = int(device_number)
        function = int(function_number)
    except (TypeError, ValueError, OverflowError):
        return None

    if not (0 <= segment <= 0xFFFF):
        return None
    if not (0 <= bus <= 0xFF):
        return None
    if not (0 <= device <= 0x1F):
        return None
    if not (0 <= function <= 0x7):
        return None

    return f"{segment:04x}:{bus:02x}:{device:02x}.{function:x}"


def _luid_string(low_part: int, high_part: int) -> str:
    return f"{int(high_part) & 0xFFFFFFFF:08x}:{int(low_part) & 0xFFFFFFFF:08x}"


def _hardware_signature(
    pci_bdf: str | None,
    vendor_id: str | None,
    device_id: str | None,
    subsystem_id: str | None,
    revision: str | None,
) -> str:
    if not pci_bdf or not vendor_id or not device_id:
        return ""

    payload = "|".join(
        (
            pci_bdf,
            vendor_id,
            device_id,
            subsystem_id or "",
            revision or "",
        )
    )
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def _record_from_dxgi(
    descriptor: Mapping[str, Any],
    pci_bdf: str | None,
) -> WindowsAdapter:
    vendor_raw = int(descriptor.get("vendor_id_raw", 0))
    device_raw = int(descriptor.get("device_id_raw", 0))
    subsystem_raw = int(descriptor.get("subsystem_id_raw", 0))
    revision_raw = int(descriptor.get("revision_raw", 0))

    # DXGI documents values <= 0xffff as PCI IDs. Larger values may be ACPI IDs.
    vendor_id = f"{vendor_raw:04x}" if 0 < vendor_raw <= 0xFFFF else None
    device_id = f"{device_raw:04x}" if 0 < device_raw <= 0xFFFF else None
    subsystem_id = f"{subsystem_raw:08x}" if subsystem_raw else None
    revision = f"{revision_raw:02x}" if revision_raw <= 0xFF else None

    normalised_bdf = _normalise_pci_bdf(pci_bdf)
    signature = _hardware_signature(
        normalised_bdf,
        vendor_id,
        device_id,
        subsystem_id,
        revision,
    )

    low = int(descriptor.get("luid_low", 0))
    high = int(descriptor.get("luid_high", 0))

    return WindowsAdapter(
        adapter_luid=_luid_string(low, high),
        description=str(descriptor.get("description") or "").strip(),
        vendor_id=vendor_id,
        device_id=device_id,
        subsystem_id=subsystem_id,
        revision=revision,
        dedicated_memory_bytes=max(
            0, int(descriptor.get("dedicated_memory_bytes", 0) or 0)
        ),
        pci_bdf=normalised_bdf,
        hardware_signature=signature,
    )


def _com_method(pointer: Any, index: int, restype: Any, *argtypes: Any):
    winfunctype = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
    table = ctypes.cast(
        pointer,
        ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)),
    ).contents
    address = table[index]
    if not address:
        raise OSError("windows_dxgi_com_method_unavailable")
    prototype = winfunctype(restype, ctypes.c_void_p, *argtypes)
    return prototype(address)


def _release_com(pointer: Any) -> None:
    if not pointer:
        return
    try:
        release = _com_method(pointer, 2, ctypes.c_ulong)
        release(pointer)
    except (OSError, ValueError, TypeError):
        pass


def _enumerate_dxgi_descriptors() -> list[dict[str, Any]]:
    if not _is_windows_platform():
        raise OSError("windows_dxgi_inventory_requires_windows")

    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        raise OSError("windows_dxgi_loader_unavailable")

    dxgi = win_dll("dxgi")
    create_factory = dxgi.CreateDXGIFactory1
    create_factory.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    create_factory.restype = ctypes.c_long

    iid_factory1 = _GUID(
        0x770AAE78,
        0xF26D,
        0x4DBA,
        (ctypes.c_ubyte * 8)(
            0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87
        ),
    )

    factory = ctypes.c_void_p()
    result = create_factory(ctypes.byref(iid_factory1), ctypes.byref(factory))
    if (int(result) & 0xFFFFFFFF) >= 0x80000000 or not factory.value:
        raise OSError("windows_dxgi_factory_creation_failed")

    descriptors: list[dict[str, Any]] = []
    try:
        enum_adapters1 = _com_method(
            factory,
            12,
            ctypes.c_long,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p),
        )

        index = 0
        while True:
            adapter = ctypes.c_void_p()
            result = enum_adapters1(factory, index, ctypes.byref(adapter))
            hresult = int(result) & 0xFFFFFFFF

            if hresult == _DXGI_ERROR_NOT_FOUND:
                break
            if hresult >= 0x80000000:
                raise OSError("windows_dxgi_adapter_enumeration_failed")
            if not adapter.value:
                raise OSError("windows_dxgi_adapter_pointer_missing")

            try:
                description = _DXGI_ADAPTER_DESC1()
                get_desc1 = _com_method(
                    adapter,
                    10,
                    ctypes.c_long,
                    ctypes.POINTER(_DXGI_ADAPTER_DESC1),
                )
                result = get_desc1(adapter, ctypes.byref(description))
                if (int(result) & 0xFFFFFFFF) >= 0x80000000:
                    index += 1
                    continue

                if description.Flags & _DXGI_ADAPTER_FLAG_SOFTWARE:
                    index += 1
                    continue

                raw_name = bytes(description.Description)
                name = raw_name.decode(
                    "utf-16-le", errors="replace"
                ).split("\x00", 1)[0].strip()

                descriptors.append(
                    {
                        "description": name,
                        "vendor_id_raw": int(description.VendorId),
                        "device_id_raw": int(description.DeviceId),
                        "subsystem_id_raw": int(description.SubSysId),
                        "revision_raw": int(description.Revision),
                        "dedicated_memory_bytes": int(
                            description.DedicatedVideoMemory
                        ),
                        "luid_low": int(description.AdapterLuid.LowPart),
                        "luid_high": int(description.AdapterLuid.HighPart),
                    }
                )
            finally:
                _release_com(adapter)

            index += 1
    finally:
        _release_com(factory)

    return descriptors


_SINGLE_SEGMENT_LOCATION = re.compile(
    r"^PCI\s+bus\s+(\d+),\s*device\s+(\d+),\s*function\s+(\d+)$",
    re.IGNORECASE,
)
_MULTI_SEGMENT_LOCATION = re.compile(
    r"^PCI\s+segment\s+(\d+)\s+bus\s+(\d+),\s*device\s+(\d+),\s*function\s+(\d+)$",
    re.IGNORECASE,
)


def _parse_windows_location_info(value: Any) -> str | None:
    """Parse Windows' nonlocalized DEVPKEY_Device_LocationInfo string.

    Windows omits the segment field on single-segment systems. In that
    documented format, segment zero is implicit. Multi-segment systems
    provide an explicit segment number, which is retained in the BDF.
    """
    text = str(value or "").strip()

    match = _SINGLE_SEGMENT_LOCATION.fullmatch(text)
    if match:
        bus, device, function = (int(item, 10) for item in match.groups())
        return _format_pci_bdf(bus, device, function, segment_number=0)

    match = _MULTI_SEGMENT_LOCATION.fullmatch(text)
    if match:
        segment, bus, device, function = (
            int(item, 10) for item in match.groups()
        )
        return _format_pci_bdf(
            bus,
            device,
            function,
            segment_number=segment,
        )

    return None


def _query_adapter_device_path_for_luid(
    low_part: int,
    high_part: int,
) -> str | None:
    """Resolve a DXGI LUID to its Windows display-adapter device path."""
    if not _is_windows_platform():
        return None

    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        return None

    try:
        user32 = win_dll("user32", use_last_error=True)
        get_device_info = user32.DisplayConfigGetDeviceInfo
        get_device_info.argtypes = [
            ctypes.POINTER(_DISPLAYCONFIG_DEVICE_INFO_HEADER)
        ]
        get_device_info.restype = ctypes.c_long

        packet = _DISPLAYCONFIG_ADAPTER_NAME()
        packet.header.type = _DISPLAYCONFIG_DEVICE_INFO_GET_ADAPTER_NAME
        packet.header.size = ctypes.sizeof(_DISPLAYCONFIG_ADAPTER_NAME)
        packet.header.adapterId.LowPart = int(low_part) & 0xFFFFFFFF
        packet.header.adapterId.HighPart = ctypes.c_int32(
            int(high_part)
        ).value
        packet.header.id = 0

        if get_device_info(ctypes.byref(packet.header)) != 0:
            return None

        device_path = str(packet.adapterDevicePath).strip()
        return device_path or None
    except (AttributeError, OSError, TypeError, ValueError, OverflowError):
        return None


def _query_device_location_info(adapter_device_path: str) -> str | None:
    """Use SetupAPI to read DEVPKEY_Device_LocationInfo for an adapter path."""
    if not _is_windows_platform() or not adapter_device_path:
        return None

    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        return None

    device_info_set = None
    try:
        setupapi = win_dll("setupapi", use_last_error=True)

        create_device_info_list = setupapi.SetupDiCreateDeviceInfoList
        create_device_info_list.argtypes = [
            ctypes.POINTER(_GUID),
            ctypes.c_void_p,
        ]
        create_device_info_list.restype = ctypes.c_void_p

        invalid_handle = ctypes.c_void_p(-1).value
        device_info_set = create_device_info_list(None, None)
        if not device_info_set or device_info_set == invalid_handle:
            return None

        open_device_interface = setupapi.SetupDiOpenDeviceInterfaceW
        open_device_interface.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
        ]
        open_device_interface.restype = ctypes.c_int

        interface_data = _SP_DEVICE_INTERFACE_DATA()
        interface_data.cbSize = ctypes.sizeof(_SP_DEVICE_INTERFACE_DATA)

        if not open_device_interface(
            device_info_set,
            str(adapter_device_path),
            0,
            ctypes.byref(interface_data),
        ):
            return None

        get_interface_detail = setupapi.SetupDiGetDeviceInterfaceDetailW
        get_interface_detail.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(_SP_DEVINFO_DATA),
        ]
        get_interface_detail.restype = ctypes.c_int

        required = ctypes.c_uint32()
        device_info = _SP_DEVINFO_DATA()
        device_info.cbSize = ctypes.sizeof(_SP_DEVINFO_DATA)

        detail_ok = get_interface_detail(
            device_info_set,
            ctypes.byref(interface_data),
            None,
            0,
            ctypes.byref(required),
            ctypes.byref(device_info),
        )

        # With a NULL detail buffer, Windows documents FALSE plus
        # ERROR_INSUFFICIENT_BUFFER while still filling DeviceInfoData.
        if detail_ok or ctypes.get_last_error() != _ERROR_INSUFFICIENT_BUFFER:
            return None

        get_device_property = setupapi.SetupDiGetDevicePropertyW
        get_device_property.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_SP_DEVINFO_DATA),
            ctypes.POINTER(_DEVPROPKEY),
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_uint32,
        ]
        get_device_property.restype = ctypes.c_int

        property_type = ctypes.c_uint32()
        property_size = ctypes.c_uint32()
        property_ok = get_device_property(
            device_info_set,
            ctypes.byref(device_info),
            ctypes.byref(_LOCATION_INFO_KEY),
            ctypes.byref(property_type),
            None,
            0,
            ctypes.byref(property_size),
            0,
        )

        if property_ok or ctypes.get_last_error() != _ERROR_INSUFFICIENT_BUFFER:
            return None
        if property_type.value != _DEVPROP_TYPE_STRING or property_size.value < 2:
            return None

        buffer = ctypes.create_string_buffer(property_size.value)
        if not get_device_property(
            device_info_set,
            ctypes.byref(device_info),
            ctypes.byref(_LOCATION_INFO_KEY),
            ctypes.byref(property_type),
            buffer,
            property_size.value,
            ctypes.byref(property_size),
            0,
        ):
            return None

        if property_type.value != _DEVPROP_TYPE_STRING:
            return None

        return buffer.raw[:property_size.value].decode(
            "utf-16-le",
            errors="strict",
        ).split("\x00", 1)[0]
    except (
        AttributeError,
        OSError,
        TypeError,
        ValueError,
        OverflowError,
        UnicodeError,
    ):
        return None
    finally:
        if device_info_set:
            try:
                destroy = setupapi.SetupDiDestroyDeviceInfoList
                destroy.argtypes = [ctypes.c_void_p]
                destroy.restype = ctypes.c_int
                destroy(device_info_set)
            except (UnboundLocalError, AttributeError, OSError, TypeError):
                pass


def _query_pci_bdf_for_luid(low_part: int, high_part: int) -> str | None:
    """Resolve a DXGI adapter LUID to a complete segment-aware PCI BDF."""
    if not _is_windows_platform():
        return None

    adapter_path = _query_adapter_device_path_for_luid(
        low_part,
        high_part,
    )
    if not adapter_path:
        return None

    location_info = _query_device_location_info(adapter_path)
    if not location_info:
        return None

    return _parse_windows_location_info(location_info)


def enumerate_windows_adapters() -> list[WindowsAdapter]:
    """Enumerate hardware DXGI adapters and resolve exact physical PCI BDFs."""
    if not _is_windows_platform():
        raise OSError("windows_adapter_inventory_requires_windows")

    adapters: list[WindowsAdapter] = []
    for descriptor in _enumerate_dxgi_descriptors():
        bdf = _query_pci_bdf_for_luid(
            descriptor["luid_low"],
            descriptor["luid_high"],
        )
        adapters.append(_record_from_dxgi(descriptor, bdf))

    return adapters


def _lookup_adapter_bdf(adapter: Any, pci_lookup: Any = None) -> str | None:
    value = None
    if pci_lookup is not None:
        try:
            if callable(pci_lookup):
                value = pci_lookup(adapter)
            elif isinstance(pci_lookup, Mapping):
                luid = str(getattr(adapter, "adapter_luid", "") or "")
                value = pci_lookup.get(luid)
        except Exception:
            value = None

    if value:
        resolved = _normalise_pci_bdf(value)
        if resolved:
            return resolved

    return _normalise_pci_bdf(getattr(adapter, "pci_bdf", None))


def match_windows_runtime_pci_identity(
    adapters: Any,
    runtime_pci_bdf: str,
    *,
    pci_lookup: Any = None,
) -> WindowsPciMatch:
    """Match one runtime PCI BDF to exactly one DXGI/SetupAPI adapter."""
    runtime_bdf = _normalise_pci_bdf(runtime_pci_bdf)
    if runtime_bdf is None:
        return WindowsPciMatch(
            status="invalid",
            adapter=None,
            reason="windows_runtime_pci_identity_invalid",
        )

    adapter_list = list(adapters or [])
    if not adapter_list:
        return WindowsPciMatch(
            status="unmatched",
            adapter=None,
            reason="windows_adapter_inventory_empty",
        )

    resolved = [
        (adapter, _lookup_adapter_bdf(adapter, pci_lookup))
        for adapter in adapter_list
    ]
    known = [(adapter, bdf) for adapter, bdf in resolved if bdf is not None]
    matches = [
        adapter for adapter, bdf in known if bdf == runtime_bdf
    ]

    if len(matches) == 1:
        return WindowsPciMatch(
            status="matched",
            adapter=matches[0],
            reason="",
        )
    if len(matches) > 1:
        return WindowsPciMatch(
            status="ambiguous",
            adapter=None,
            reason="windows_runtime_pci_identity_ambiguous",
        )
    if not known:
        return WindowsPciMatch(
            status="unmatched",
            adapter=None,
            reason="windows_adapter_pci_identity_unavailable",
        )

    return WindowsPciMatch(
        status="unmatched",
        adapter=None,
        reason="windows_runtime_pci_identity_not_found",
    )
