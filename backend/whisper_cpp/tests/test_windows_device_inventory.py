import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.whisper_cpp.hardware import discovery
from backend.whisper_cpp.windows_device_inventory import (
    WindowsAdapter,
    _format_pci_bdf,
    _parse_windows_location_info,
    _query_device_location_info,
    _query_pci_bdf_for_luid,
    _record_from_dxgi,
    enumerate_windows_adapters,
    match_windows_runtime_pci_identity,
)


def _descriptor(
    *,
    low=1,
    high=0,
    vendor=0x8086,
    device=0x1234,
    subsystem=0x56780886,
    revision=1,
):
    return {
        "description": "Fixture GPU",
        "vendor_id_raw": vendor,
        "device_id_raw": device,
        "subsystem_id_raw": subsystem,
        "revision_raw": revision,
        "dedicated_memory_bytes": 8 * 1024**3,
        "luid_low": low,
        "luid_high": high,
    }


def _adapter(bdf, *, low=1, vendor=0x8086, device=0x1234):
    return _record_from_dxgi(
        _descriptor(low=low, vendor=vendor, device=device),
        bdf,
    )


class WindowsDeviceInventoryTests(unittest.TestCase):
    def test_pci_bdf_formatter_formats_validated_segment_zero_address(self):
        self.assertEqual(
            _format_pci_bdf(3, 0x1F, 7),
            "0000:03:1f.7",
        )

    def test_pci_bdf_formatter_rejects_out_of_range_segment_bus_device_and_function(self):
        self.assertIsNone(_format_pci_bdf(0x100, 0, 0))
        self.assertIsNone(_format_pci_bdf(0, 0x20, 0))
        self.assertIsNone(_format_pci_bdf(0, 0, 8))
        self.assertIsNone(_format_pci_bdf(-1, 0, 0))

    def test_dxgi_record_formats_pci_ids_and_memory(self):
        adapter = _record_from_dxgi(
            _descriptor(),
            "0000:03:00.0",
        )

        self.assertEqual(adapter.vendor_id, "8086")
        self.assertEqual(adapter.device_id, "1234")
        self.assertEqual(adapter.subsystem_id, "56780886")
        self.assertEqual(adapter.revision, "01")
        self.assertEqual(adapter.pci_bdf, "0000:03:00.0")
        self.assertEqual(adapter.dedicated_memory_bytes, 8 * 1024**3)
        self.assertEqual(len(adapter.hardware_signature), 64)

    def test_hardware_signature_is_not_bound_to_ephemeral_adapter_luid(self):
        first = _record_from_dxgi(
            _descriptor(low=1, high=2),
            "0000:03:00.0",
        )
        second = _record_from_dxgi(
            _descriptor(low=99, high=88),
            "0000:03:00.0",
        )

        self.assertNotEqual(first.adapter_luid, second.adapter_luid)
        self.assertEqual(
            first.hardware_signature,
            second.hardware_signature,
        )

    def test_hardware_signature_changes_when_physical_pci_identity_changes(self):
        first = _adapter("0000:03:00.0")
        second = _adapter("0000:04:00.0")

        self.assertNotEqual(
            first.hardware_signature,
            second.hardware_signature,
        )

    def test_dxgi_non_pci_vendor_ids_are_not_mislabeled_as_pci_ids(self):
        adapter = _record_from_dxgi(
            _descriptor(vendor=0x10000, device=0x10001),
            "0000:03:00.0",
        )

        self.assertIsNone(adapter.vendor_id)
        self.assertIsNone(adapter.device_id)
        self.assertEqual(adapter.hardware_signature, "")

    def test_runtime_pci_identity_matches_one_exact_adapter(self):
        expected = _adapter("0000:03:00.0", low=7)
        other = _adapter("0000:04:00.0", low=8)

        result = match_windows_runtime_pci_identity(
            [other, expected],
            "0000:03:00.0",
        )

        self.assertEqual(result.status, "matched")
        self.assertIs(result.adapter, expected)

    def test_runtime_pci_identity_normalizes_case(self):
        expected = _adapter("0000:03:00.0")

        result = match_windows_runtime_pci_identity(
            [expected],
            "0000:03:00.0".upper(),
        )

        self.assertEqual(result.status, "matched")
        self.assertIs(result.adapter, expected)

    def test_duplicate_pci_addresses_are_ambiguous_and_never_selected(self):
        first = _adapter("0000:03:00.0", low=1)
        second = _adapter("0000:03:00.0", low=2)

        result = match_windows_runtime_pci_identity(
            [first, second],
            "0000:03:00.0",
        )

        self.assertEqual(result.status, "ambiguous")
        self.assertIsNone(result.adapter)
        self.assertEqual(
            result.reason,
            "windows_runtime_pci_identity_ambiguous",
        )

    def test_missing_adapter_pci_mapping_fails_closed(self):
        adapter = _record_from_dxgi(_descriptor(), None)

        result = match_windows_runtime_pci_identity(
            [adapter],
            "0000:03:00.0",
        )

        self.assertEqual(result.status, "unmatched")
        self.assertIsNone(result.adapter)
        self.assertEqual(
            result.reason,
            "windows_adapter_pci_identity_unavailable",
        )

    def test_runtime_identity_not_present_in_inventory_is_not_guessed(self):
        adapter = _adapter("0000:04:00.0")

        result = match_windows_runtime_pci_identity(
            [adapter],
            "0000:03:00.0",
        )

        self.assertEqual(result.status, "unmatched")
        self.assertIsNone(result.adapter)
        self.assertEqual(
            result.reason,
            "windows_runtime_pci_identity_not_found",
        )

    def test_invalid_runtime_identity_is_rejected(self):
        result = match_windows_runtime_pci_identity(
            [_adapter("0000:03:00.0")],
            "not-a-pci-address",
        )

        self.assertEqual(result.status, "invalid")
        self.assertIsNone(result.adapter)

    def test_optional_pci_lookup_can_supply_a_missing_mapping(self):
        adapter = _record_from_dxgi(_descriptor(), None)

        result = match_windows_runtime_pci_identity(
            [adapter],
            "0000:03:00.0",
            pci_lookup=lambda item: (
                "0000:03:00.0" if item is adapter else None
            ),
        )

        self.assertEqual(result.status, "matched")
        self.assertIs(result.adapter, adapter)

    def test_optional_mapping_lookup_is_keyed_by_adapter_luid(self):
        adapter = _record_from_dxgi(_descriptor(low=7, high=2), None)

        result = match_windows_runtime_pci_identity(
            [adapter],
            "0000:03:00.0",
            pci_lookup={adapter.adapter_luid: "0000:03:00.0"},
        )

        self.assertEqual(result.status, "matched")
        self.assertIs(result.adapter, adapter)

    def test_empty_dxgi_inventory_is_reported(self):
        result = match_windows_runtime_pci_identity(
            [],
            "0000:03:00.0",
        )

        self.assertEqual(result.status, "unmatched")
        self.assertEqual(
            result.reason,
            "windows_adapter_inventory_empty",
        )

    def test_enumerator_joins_dxgi_luid_to_segment_aware_windows_pci_identity(self):
        with (
            patch(
                "backend.whisper_cpp.windows_device_inventory._is_windows_platform",
                return_value=True,
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._enumerate_dxgi_descriptors",
                return_value=[_descriptor(low=7, high=2)],
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._query_pci_bdf_for_luid",
                return_value="0000:03:00.0",
            ) as query,
        ):
            adapters = enumerate_windows_adapters()

        self.assertEqual(len(adapters), 1)
        self.assertEqual(adapters[0].pci_bdf, "0000:03:00.0")
        self.assertEqual(adapters[0].adapter_luid, "00000002:00000007")
        query.assert_called_once_with(7, 2)

    def test_enumerator_keeps_adapter_but_marks_unresolved_pci_as_missing(self):
        with (
            patch(
                "backend.whisper_cpp.windows_device_inventory._is_windows_platform",
                return_value=True,
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._enumerate_dxgi_descriptors",
                return_value=[_descriptor()],
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._query_pci_bdf_for_luid",
                return_value=None,
            ),
        ):
            adapters = enumerate_windows_adapters()

        self.assertEqual(len(adapters), 1)
        self.assertIsNone(adapters[0].pci_bdf)
        self.assertEqual(adapters[0].hardware_signature, "")

    def test_enumerator_refuses_to_run_off_windows(self):
        with patch(
            "backend.whisper_cpp.windows_device_inventory._is_windows_platform",
            return_value=False,
        ):
            with self.assertRaisesRegex(
                OSError,
                "windows_adapter_inventory_requires_windows",
            ):
                enumerate_windows_adapters()

    def test_windows_discovery_reconciles_vulkan_device_with_exact_pci_bdf(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-windows-gpu-discovery-"
        ) as directory:
            worker = Path(directory) / "rdt_whisper_worker_vulkan.exe"
            worker.write_bytes(b"fixture executable")
            worker.chmod(0o755)

            adapter = _adapter("0000:03:00.0", low=7)
            completed = SimpleNamespace(
                returncode=0,
                stdout=(
                    "DEVICE\t3\tvulkan\t1\tIntel Integrated Graphics Fixture\t"
                    "pci-bdf\t0000:03:00.0\t0\tintegrated\n"
                ),
                stderr="",
            )

            with patch.object(
                discovery.subprocess,
                "run",
                return_value=completed,
            ):
                candidates = discovery.discover_hardware_candidates(
                    [worker],
                    platform_name="windows",
                    windows_adapters=[adapter],
                )

        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["provider"], "vulkan")
        self.assertEqual(candidate["runtime_selector"], "1")
        self.assertEqual(candidate["runtime_selector_kind"], "vulkan-ordinal")
        self.assertEqual(candidate["identity_kind"], "pci-bdf")
        self.assertEqual(candidate["identity_value"], "0000:03:00.0")
        self.assertEqual(candidate["vendor_id"], "8086")
        self.assertEqual(candidate["device_id"], "1234")
        self.assertEqual(candidate["hardware_class"], "pci:8086:1234")
        self.assertEqual(candidate["device_type"], "integrated")
        self.assertEqual(candidate["device_memory_bytes"], 0)
        self.assertEqual(candidate["dedicated_memory_bytes"], 0)
        self.assertEqual(candidate["dxgi_adapter_luid"], adapter.adapter_luid)
        self.assertEqual(
            candidate["hardware_signature"],
            adapter.hardware_signature,
        )
        self.assertTrue(candidate["fallback_usable"])



    def test_windows_discovery_reconciles_amd_vulkan_device_with_exact_pci_bdf(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-windows-gpu-discovery-"
        ) as directory:
            worker = Path(directory) / "rdt_whisper_worker_vulkan.exe"
            worker.write_bytes(b"fixture executable")
            worker.chmod(0o755)

            adapter = _adapter("0000:03:00.0", low=7, vendor=0x1002, device=0x744c)
            completed = SimpleNamespace(
                returncode=0,
                stdout=(
                    "DEVICE\t3\tvulkan\t1\tAMD Radeon Fixture\t"
                    "pci-bdf\t0000:03:00.0\t8589934592\tdiscrete\n"
                ),
                stderr="",
            )

            with patch.object(
                discovery.subprocess,
                "run",
                return_value=completed,
            ):
                candidates = discovery.discover_hardware_candidates(
                    [worker],
                    platform_name="windows",
                    windows_adapters=[adapter],
                )

        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["provider"], "vulkan")
        self.assertEqual(candidate["runtime_selector"], "1")
        self.assertEqual(candidate["runtime_selector_kind"], "vulkan-ordinal")
        self.assertEqual(candidate["identity_kind"], "pci-bdf")
        self.assertEqual(candidate["identity_value"], "0000:03:00.0")
        self.assertEqual(candidate["vendor_id"], "1002")
        self.assertEqual(candidate["device_id"], "744c")
        self.assertEqual(candidate["hardware_class"], "pci:1002:744c")
        self.assertEqual(candidate["device_type"], "discrete")
        self.assertEqual(candidate["dedicated_memory_bytes"], 8589934592)
        self.assertEqual(candidate["dxgi_adapter_luid"], adapter.adapter_luid)
        self.assertEqual(
            candidate["hardware_signature"],
            adapter.hardware_signature,
        )
        self.assertTrue(candidate["fallback_usable"])

    def test_windows_discovery_excludes_unresolved_pci_identity(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-windows-gpu-unresolved-"
        ) as directory:
            worker = Path(directory) / "rdt_whisper_worker_vulkan.exe"
            worker.write_bytes(b"fixture executable")
            worker.chmod(0o755)

            adapter = _record_from_dxgi(_descriptor(), None)
            completed = SimpleNamespace(
                returncode=0,
                stdout=(
                    "DEVICE\t2\tvulkan\t1\tFixture GPU\t"
                    "pci-bdf\t0000:03:00.0\t8589934592\n"
                ),
                stderr="",
            )

            with patch.object(
                discovery.subprocess,
                "run",
                return_value=completed,
            ):
                candidates = discovery.discover_hardware_candidates(
                    [worker],
                    platform_name="windows",
                    windows_adapters=[adapter],
                )

        self.assertEqual(len(candidates), 1)
        self.assertFalse(candidates[0]["fallback_usable"])
        self.assertEqual(
            candidates[0]["exclusion_reason"],
            "windows_adapter_pci_identity_unavailable",
        )


class WindowsPciSegmentReconciliationTests(unittest.TestCase):
    def test_single_segment_location_info_explicitly_means_segment_zero(self):
        self.assertEqual(
            _parse_windows_location_info(
                "PCI bus 3, device 0, function 0"
            ),
            "0000:03:00.0",
        )

    def test_multi_segment_location_info_preserves_nonzero_segment(self):
        self.assertEqual(
            _parse_windows_location_info(
                "PCI segment 2 bus 3, device 4, function 5"
            ),
            "0002:03:04.5",
        )

    def test_multi_segment_location_info_preserves_segment_ffff(self):
        self.assertEqual(
            _parse_windows_location_info(
                "PCI segment 65535 bus 255, device 31, function 7"
            ),
            "ffff:ff:1f.7",
        )

    def test_location_info_rejects_malformed_or_out_of_range_values(self):
        invalid = (
            "",
            "PCI bus 256, device 0, function 0",
            "PCI bus 3, device 32, function 0",
            "PCI bus 3, device 0, function 8",
            "PCI segment 65536 bus 3, device 0, function 0",
            "PCI segment -1 bus 3, device 0, function 0",
            "PCI segment 2 bus 3, device 0, function 0 trailing",
            "PCI bus 3, device 0",
        )
        for value in invalid:
            with self.subTest(value=value):
                self.assertIsNone(_parse_windows_location_info(value))

    def test_luid_lookup_uses_adapter_device_path_and_exact_location_info(self):
        with (
            patch(
                "backend.whisper_cpp.windows_device_inventory._is_windows_platform",
                return_value=True,
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._query_adapter_device_path_for_luid",
                return_value=r"\\?\PCI#VEN_8086&DEV_1234#INSTANCE",
            ) as adapter_path,
            patch(
                "backend.whisper_cpp.windows_device_inventory._query_device_location_info",
                return_value="PCI segment 2 bus 3, device 4, function 5",
            ) as location_info,
        ):
            result = _query_pci_bdf_for_luid(7, 2)

        self.assertEqual(result, "0002:03:04.5")
        adapter_path.assert_called_once_with(7, 2)
        location_info.assert_called_once_with(
            r"\\?\PCI#VEN_8086&DEV_1234#INSTANCE"
        )

    def test_missing_luid_device_path_fails_closed_without_location_lookup(self):
        with (
            patch(
                "backend.whisper_cpp.windows_device_inventory._is_windows_platform",
                return_value=True,
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._query_adapter_device_path_for_luid",
                return_value=None,
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._query_device_location_info"
            ) as location_info,
        ):
            result = _query_pci_bdf_for_luid(7, 2)

        self.assertIsNone(result)
        location_info.assert_not_called()

    def test_missing_location_info_fails_closed(self):
        with (
            patch(
                "backend.whisper_cpp.windows_device_inventory._is_windows_platform",
                return_value=True,
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._query_adapter_device_path_for_luid",
                return_value=r"\\?\PCI#VEN_8086&DEV_1234#INSTANCE",
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._query_device_location_info",
                return_value=None,
            ),
        ):
            self.assertIsNone(_query_pci_bdf_for_luid(7, 2))

    def test_enumerator_carries_nonzero_pci_segment_into_adapter_identity(self):
        with (
            patch(
                "backend.whisper_cpp.windows_device_inventory._is_windows_platform",
                return_value=True,
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._enumerate_dxgi_descriptors",
                return_value=[_descriptor(low=7, high=2)],
            ),
            patch(
                "backend.whisper_cpp.windows_device_inventory._query_pci_bdf_for_luid",
                return_value="0002:03:04.5",
            ) as query,
        ):
            adapters = enumerate_windows_adapters()

        self.assertEqual(len(adapters), 1)
        self.assertEqual(adapters[0].pci_bdf, "0002:03:04.5")
        self.assertTrue(adapters[0].hardware_signature)
        query.assert_called_once_with(7, 2)

    def test_segment_is_part_of_stable_hardware_signature(self):
        segment_zero = _record_from_dxgi(
            _descriptor(),
            "0000:03:00.0",
        )
        segment_two = _record_from_dxgi(
            _descriptor(),
            "0002:03:00.0",
        )

        self.assertNotEqual(
            segment_zero.hardware_signature,
            segment_two.hardware_signature,
        )


class WindowsSetupApiPropertyLookupTests(unittest.TestCase):
    def test_setupapi_reads_location_property_with_documented_two_call_buffer_pattern(self):
        import ctypes
        import backend.whisper_cpp.windows_device_inventory as inventory

        state = {
            "last_error": 0,
            "property_calls": 0,
            "interface_calls": 0,
            "destroyed": False,
            "property_key_pid": None,
            "device_instance": None,
            "buffer_size": None,
        }
        encoded = (
            "PCI segment 2 bus 3, device 4, function 5\x00"
        ).encode("utf-16-le")

        class FakeFunction:
            def __init__(self, callback):
                self.callback = callback
                self.argtypes = None
                self.restype = None

            def __call__(self, *args):
                return self.callback(*args)

        class FakeSetupApi:
            def __init__(self):
                self.SetupDiCreateDeviceInfoList = FakeFunction(
                    lambda _guid, _window: 0x1234
                )
                self.SetupDiOpenDeviceInterfaceW = FakeFunction(
                    self.open_interface
                )
                self.SetupDiGetDeviceInterfaceDetailW = FakeFunction(
                    self.get_interface_detail
                )
                self.SetupDiGetDevicePropertyW = FakeFunction(
                    self.get_device_property
                )
                self.SetupDiDestroyDeviceInfoList = FakeFunction(
                    self.destroy
                )

            @staticmethod
            def open_interface(
                _device_info_set,
                device_path,
                _flags,
                interface_pointer,
            ):
                if device_path != r"\\?\PCI#VEN_8086&DEV_1234#INSTANCE":
                    raise AssertionError("Unexpected SetupAPI interface path.")
                interface = ctypes.cast(
                    interface_pointer,
                    ctypes.POINTER(inventory._SP_DEVICE_INTERFACE_DATA),
                ).contents
                if interface.cbSize != ctypes.sizeof(
                    inventory._SP_DEVICE_INTERFACE_DATA
                ):
                    raise AssertionError("SP_DEVICE_INTERFACE_DATA size mismatch.")
                state["interface_calls"] += 1
                return 1

            @staticmethod
            def get_interface_detail(
                _device_info_set,
                _interface_pointer,
                detail_pointer,
                detail_size,
                required_pointer,
                device_info_pointer,
            ):
                if detail_pointer is not None or detail_size != 0:
                    raise AssertionError(
                        "Expected the documented device-info-only call."
                    )
                required = ctypes.cast(
                    required_pointer,
                    ctypes.POINTER(ctypes.c_uint32),
                )
                required.contents.value = 128

                device_info = ctypes.cast(
                    device_info_pointer,
                    ctypes.POINTER(inventory._SP_DEVINFO_DATA),
                ).contents
                device_info.DevInst = 77
                state["device_instance"] = device_info.DevInst
                state["last_error"] = inventory._ERROR_INSUFFICIENT_BUFFER
                return 0

            @staticmethod
            def get_device_property(
                _device_info_set,
                _device_info_pointer,
                key_pointer,
                property_type_pointer,
                buffer_pointer,
                buffer_size,
                required_pointer,
                flags,
            ):
                state["property_calls"] += 1
                key = ctypes.cast(
                    key_pointer,
                    ctypes.POINTER(inventory._DEVPROPKEY),
                ).contents
                state["property_key_pid"] = key.pid
                if flags != 0:
                    raise AssertionError("Unexpected SetupAPI property flags.")

                property_type = ctypes.cast(
                    property_type_pointer,
                    ctypes.POINTER(ctypes.c_uint32),
                )
                required = ctypes.cast(
                    required_pointer,
                    ctypes.POINTER(ctypes.c_uint32),
                )
                property_type.contents.value = inventory._DEVPROP_TYPE_STRING
                required.contents.value = len(encoded)
                state["buffer_size"] = buffer_size

                if buffer_pointer is None:
                    state["last_error"] = inventory._ERROR_INSUFFICIENT_BUFFER
                    return 0

                if buffer_size < len(encoded):
                    state["last_error"] = inventory._ERROR_INSUFFICIENT_BUFFER
                    return 0

                ctypes.memmove(buffer_pointer, encoded, len(encoded))
                state["last_error"] = 0
                return 1

            @staticmethod
            def destroy(_device_info_set):
                state["destroyed"] = True
                return 1

        fake_setupapi = FakeSetupApi()

        def fake_windll(name, **kwargs):
            if name != "setupapi" or kwargs.get("use_last_error") is not True:
                raise AssertionError("Unexpected Windows library load.")
            return fake_setupapi

        with (
            patch.object(
                inventory,
                "_is_windows_platform",
                return_value=True,
            ),
            patch.object(
                ctypes,
                "WinDLL",
                side_effect=fake_windll,
                create=True,
            ),
            patch.object(
                ctypes,
                "get_last_error",
                side_effect=lambda: state["last_error"],
                create=True,
            ),
        ):
            result = _query_device_location_info(
                r"\\?\PCI#VEN_8086&DEV_1234#INSTANCE"
            )

        self.assertEqual(
            result,
            "PCI segment 2 bus 3, device 4, function 5",
        )
        self.assertEqual(state["interface_calls"], 1)
        self.assertEqual(state["device_instance"], 77)
        self.assertEqual(state["property_calls"], 2)
        self.assertEqual(state["property_key_pid"], 15)
        self.assertEqual(state["buffer_size"], len(encoded))
        self.assertTrue(state["destroyed"])

    def test_setupapi_rejects_unexpected_interface_detail_result(self):
        import ctypes
        import backend.whisper_cpp.windows_device_inventory as inventory

        state = {"last_error": 0, "destroyed": False}

        class FakeFunction:
            def __init__(self, callback):
                self.callback = callback
                self.argtypes = None
                self.restype = None

            def __call__(self, *args):
                return self.callback(*args)

        class FakeSetupApi:
            SetupDiCreateDeviceInfoList = FakeFunction(
                lambda _guid, _window: 0x1234
            )
            SetupDiOpenDeviceInterfaceW = FakeFunction(
                lambda _handle, _path, _flags, _interface: 1
            )
            SetupDiGetDeviceInterfaceDetailW = FakeFunction(
                lambda *_args: 1
            )
            SetupDiGetDevicePropertyW = FakeFunction(
                lambda *_args: (_ for _ in ()).throw(
                    AssertionError("Property lookup must not continue.")
                )
            )
            SetupDiDestroyDeviceInfoList = FakeFunction(
                lambda _handle: state.__setitem__("destroyed", True) or 1
            )

        fake = FakeSetupApi()

        with (
            patch.object(
                inventory,
                "_is_windows_platform",
                return_value=True,
            ),
            patch.object(
                ctypes,
                "WinDLL",
                return_value=fake,
                create=True,
            ),
            patch.object(
                ctypes,
                "get_last_error",
                return_value=0,
                create=True,
            ),
        ):
            result = _query_device_location_info("fixture-adapter-path")

        self.assertIsNone(result)
        self.assertTrue(state["destroyed"])


if __name__ == "__main__":
    unittest.main()
