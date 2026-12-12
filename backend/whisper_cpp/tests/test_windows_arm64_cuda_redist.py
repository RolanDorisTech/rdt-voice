from __future__ import annotations

import stat
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from rdt_connect.scripts import stage_windows_arm64_cuda_redist as redist


class WindowsArm64CudaRedistTests(unittest.TestCase):
    def test_official_manifest_identity_is_self_consistent(self):
        redist.verify_manifest_identity()
        self.assertEqual(
            redist.MANIFEST_SHA256,
            "7c397f0ad38368ee3b97f1d9627bd7fc9da2c36d9c0a715b42d53316028bd5d9",
        )
        self.assertEqual(sum(item["size_bytes"] for item in redist.PACKAGES), 282695341)

    def test_zip_traversal_and_drive_paths_are_rejected(self):
        for name in ("../escape.dll", "/absolute.dll", "C:/drive.dll", "bin\\escape.dll"):
            with self.subTest(name=name):
                with self.assertRaises(RuntimeError):
                    redist.safe_member(zipfile.ZipInfo(name))

    def test_zip_symlinks_are_rejected(self):
        info = zipfile.ZipInfo("bin/linked.dll")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaisesRegex(RuntimeError, "symlink"):
            redist.safe_member(info)

    def test_arm64_pe_machine_is_read_from_the_real_pe_header(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "arm64.dll"
            data = bytearray(0x90)
            data[0:2] = b"MZ"
            struct.pack_into("<I", data, 0x3C, 0x80)
            data[0x80:0x84] = b"PE\0\0"
            struct.pack_into("<H", data, 0x84, 0xAA64)
            path.write_bytes(data)
            self.assertEqual(redist._read_pe_machine(path), 0xAA64)

    def test_non_arm64_pe_machine_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "x64.dll"
            data = bytearray(0x90)
            data[0:2] = b"MZ"
            struct.pack_into("<I", data, 0x3C, 0x80)
            data[0x80:0x84] = b"PE\0\0"
            struct.pack_into("<H", data, 0x84, 0x8664)
            path.write_bytes(data)
            self.assertNotEqual(redist._read_pe_machine(path), 0xAA64)


if __name__ == "__main__":
    unittest.main()
