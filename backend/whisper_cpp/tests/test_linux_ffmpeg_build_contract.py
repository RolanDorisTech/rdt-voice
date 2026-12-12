from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
FFMPEG_BUILD_SCRIPT = ROOT / "backend/linux/scripts/build-linux-ffmpeg.sh"


class LinuxFFmpegBuildContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.script = FFMPEG_BUILD_SCRIPT.read_text(encoding="utf-8")

    def test_verified_primary_fingerprint_drives_manifest_identity(self) -> None:
        self.assertIn('ACTUAL_PRIMARY_FINGERPRINT="$(', self.script)
        self.assertIn(
            "FFMPEG_SIGNING_KEY=$ACTUAL_PRIMARY_FINGERPRINT",
            self.script,
        )
        self.assertIn(
            '"$SOURCE_SHA256" "$SIGNATURE_SHA256" "$ACTUAL_PRIMARY_FINGERPRINT"',
            self.script,
        )
        self.assertIn(
            '"signing_key_primary_fingerprint": fingerprint',
            self.script,
        )
        self.assertNotIn("$ACTUAL_FINGERPRINT", self.script)

    def test_actual_signer_fingerprint_remains_separate(self) -> None:
        self.assertIn('ACTUAL_SIGNING_FINGERPRINT="$(', self.script)
        self.assertIn("FFMPEG_SIGNATURE_SIGNER_FINGERPRINT", self.script)
        self.assertIn("FFMPEG_PRIMARY_KEY_FINGERPRINT", self.script)


if __name__ == "__main__":
    unittest.main()
