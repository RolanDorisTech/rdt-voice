#!/usr/bin/env python3
"""Regression tests for version-independent embedded RDT Voice provenance."""

import hashlib
import importlib.util
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONNECT = ROOT / "rdt_connect"
SNAPSHOT = CONNECT / "vendor/rdt-voice-embedded-source"
PROVENANCE = CONNECT / "vendor/rdt-voice-embedded-source.provenance.json"
MANIFEST = CONNECT / "src-tauri/resources/rdt_voice_web_manifest.json"
GENERATOR = CONNECT / "scripts/generate-embedded-rdt-voice.py"
REFRESHER = CONNECT / "scripts/refresh-embedded-rdt-voice-vendor.py"
STAGING_VERIFIER = CONNECT / "scripts/verify-alpha-r99-staging.py"
PREPARER = CONNECT / "scripts/prepare-embedded-rdt-voice.mjs"
CHECKER = CONNECT / "scripts/check-embedded-rdt-voice.mjs"
README = CONNECT / "README.md"


def inventory_fingerprint(records):
    payload = "".join(
        f"{name}\0{records[name]}\n" for name in sorted(records)
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class EmbeddedRdtVoiceSourceContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        cls.provenance = json.loads(PROVENANCE.read_text(encoding="utf-8"))
        cls.generator_text = GENERATOR.read_text(encoding="utf-8")
        cls.verifier_text = STAGING_VERIFIER.read_text(encoding="utf-8")
        cls.preparer_text = PREPARER.read_text(encoding="utf-8")
        cls.checker_text = CHECKER.read_text(encoding="utf-8")

        spec = importlib.util.spec_from_file_location(
            "rdt_voice_vendor_refresh_contract", REFRESHER
        )
        if spec is None or spec.loader is None:
            raise RuntimeError("could not load embedded Voice refresher")
        cls.refresher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.refresher)

    def test_snapshot_inventory_and_every_manifest_hash_match(self):
        records = self.manifest["alpha_source_files"]
        actual_paths = set()

        for path in SNAPSHOT.rglob("*"):
            self.assertFalse(path.is_symlink(), str(path))
            if path.is_file() and path.name != ".DS_Store":
                actual_paths.add(path.relative_to(SNAPSHOT).as_posix())

        self.assertEqual(actual_paths, set(records))

        for name, expected in records.items():
            path = SNAPSHOT / name
            self.assertTrue(path.is_file(), name)
            self.assertEqual(
                hashlib.sha256(path.read_bytes()).hexdigest(),
                expected,
                name,
            )

    def test_manifest_allowlist_ignores_extra_canonical_root_assets(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            selected = source / "index.html"
            selected.write_text("<html>approved</html>", encoding="utf-8")

            extra = source / "assets/rdt-offline-runtime/legacy"
            extra.mkdir(parents=True)
            (extra / "runtime.wasm").write_bytes(b"not-an-Alpha-allowlist-entry")

            expected = hashlib.sha256(selected.read_bytes()).hexdigest()
            records = self.refresher.verify_manifest_sources(
                source,
                {"index.html": expected},
            )

            self.assertEqual(records, {"index.html": expected})

    def test_complete_source_tree_fingerprint_includes_unlisted_assets(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / "index.html").write_text("V70", encoding="utf-8")

            before = self.refresher.git_tree_sha1(source)

            extra = source / "assets/rdt-offline-runtime"
            extra.mkdir(parents=True)
            (extra / "legacy.wasm").write_bytes(b"runtime-asset")

            after = self.refresher.git_tree_sha1(source)

            self.assertRegex(before, r"^[0-9a-f]{40}$")
            self.assertRegex(after, r"^[0-9a-f]{40}$")
            self.assertNotEqual(before, after)

    def test_source_tree_fingerprint_matches_git_tree_object_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary)
            source = repository / "alpha_testing"
            nested = source / "assets/rdt-offline-runtime/legacy"
            nested.mkdir(parents=True)

            (source / "index.html").write_text(
                "<html>V70</html>", encoding="utf-8"
            )
            (source / ".assetsignore").write_text(
                "build-cache", encoding="utf-8"
            )
            (nested / "runtime.wasm").write_bytes(
                b"runtime-payload"
            )

            executable = source / "verify-runtime.sh"
            executable.write_text(
                "#!/bin/sh\\nexit 0\\n", encoding="utf-8"
            )
            executable.chmod(0o755)

            subprocess.run(
                ["/usr/bin/git", "init", "--quiet", str(repository)],
                check=True,
            )
            subprocess.run(
                [
                    "/usr/bin/git", "-C", str(repository),
                    "add", "--", "alpha_testing",
                ],
                check=True,
            )

            root_tree = subprocess.run(
                ["/usr/bin/git", "-C", str(repository), "write-tree"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

            expected = subprocess.run(
                [
                    "/usr/bin/git", "-C", str(repository),
                    "rev-parse", f"{root_tree}:alpha_testing",
                ],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

            actual = self.refresher.git_tree_sha1(source)

            self.assertRegex(actual, r"^[0-9a-f]{40}$")
            self.assertEqual(actual, expected)

    def test_provenance_matches_manifest_without_hardcoding_a_build(self):
        provenance = self.provenance
        records = self.manifest["alpha_source_files"]
        locale_count = sum(
            name.startswith("locales/") and name.lower().endswith(".json")
            for name in records
        )

        self.assertEqual(
            provenance["schema"],
            "rdt-voice-embedded-source-provenance-v1",
        )
        self.assertEqual(
            provenance["source_repository"],
            "RolanDorisTech/rdt-voice",
        )
        self.assertRegex(
            provenance["source_commit"],
            r"^[0-9a-f]{40,64}$",
        )
        self.assertRegex(
            provenance["source_site_tree"],
            r"^[0-9a-f]{40,64}$",
        )
        self.assertEqual(
            provenance["source_commit_scope"],
            "originating-upstream-revision-only; "
            "current working tree identity is source_site_tree",
        )
        self.assertEqual(
            provenance["snapshot_path"],
            "rdt_connect/vendor/rdt-voice-embedded-source",
        )
        self.assertEqual(
            provenance["source_build_label"],
            self.manifest["source_build_label"],
        )
        self.assertEqual(
            provenance["product_version"],
            self.manifest["product_version"],
        )
        self.assertEqual(provenance["file_count"], len(records))
        self.assertEqual(provenance["locale_file_count"], locale_count)
        self.assertEqual(
            provenance["source_inventory_sha256"],
            inventory_fingerprint(records),
        )

    def test_generator_uses_snapshot_not_live_standalone_site(self):
        self.assertIn(
            'connect / "vendor/rdt-voice-embedded-source"',
            self.generator_text,
        )
        self.assertNotIn('else repo / "site"', self.generator_text)
        self.assertIn("validate_source_provenance", self.generator_text)

    def test_all_consumers_validate_dynamic_source_identity_and_provenance(self):
        old_label = (
            "dev13-alpha-r99-v63-settings-privacy-i18n-"
            "20261207-041340-0b9940a492"
        )
        consumers = (
            self.generator_text,
            self.verifier_text,
            self.preparer_text,
            self.checker_text,
        )

        for source in consumers:
            self.assertNotIn(old_label, source)
            self.assertIn("source_build_label", source)
            self.assertIn("source_inventory_sha256", source)

        self.assertIn(
            'vendor/rdt-voice-embedded-source',
            self.generator_text,
        )
        self.assertIn(
            'vendor/rdt-voice-embedded-source',
            self.preparer_text,
        )
        self.assertIn(
            'vendor/rdt-voice-embedded-source',
            self.checker_text,
        )
        self.assertNotIn(
            'path.join(connectRoot, "..", "site")',
            self.preparer_text,
        )
        self.assertNotIn(
            'path.join(base, "..", "site")',
            self.checker_text,
        )

    def test_consumers_do_not_pin_current_source_inventory_counts(self):
        fixed_count_patterns = (
            r"(?:len\([^)]*\)|Object\.keys\([^)]*\)\.length)"
            r"\s*!={1,2}\s*(?:65|52|7|82)\b",
            r"\b(?:locale_count|localeCount|sourceLocaleCount|"
            r"embeddedLocales|alphaLocaleCount)\s*!={1,2}\s*"
            r"(?:65|52|7|82)\b",
        )

        consumers = (
            self.generator_text,
            self.verifier_text,
            self.preparer_text,
            self.checker_text,
        )
        for source in consumers:
            for pattern in fixed_count_patterns:
                self.assertIsNone(re.search(pattern, source), pattern)

    def test_all_consumers_use_canonical_nul_newline_fingerprint(self):
        self.assertIn(
            r'f"{name}\0{alpha[name]}\n"',
            self.generator_text,
        )
        self.assertIn(
            r'f"{name}\0{records[name]}\n"',
            self.verifier_text,
        )
        self.assertIn(
            r'`${name}\0${records[name]}\n`',
            self.preparer_text,
        )
        self.assertIn(
            r'`${name}\0${records[name]}\n`',
            self.checker_text,
        )

    def test_readme_explains_independent_update_cadence(self):
        text = README.read_text(encoding="utf-8")
        normalized = " ".join(text.split())

        self.assertIn(
            "Embedded RDT Voice web client and update cadence",
            text,
        )
        self.assertIn("does not automatically replace", normalized)
        self.assertIn("updated", normalized)
        self.assertIn("manifest fingerprints", normalized)


    def test_macos_packagers_default_to_pinned_vendor_snapshot(self):
        expected = (
            'VOICE_WEB_SOURCE="${RDT_VOICE_WEB_SOURCE:-'
            '$SCRIPT_DIR/../vendor/rdt-voice-embedded-source}"'
        )

        for name in (
            "prepare-macos-bundle.sh",
            "prepare-macos-bundle-preserve.sh",
        ):
            with self.subTest(packager=name):
                text = (
                    CONNECT / "scripts" / name
                ).read_text(encoding="utf-8")
                self.assertIn(expected, text)
                self.assertNotIn(
                    'VOICE_WEB_SOURCE="$HOME/dev/rdt-voice/alpha_testing"',
                    text,
                )

        self.assertIn(
            "vendor/rdt-voice-embedded-source",
            self.preparer_text,
        )

    def test_macos_packagers_use_provenance_verified_vendored_source(self):
        for name in (
            "prepare-macos-bundle.sh",
            "prepare-macos-bundle-preserve.sh",
        ):
            with self.subTest(packager=name):
                source = (
                    CONNECT / "scripts" / name
                ).read_text(encoding="utf-8")
                self.assertIn(
                    'VOICE_WEB_SOURCE="${RDT_VOICE_WEB_SOURCE:-'
                    '$SCRIPT_DIR/../vendor/rdt-voice-embedded-source}"',
                    source,
                )
                self.assertIn("verify-alpha-r99-staging.py", source)
                self.assertNotIn("refresh-alpha-source-manifest.py", source)
                self.assertNotIn('"$SCRIPT_DIR/verify-alpha-staging.py"', source)
                self.assertIn(
                    '"$VOICE_WEB_SOURCE" "$WEB" "$WEB/assets"',
                    source,
                )


    def test_post_promotion_resource_checks_use_pinned_vendor_snapshot(self):
        wrapper = (
            CONNECT / "scripts" / "prepare-custom-dmg-resources.sh"
        ).read_text(encoding="utf-8")
        preparer = PREPARER.read_text(encoding="utf-8")
        generator = (
            CONNECT / "scripts" / "generate-embedded-rdt-voice.py"
        ).read_text(encoding="utf-8")

        self.assertIn(
            '/usr/bin/env -u RDT_VOICE_WEB_SOURCE '
            'node "$SCRIPT_DIR/check-embedded-rdt-voice.mjs"',
            wrapper,
        )
        self.assertIn("delete checkerEnv.RDT_VOICE_WEB_SOURCE;", preparer)
        self.assertIn("env: checkerEnv,", preparer)
        self.assertIn(
            'post_env.pop("RDT_VOICE_WEB_SOURCE", None)',
            generator,
        )
        self.assertNotIn(
            'post_env["RDT_VOICE_WEB_SOURCE"] = str(source)',
            generator,
        )
        self.assertIn(
            'staged_env["RDT_VOICE_WEB_SOURCE"] = str(source)',
            generator,
        )

    def test_vendored_source_is_exempt_from_git_eol_rewriting(self):
        attributes = Path(__file__).resolve().parents[2] / ".gitattributes"
        self.assertTrue(attributes.is_file())
        rules = attributes.read_text(encoding="utf-8").splitlines()
        self.assertIn(
            "/rdt_connect/vendor/rdt-voice-embedded-source/** -text",
            rules,
        )

if __name__ == "__main__":
    unittest.main(verbosity=2)
