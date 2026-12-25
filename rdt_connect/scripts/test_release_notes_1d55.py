from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
NOTES = REPO_ROOT / "docs/releases/0.2.0-dev.13.1D55.md"

EXPECTED_VERSION = "0.2.0-dev.13.1D55"
EXPECTED_TAG = "rdt-connect-v0.2.0-dev.13-1d55"

EXPECTED_ASSET_ROWS = (
    (
        "| `RDT.Connect.app.tar.gz` | 354,705,280 | "
        "`6548e137ffcd7f022c8b9bcac530fd555283f2017d6b9b55c9daa8ae84f31889` |"
    ),
    (
        "| `RDT.Connect.app.tar.gz.sig` | 444 | "
        "`1c93770be3f57f468a7ef993bc6dd453deeaa3eeb3ee2378cfbdb2cadacc4c09` |"
    ),
    (
        "| `RDT_Connect_0.2.0-dev.13.1D55_aarch64.dmg` | 229,027,328 | "
        "`38af731f01591b6255a8019870fc49ca572729821874d1256c374b593bc87ee1` |"
    ),
)


class ReleaseNotes1D55ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not NOTES.is_file():
            raise AssertionError(f"Release notes are missing: {NOTES}")
        cls.content = NOTES.read_text(encoding="utf-8")
        cls.lower = cls.content.lower()

    def test_exact_release_version_is_disclosed(self):
        self.assertIn(EXPECTED_VERSION, self.content)

    def test_exact_release_tag_is_disclosed(self):
        self.assertIn(EXPECTED_TAG, self.content)

    def test_platform_is_apple_silicon_arm64(self):
        self.assertIn("apple silicon", self.lower)
        self.assertRegex(self.lower, r"\barm64\b")
        self.assertIn("darwin-aarch64", self.lower)

    def test_intel_build_is_explicitly_excluded(self):
        self.assertRegex(
            self.lower,
            r"not an intel macos.*x86_64.*build",
        )

    def test_ad_hoc_signing_is_disclosed(self):
        self.assertRegex(self.lower, r"ad-hoc signed")

    def test_absence_of_apple_notarization_is_disclosed(self):
        self.assertRegex(self.lower, r"not apple-notarized")

    def test_no_positive_apple_notarization_claim_exists(self):
        text = re.sub(
            r"\bnot\s+(?:apple[- ]?)?notari[sz]ed\b",
            "",
            self.lower,
        )
        self.assertNotRegex(
            text,
            r"\bapple[- ]notari[sz]ed\b|\bnotari[sz]ed by apple\b",
        )

    def test_first_launch_warning_and_guide_are_disclosed(self):
        self.assertIn("installation guide", self.lower)
        self.assertIn("first-launch", self.lower)
        self.assertIn("security warning", self.lower)

    def test_all_verified_asset_rows_are_present_exactly(self):
        for expected_row in EXPECTED_ASSET_ROWS:
            with self.subTest(asset=expected_row.split("|")[1].strip()):
                self.assertIn(expected_row, self.content)

    def test_stale_dmg_digest_and_size_are_absent(self):
        self.assertNotIn(
            "35a2e362200c6f8cb90ca104b578f7862bbf6a45080a44634518d939921d2748",
            self.content,
        )
        self.assertNotIn("229,026,816", self.content)

    def test_tauri_configured_key_is_named_as_authority(self):
        self.assertIn(
            "public key configured for the Tauri updater",
            self.content,
        )
        self.assertNotIn(
            "public key embedded in this app",
            self.content,
        )

    def test_notes_have_final_newline_and_no_trailing_whitespace(self):
        data = NOTES.read_bytes()
        self.assertTrue(data.endswith(b"\n"))
        for number, line in enumerate(data.splitlines(), 1):
            self.assertFalse(
                line.endswith((b" ", b"\t")),
                f"Trailing whitespace at line {number}",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
