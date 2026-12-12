import json
import re
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class WindowsLinuxCiFailureRegressionTests(unittest.TestCase):
    def test_pinned_whisper_source_accepts_url_without_git_suffix(self):
        pins = json.loads(
            (ROOT / "backend/whisper_cpp/engine-pins.json").read_text(
                encoding="utf-8"
            )
        )
        script = (
            ROOT / ".github/scripts/fetch-pinned-whisper-source.ps1"
        ).read_text(encoding="utf-8")

        url_guard = next(
            (
                line.strip()
                for line in script.splitlines()
                if "if ($sourceUrl -notmatch " in line
            ),
            "",
        )
        self.assertTrue(url_guard, "source URL validation guard is missing")
        url_match = re.search(r"-notmatch\s+'([^']+)'", url_guard)
        self.assertIsNotNone(url_match, "cannot extract PowerShell URL regex")
        url_pattern = url_match.group(1)

        source_url = pins["source_repository"]
        self.assertEqual(
            source_url,
            "https://github.com/ggml-org/whisper.cpp",
        )
        self.assertIsNotNone(re.fullmatch(url_pattern, source_url))
        self.assertIsNotNone(re.fullmatch(url_pattern, source_url + ".git"))
        self.assertIsNone(re.fullmatch(url_pattern, source_url + "/tree/main"))
        self.assertIsNone(
            re.fullmatch(
                url_pattern,
                source_url.replace(
                    "https://github.com/",
                    "https://example.invalid/",
                ),
            )
        )

        commit_guard = next(
            (
                line.strip()
                for line in script.splitlines()
                if "if ($sourceCommit -notmatch " in line
            ),
            "",
        )
        self.assertTrue(commit_guard, "source commit validation guard is missing")
        commit_match = re.search(r"-notmatch\s+'([^']+)'", commit_guard)
        self.assertIsNotNone(commit_match, "cannot extract PowerShell commit regex")
        commit_pattern = commit_match.group(1)

        pinned_commit = pins["source_commit"]
        self.assertIsNotNone(re.fullmatch(commit_pattern, pinned_commit))
        self.assertIsNone(re.fullmatch(commit_pattern, pinned_commit[:-1]))
        self.assertIn(
            "git -C $Destination fetch --depth 1 origin $sourceCommit",
            script,
        )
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
