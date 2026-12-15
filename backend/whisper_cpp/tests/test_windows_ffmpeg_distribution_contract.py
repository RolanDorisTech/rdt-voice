import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class WindowsFfmpegDistributionContractTests(unittest.TestCase):
    def test_release_and_architecture_pins_are_immutable_lgpl_shared(self):
        pins = json.loads(
            (ROOT / ".github/config/windows-ffmpeg-pins.json").read_text(encoding="utf-8")
        )
        self.assertEqual(pins["release"]["repository"], "FFmpeg-Builds/FFmpeg-Builds")
        self.assertEqual(pins["release"]["tag"], "autobuild-2026-11-30-12-45")
        self.assertEqual(
            pins["release"]["release_commit"],
            "c749f2e6531ef8ff4b83c5babe7af739d5243aa6",
        )
        self.assertEqual(
            pins["release"]["checksum_sha256"],
            "12562bc1a450a00acd788df0968a0c7178925c2c55f96148fef061206a7a391b",
        )
        self.assertEqual(pins["ffmpeg"]["source_commit"],
                         "7deb6639f90c4adaa43084c0cd268bb7ab711f19")
        self.assertEqual(pins["ffmpeg"]["build_variant"], "LGPL shared")
        self.assertEqual(pins["ffmpeg"]["spdx_license"], "LGPL-2.1-or-later")
        self.assertEqual(pins["ffmpeg"]["version"], "N-129410-g7deb6639f9")
        self.assertEqual(pins["release"]["retention_policy"], "month-end-two-years")
        self.assertIn("-lgpl-shared.zip", pins["architectures"]["x64"]["asset"])
        self.assertIn("-lgpl-shared.zip", pins["architectures"]["arm64"]["asset"])
        self.assertEqual(pins["architectures"]["x64"]["pe_machine"], 34404)
        self.assertEqual(pins["architectures"]["arm64"]["pe_machine"], 43620)
        self.assertEqual(
            pins["architectures"]["x64"]["asset"],
            "ffmpeg-N-129410-g7deb6639f9-win64-lgpl-shared.zip",
        )
        self.assertEqual(
            pins["architectures"]["arm64"]["asset"],
            "ffmpeg-N-129410-g7deb6639f9-winarm64-lgpl-shared.zip",
        )
        self.assertEqual(
            pins["architectures"]["x64"]["archive_sha256"],
            "dac96d65fe5fd1da67489bf0502ac1cd5507d39898603e54ee51ee5fcbd9be9c",
        )
        self.assertEqual(
            pins["architectures"]["arm64"]["archive_sha256"],
            "b5881a905761b2804318f0ec5904cb3580c1a794fa1b9358a56590683fd39c18",
        )

    def test_downloader_enforces_https_redirects_hashes_architecture_and_shared_licensing(self):
        helper = (ROOT / ".github/scripts/download-pinned-ffmpeg.ps1").read_text()
        for required in (
            "AllowAutoRedirect = $false",
            "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
            "Uri.Scheme -ne \"https\"",
            "checksum_sha256",
            "Get-FileHash",
            "Expand-Archive",
            "Get-PeMachine",
            "--enable-shared",
            "--enable-gpl|--enable-nonfree",
            "RDT-FFmpeg-PROVENANCE.json",
            "RDT-FFmpeg-SOURCE-AND-LICENSE.txt",
        ):
            self.assertIn(required, helper)
        self.assertLess(helper.index("Get-FileHash -LiteralPath $archive"),
                        helper.index("Expand-Archive -LiteralPath $archive"))

    def test_both_architecture_workflows_use_the_shared_downloader(self):
        for filename, arch in (
            ("windows-x64-installer.yml", "x64"),
            ("windows-arm64-installer.yml", "arm64"),
        ):
            workflow = (ROOT / ".github/workflows" / filename).read_text()
            self.assertIn("download-pinned-ffmpeg.ps1", workflow)
            self.assertIn(f"-Architecture '{arch}'", workflow)
            self.assertIn("RDT_FFMPEG_DIR=$destination", workflow)
            self.assertNotIn("Invoke-WebRequest -Uri $uri", workflow)
            self.assertNotIn("releases/download/latest/", workflow)

    def test_x64_cuda_installer_uses_official_architecture_asset_and_checksum(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[3]
        workflow = (root / '.github/workflows/windows-x64-installer.yml').read_text(encoding='utf-8')
        self.assertIn('cuda_13.5.0_windows_x86_64.exe', workflow)
        self.assertNotIn('cuda_13.5.0_windows.exe', workflow)
        self.assertIn('docs/sidebar/md5sum.txt', workflow)
        self.assertIn('-Algorithm MD5', workflow)


if __name__ == "__main__":
    unittest.main()


class WindowsFfmpegPackagerStagingTests(unittest.TestCase):
    def test_windows_packager_stages_shared_dlls_and_provenance(self):
        script = Path("rdt_connect/scripts/prepare-windows-bundle.ps1").read_text(encoding="utf-8")
        self.assertIn("Get-ChildItem -LiteralPath $FfmpegDir -Filter '*.dll' -File -Recurse", script)
        self.assertIn("Copy-Item -LiteralPath $dll.FullName -Destination $backendStage -Force", script)
        self.assertIn("avcodec", script)
        self.assertIn("avformat", script)
        self.assertIn("avutil", script)
        self.assertIn("RDT-FFmpeg-PROVENANCE.json", script)
        self.assertIn("RDT-FFmpeg-SOURCE-AND-LICENSE.txt", script)
