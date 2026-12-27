from __future__ import annotations

import stat
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from rdt_connect.scripts import stage_windows_x64_cuda_redist as redist


class WindowsX64CudaRedistTests(unittest.TestCase):
    def test_official_manifest_identity_is_self_consistent(self):
        redist.verify_manifest_identity()
        self.assertEqual(
            redist.MANIFEST_SHA256,
            "7268daa3ce4520a92cbb0797b8fb6800db1ed12b2650b8ce09c7907786807bbf",
        )
        self.assertEqual(sum(item["size_bytes"] for item in redist.PACKAGES), 429146769)

    def test_zip_traversal_and_drive_paths_are_rejected(self):
        for name in ("../escape.dll", "/absolute.dll", "C:/drive.dll", "bin\\escape.dll"):
            with self.subTest(name=name):
                with self.assertRaises(RuntimeError):
                    redist.safe_member(zipfile.ZipInfo(name))

    def test_safe_member_checks_original_name_before_platform_normalization(self):
        info = zipfile.ZipInfo(r"bin\escape.dll")
        info.filename = "bin/escape.dll"
        with self.assertRaises(RuntimeError):
            redist.safe_member(info)

    def test_zip_symlinks_are_rejected(self):
        info = zipfile.ZipInfo("bin/linked.dll")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaisesRegex(RuntimeError, "symlink"):
            redist.safe_member(info)

    def test_x86_64_pe_machine_is_read_from_the_real_pe_header(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "x86_64.dll"
            data = bytearray(0x90)
            data[0:2] = b"MZ"
            struct.pack_into("<I", data, 0x3C, 0x80)
            data[0x80:0x84] = b"PE\0\0"
            struct.pack_into("<H", data, 0x84, 0x8664)
            path.write_bytes(data)
            self.assertEqual(redist._read_pe_machine(path), 0x8664)

    def test_non_x86_64_pe_machine_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "x64.dll"
            data = bytearray(0x90)
            data[0:2] = b"MZ"
            struct.pack_into("<I", data, 0x3C, 0x80)
            data[0x80:0x84] = b"PE\0\0"
            struct.pack_into("<H", data, 0x84, 0xAA64)
            path.write_bytes(data)
            self.assertNotEqual(redist._read_pe_machine(path), 0x8664)



    @staticmethod
    def _fake_pe(machine):
        data = bytearray(0x90)
        data[0:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, 0x80)
        data[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<H", data, 0x84, machine)
        return bytes(data)

    def _fake_redist_download(self, cudart_machine=0x8664):
        def download(_url, destination, expected_size=None, expected_sha256=None):
            destination.parent.mkdir(parents=True, exist_ok=True)

            if destination.suffix.casefold() == ".zip":
                if destination.name.startswith("cuda_cudart-"):
                    package = redist.PACKAGES[0]
                    archive_root = (
                        f"{package['name']}-windows-x86_64-{package['version']}-archive"
                    )
                    members = {
                        f"{archive_root}/bin/cudart64_13.dll":
                            self._fake_pe(cudart_machine),
                    }
                elif destination.name.startswith("libcublas-"):
                    package = redist.PACKAGES[1]
                    archive_root = (
                        f"{package['name']}-windows-x86_64-{package['version']}-archive"
                    )
                    members = {
                        f"{archive_root}/bin/cublas64_13.dll":
                            self._fake_pe(0x8664),
                        f"{archive_root}/bin/cublasLt64_13.dll":
                            self._fake_pe(0x8664),
                    }
                else:
                    raise AssertionError(f"Unexpected test archive: {destination}")

                with zipfile.ZipFile(
                    destination, "w", compression=zipfile.ZIP_DEFLATED
                ) as archive:
                    for name, payload in members.items():
                        archive.writestr(name, payload)
            else:
                license_payload = (
                    b"NVIDIA Software License Agreement\n"
                    + b"Mock license text for offline staging tests. " * 64
                )
                destination.write_bytes(license_payload)

        return download

    def test_checked_extraction_rejects_traversal_without_writing_outside_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "unsafe.zip"
            destination = root / "staged"
            destination.mkdir()

            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("../escaped.dll", b"escape")

            with self.assertRaisesRegex(RuntimeError, "unsafe ZIP traversal path"):
                redist._extract_checked(archive, destination, redist.PACKAGES[0])

            self.assertFalse((root / "escaped.dll").exists())

    def test_checked_extraction_rejects_compiler_and_driver_payloads(self):
        for member in ("bin/nvcc.exe", "bin/nvcuda.dll"):
            with self.subTest(member=member), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                archive = root / "forbidden.zip"
                destination = root / "staged"
                destination.mkdir()

                with zipfile.ZipFile(archive, "w") as zipped:
                    zipped.writestr(member, b"forbidden binary")

                with self.assertRaisesRegex(
                    RuntimeError, "compiler/driver binary is forbidden"
                ):
                    redist._extract_checked(
                        archive, destination, redist.PACKAGES[0]
                    )

    def test_checked_extraction_rejects_symlink_members(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "symlink.zip"
            destination = root / "staged"
            destination.mkdir()

            info = zipfile.ZipInfo("bin/linked.dll")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16

            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr(info, b"symlink target")

            with self.assertRaisesRegex(RuntimeError, "symlink ZIP member is forbidden"):
                redist._extract_checked(archive, destination, redist.PACKAGES[0])

    def test_checked_extraction_accepts_identical_collisions_and_rejects_conflicts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            destination = root / "staged"
            target = destination / "bin" / "shared.dll"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"identical payload")

            package = redist.PACKAGES[0]
            archive_root = (
                f"{package['name']}-windows-x86_64-{package['version']}-archive"
            )

            identical_archive = root / "identical.zip"
            with zipfile.ZipFile(identical_archive, "w") as zipped:
                zipped.writestr(
                    f"{archive_root}/bin/shared.dll", b"identical payload"
                )

            redist._extract_checked(
                identical_archive, destination, package
            )
            self.assertEqual(target.read_bytes(), b"identical payload")

            conflicting_archive = root / "conflicting.zip"
            with zipfile.ZipFile(conflicting_archive, "w") as zipped:
                zipped.writestr(
                    f"{archive_root}/bin/shared.dll", b"different payload"
                )

            with self.assertRaisesRegex(
                RuntimeError, "conflicting component archive file"
            ):
                redist._extract_checked(
                    conflicting_archive, destination, package
                )

            self.assertEqual(target.read_bytes(), b"identical payload")

    def test_stage_builds_verified_x86_64_runtime_manifest_and_licenses_without_network(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "runtime"

            with patch.object(
                redist, "_download",
                side_effect=self._fake_redist_download(),
            ):
                manifest = redist.stage(
                    destination, redist.MANIFEST_SHA256
                )

            self.assertEqual(manifest["architecture"], "x64")
            self.assertEqual(manifest["platform"], "windows")
            self.assertEqual(
                set(manifest["verified_dlls"]),
                set(redist.REQUIRED_DLL_PATTERNS),
            )
            self.assertEqual(
                manifest["licenses"],
                [
                    "docs/cuda_cudart/LICENSE.txt",
                    "docs/libcublas/LICENSE.txt",
                ],
            )
            self.assertEqual(manifest["excluded"], ["nvcc.exe", "nvcuda.dll"])
            self.assertTrue(
                (destination / "cuda-runtime-redist-manifest.json").is_file()
            )

            for relative_path in manifest["licenses"]:
                self.assertTrue((destination / relative_path).is_file())

            for family in manifest["verified_dlls"].values():
                self.assertTrue(family)
                for record in family:
                    self.assertEqual(record["pe_machine"], "0x8664")
                    self.assertTrue((destination / record["path"]).is_file())

    def test_stage_rejects_non_x86_64_runtime_dll(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "runtime"

            with patch.object(
                redist, "_download",
                side_effect=self._fake_redist_download(cudart_machine=0xAA64),
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "runtime DLL is not x64 PE"
                ):
                    redist.stage(destination, redist.MANIFEST_SHA256)

            self.assertFalse(
                (destination / "cuda-runtime-redist-manifest.json").exists()
            )

    def test_redist_manifest_identity_rejects_a_changed_pin(self):
        with self.assertRaisesRegex(RuntimeError, "identity mismatch"):
            redist.verify_manifest_identity("0" * 64)


    def test_checked_extraction_rejects_existing_symlink_inside_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            destination = root / "staged"
            outside = root / "outside"
            destination.mkdir()
            outside.mkdir()

            (destination / "bin").symlink_to(
                outside, target_is_directory=True
            )

            package = redist.PACKAGES[0]
            archive_root = (
                f"{package['name']}-windows-x86_64-{package['version']}-archive"
            )
            archive = root / "symlink-parent.zip"

            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr(
                    f"{archive_root}/bin/escaped.dll",
                    b"must not escape staging root",
                )

            with self.assertRaisesRegex(
                RuntimeError, "symlink found in extraction path"
            ):
                redist._extract_checked(archive, destination, package)

            self.assertFalse((outside / "escaped.dll").exists())


    def test_checked_extraction_rejects_symlinked_destination_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            real_destination = root / "real-staging"
            linked_destination = root / "linked-staging"
            real_destination.mkdir()

            try:
                linked_destination.symlink_to(
                    real_destination, target_is_directory=True
                )
            except (OSError, NotImplementedError) as error:
                self.skipTest(
                    f"directory symlinks are unavailable on this host: {error}"
                )

            package = redist.PACKAGES[0]
            archive_root = (
                f"{package['name']}-windows-x86_64-{package['version']}-archive"
            )
            archive = root / "root-symlink.zip"

            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr(
                    f"{archive_root}/bin/escaped.dll",
                    b"must not be extracted through a symlinked root",
                )

            with self.assertRaisesRegex(
                RuntimeError, "extraction root must not be a symlink"
            ):
                redist._extract_checked(
                    archive, linked_destination, package
                )

            self.assertFalse(
                (real_destination / "bin" / "escaped.dll").exists()
            )

if __name__ == "__main__":
    unittest.main()
