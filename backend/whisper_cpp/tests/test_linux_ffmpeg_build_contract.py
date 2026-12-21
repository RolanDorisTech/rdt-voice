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

    def test_private_ffmpeg_rpath_helper_preserves_origin_and_dt_rpath(self):
        root = Path(__file__).resolve().parents[3]
        builder = (root / "backend/linux/scripts/build-linux-ffmpeg.sh").read_text(
            encoding="utf-8"
        )
        helper = (root / "backend/linux/scripts/set-private-ffmpeg-rpath.sh").read_text(
            encoding="utf-8"
        )

        self.assertIn("set-private-ffmpeg-rpath.sh", builder)
        self.assertIn("PRIVATE_RPATH='$ORIGIN/../lib'", helper)
        self.assertIn("--force-rpath", helper)
        self.assertIn("--set-rpath", helper)
        self.assertIn("patchelf --print-rpath", helper)
        self.assertIn("readelf -d", helper)
        self.assertIn("(RPATH)", helper)
        self.assertIn("(RUNPATH)", helper)
        self.assertNotIn("--extra-ldflags=", builder)

    def test_private_rpath_preflight_gates_native_linux_matrix(self):
        root = Path(__file__).resolve().parents[3]
        workflow = (root / ".github/workflows/linux-native-qualification.yml").read_text(
            encoding="utf-8"
        )

        self.assertIn("verify-private-ffmpeg-rpath:", workflow)
        self.assertIn("needs: [signing-preflight, select_linux_matrix, verify-private-ffmpeg-rpath]", workflow)
        self.assertIn("set-private-ffmpeg-rpath.sh", workflow)
        self.assertIn("LD_LIBRARY_PATH", workflow)

    def test_full_backend_bundle_tracks_rpath_helper(self):
        root = Path(__file__).resolve().parents[3]
        bundle_builder = (
            root / "rdt_connect/scripts/native_backend_bundle_artifact.py"
        ).read_text(encoding="utf-8")

        self.assertIn("set-private-ffmpeg-rpath.sh", bundle_builder)



if __name__ == "__main__":
    unittest.main()
