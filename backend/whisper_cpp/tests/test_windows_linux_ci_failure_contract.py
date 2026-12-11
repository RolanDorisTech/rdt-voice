import json
import re
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class WindowsLinuxCiFailureRegressionTests(unittest.TestCase):
    def test_linux_hardware_test_discovery_has_backend_import_root(self):
        workflow = (
            ROOT / ".github/workflows/linux-native-qualification.yml"
        ).read_text(encoding="utf-8")

        marker = "      - name: Run Linux server regression suite\n"
        self.assertEqual(workflow.count(marker), 1)
        block = workflow.split(marker, 1)[1].split("\n      - name:", 1)[0]

        expected = (
            'export PYTHONPATH="$GITHUB_WORKSPACE/backend/whisper_cpp'
            '${PYTHONPATH:+:$PYTHONPATH}"'
        )
        self.assertIn(expected, block)
        self.assertLess(
            block.index("export PYTHONPATH"),
            block.index("-m unittest discover"),
        )

    def test_windows_arm64_nvcc_uses_initialized_msvc_environment(self):
        script = (
            ROOT / ".github/scripts/build-windows-arm64-cuda-worker.ps1"
        ).read_text(encoding="utf-8")

        self.assertIn("Enter-VsDevShell", script)
        self.assertIn(
            "'-DCMAKE_CUDA_FLAGS:STRING=--use-local-env'",
            script,
        )
        self.assertIn("CMAKE_CUDA_HOST_COMPILER", script)
        self.assertIn("Hostx64", script)

    def test_ffmpeg_pin_uses_immutable_month_end_two_year_release(self):
        pin_path = ROOT / ".github/config/windows-ffmpeg-pins.json"
        pins = json.loads(pin_path.read_text(encoding="utf-8"))

        release = pins["release"]
        ffmpeg = pins["ffmpeg"]

        self.assertEqual(
            release["tag"],
            "autobuild-2026-11-30-12-45",
        )
        self.assertEqual(
            release["retention_policy"],
            "month-end-two-years",
        )

        tag_date = date.fromisoformat("-".join(release["tag"].split("-")[1:4]))
        self.assertEqual(tag_date.day, 30)

        self.assertRegex(release["release_commit"], r"^[0-9a-f]{40}$")
        self.assertRegex(release["checksum_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(ffmpeg["version"], "N-129410-g7deb6639f9")
        self.assertRegex(ffmpeg["source_commit"], r"^[0-9a-f]{40}$")

        self.assertEqual(
            pins["architectures"]["x64"]["asset"],
            "ffmpeg-N-129410-g7deb6639f9-win64-lgpl-shared.zip",
        )
        self.assertEqual(
            pins["architectures"]["arm64"]["asset"],
            "ffmpeg-N-129410-g7deb6639f9-winarm64-lgpl-shared.zip",
        )

        downloader = (
            ROOT / ".github/scripts/download-pinned-ffmpeg.ps1"
        ).read_text(encoding="utf-8")

        self.assertIn("month-end-two-years", downloader)
        self.assertIn("[DateTime]::DaysInMonth", downloader)
        self.assertEqual(release["checksum_asset"], "checksums.sha256")
        self.assertIn("$release.checksum_asset", downloader)
        self.assertIn("$release.checksum_sha256", downloader)
        self.assertIn("$archPin.archive_sha256", downloader)
        self.assertIn(
            "Pinned FFmpeg archive hash does not match the independently pinned official checksum manifest.",
            downloader,
        )
        self.assertIn("Official FFmpeg checksum manifest SHA-256 mismatch", downloader)
        self.assertIn("FFmpeg archive SHA-256 mismatch", downloader)

        self.assertEqual(
            pins["architectures"]["x64"]["archive_sha256"],
            "dac96d65fe5fd1da67489bf0502ac1cd5507d39898603e54ee51ee5fcbd9be9c",
        )
        self.assertEqual(
            pins["architectures"]["arm64"]["archive_sha256"],
            "b5881a905761b2804318f0ec5904cb3580c1a794fa1b9358a56590683fd39c18",
        )
        self.assertNotIn("autobuild-2026-11-23-12-43", downloader)

    def test_only_optional_windows_diagnostics_ignore_missing_files(self):
        workflow = (
            ROOT / ".github/workflows/windows-x64-installer.yml"
        ).read_text(encoding="utf-8")

        marker = (
            "      - name: Upload Windows X64 failure diagnostics "
            "and partial packages\n"
        )
        self.assertEqual(workflow.count(marker), 1)
        diagnostics = workflow.split(marker, 1)[1].split(
            "\n      - name:", 1
        )[0]
        self.assertIn("if-no-files-found: ignore", diagnostics)

        required = workflow.split(
            "      - name: Upload combined Windows x64 distribution\n",
            1,
        )[1].split("\n      - name:", 1)[0]
        self.assertIn("if-no-files-found: error", required)

        installer = workflow.split(
            "      - name: Upload test installer artifact\n",
            1,
        )[1].split("\n      - name:", 1)[0]
        self.assertIn("if-no-files-found: error", installer)


if __name__ == "__main__":
    unittest.main()
