#!/usr/bin/env python3
"""Regression tests for RDT Connect native artifact provenance."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[3]
HELPER = ROOT / "rdt_connect" / "scripts" / "native_build_artifact.py"

SPEC = importlib.util.spec_from_file_location("native_build_artifact", HELPER)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Could not load native artifact provenance helper.")

MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
CHECK_RUST_TARGET_ENVIRONMENT = MODULE._rust_target_environment


class NativeArtifactManifestTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)

        fixtures = {
            ".github/workflows/actions.lock": "pinned actions\n",
            ".github/workflows/windows-port-check.yml": "name: Windows\n",
            ".github/workflows/linux-port-check.yml": "name: Linux\n",
            ".github/scripts/build-helper.py": "BUILD_HELPER = 1\n",
            "rdt_connect/src-tauri/Cargo.lock": "cargo lock fixture\n",
            "rdt_connect/package-lock.json": '{"lockfileVersion": 3}\n',
            "rdt_connect/.nvmrc": "24\n",
            "rdt_connect/scripts/native_build_artifact.py": "fixture helper\n",
            "rdt_connect/src-tauri/capabilities/default.json": (
                '{"identifier":"main","permissions":["core:default"]}\n'
            ),
            "rdt_connect/src-tauri/gen/schemas/desktop-schema.json": (
                '{"schema":"desktop-v1"}\n'
            ),
            "rdt_connect/src-tauri/gen/schemas/mobile-schema.json": (
                '{"schema":"mobile-v1"}\n'
            ),
            "backend/source.py": "BACKEND_INPUT = 1\n",
            "site/_headers": "/ { X-Test: 1 }\n",
            "assets/fixture.txt": "asset input\n",
            "licenses/third-party/LICENSE": "license input\n",
        }

        for relative, contents in fixtures.items():
            destination = self.root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(contents.encode("utf-8"))

        self._git("init")
        self._git("config", "user.name", "RDT CI Test")
        self._git("config", "user.email", "rdt-ci-test@example.invalid")
        self._git(
            "add",
            "--",
            ".github",
            "rdt_connect",
            "backend",
            "site",
            "assets",
            "licenses",
        )
        self._git("commit", "-m", "artifact provenance fixture")
        self.source_snapshot_path = self.root / "native-source-snapshot.json"
        MODULE.create_source_snapshot(self.root, str(self.source_snapshot_path))

        output_dir = self.root / "rdt_connect/src-tauri/target/release"
        output_dir.mkdir(parents=True, exist_ok=True)
        self.artifact = output_dir / "rdt-connect-desktop.exe"
        self.artifact.write_bytes(b"native executable fixture bytes")
        self.manifest_path = output_dir / "rdt-connect-desktop.exe.manifest.json"

        self.metadata = {
            "platform": "windows",
            "architecture": "x64",
            "rust_target": "x86_64-pc-windows-msvc",
            "build_marker": "3A01",
            "kind": "native-compile-check-no-installer",
            "workflow_file": ".github/workflows/windows-port-check.yml",
        }
        self.expected = {
            "platform": "windows",
            "architecture": "x64",
            "rust_target": "x86_64-pc-windows-msvc",
            "build_marker": "3A01",
            "kind": "native-compile-check-no-installer",
        }
        self.toolchain = {
            "python": "Python fixture",
            "rustc": "rustc fixture",
            "cargo": "cargo fixture",
            "node": "node fixture",
            "npm": "npm fixture",
        }
        self.runner = {
            "runner_os": "Windows",
            "runner_arch": "X64",
            "image_os": "windows-test",
            "image_version": "image-test",
            "system": "Windows",
            "release": "fixture-release",
            "machine": "AMD64",
        }

        tool_patch = patch.object(
            MODULE,
            "_toolchain_versions",
            return_value=self.toolchain,
        )
        runner_patch = patch.object(
            MODULE,
            "_runner_identity",
            return_value=self.runner,
        )
        tool_patch.start()
        runner_patch.start()
        self.addCleanup(tool_patch.stop)
        self.addCleanup(runner_patch.stop)
        self.target_environment = {
            "rustc_host": self.expected["rust_target"],
            "installed_targets": [self.expected["rust_target"]],
            "native_host_required": self.expected["platform"] == "linux",
        }
        target_patch = patch.object(
            MODULE,
            "_rust_target_environment",
            return_value=self.target_environment,
        )
        target_patch.start()
        self.addCleanup(target_patch.stop)

        # GitHub Actions exports the real workflow SHA. This fixture uses
        # a separate temporary Git repository, so do not bind its manifest
        # to the enclosing workflow's commit.
        github_sha_patch = patch.dict(MODULE.os.environ, {"GITHUB_SHA": ""})
        github_sha_patch.start()
        self.addCleanup(github_sha_patch.stop)

        manifest = MODULE.create_manifest(
            self.root,
            str(self.artifact),
            self.metadata,
            str(self.source_snapshot_path),
        )
        MODULE.write_manifest(
            manifest,
            str(self.manifest_path),
            self.root,
        )

    def _git(self, *arguments):
        return subprocess.run(
            ["git", *arguments],
            cwd=str(self.root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    def _verify(self):
        return MODULE.verify_manifest(
            self.root,
            str(self.manifest_path),
            str(self.artifact),
            self.expected,
        )

    def test_matching_artifact_and_provenance_are_accepted(self):
        verified = self._verify()
        self.assertEqual(verified["schema"], MODULE.SCHEMA)
        self.assertEqual(verified["schema_version"], 2)
        self.assertEqual(verified["build"]["architecture"], "x64")
        self.assertEqual(
            verified["artifacts"][0]["sha256"],
            MODULE._hash_file(self.artifact),
        )

    def test_manifest_records_sorted_per_file_source_fingerprints(self):
        entries = self._manifest_source_entries()
        paths = [entry[0] for entry in entries]
        self.assertEqual(paths, sorted(paths))
        self.assertIn("backend/source.py", paths)
        self.assertEqual(
            MODULE._source_fingerprint_from_entries(entries),
            MODULE._source_fingerprint(self.root),
        )

    def _manifest_source_entries(self):
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        return manifest["source"]["source_fingerprint_entries"]

    def test_different_commit_invalidates_reuse_even_when_source_fingerprint_matches(self):
        self._git("commit", "--allow-empty", "-m", "different commit")
        with self.assertRaisesRegex(ValueError, "Commit SHA mismatch"):
            self._verify()

    def test_reuse_lineage_is_recorded_and_verified(self):
        metadata = dict(self.metadata)
        metadata.update({
            "reused_from_run_id": "12345",
            "reused_from_run_attempt": "2",
            "reused_from_artifact_id": "67890",
            "reused_from_artifact_name": "rdt-connect-windows-x64-compile-check-12345-2",
            "reused_from_manifest_sha256": "a" * 64,
            "reused_from_artifact_sha256": "b" * 64,
        })
        manifest = MODULE.create_manifest(
            self.root,
            str(self.artifact),
            metadata,
            str(self.source_snapshot_path),
        )
        MODULE.write_manifest(manifest, str(self.manifest_path), self.root)
        verified = self._verify()
        self.assertEqual(verified["reuse"]["run_id"], "12345")
        self.assertEqual(verified["reuse"]["run_attempt"], "2")
        self.assertEqual(verified["reuse"]["artifact_id"], "67890")
        self.assertEqual(verified["reuse"]["manifest_sha256"], "a" * 64)

    def test_incomplete_reuse_lineage_is_rejected(self):
        metadata = dict(self.metadata)
        metadata["reused_from_run_id"] = "12345"
        with self.assertRaisesRegex(ValueError, "Incomplete reused-artifact provenance"):
            MODULE.create_manifest(
                self.root,
                str(self.artifact),
                metadata,
                str(self.source_snapshot_path),
            )

    def test_tauri_generated_schemas_can_change_but_capability_inputs_cannot(self):
        desktop_schema = self.root / (
            "rdt_connect/src-tauri/gen/schemas/desktop-schema.json"
        )
        mobile_schema = self.root / (
            "rdt_connect/src-tauri/gen/schemas/mobile-schema.json"
        )
        capability = self.root / (
            "rdt_connect/src-tauri/capabilities/default.json"
        )

        snapshot = MODULE.load_and_verify_source_snapshot(
            self.root, str(self.source_snapshot_path)
        )
        source_paths = {
            entry[0] for entry in snapshot["source_fingerprint_entries"]
        }
        self.assertIn(
            "rdt_connect/src-tauri/capabilities/default.json",
            source_paths,
        )
        self.assertNotIn(
            "rdt_connect/src-tauri/gen/schemas/desktop-schema.json",
            source_paths,
        )
        self.assertNotIn(
            "rdt_connect/src-tauri/gen/schemas/mobile-schema.json",
            source_paths,
        )

        # Tauri legitimately rewrites generated schemas during native builds.
        desktop_schema.write_text(
            '{"schema":"desktop-v2","platform":"windows"}\n',
            encoding="utf-8",
        )
        mobile_schema.write_text(
            '{"schema":"mobile-v2","platform":"windows"}\n',
            encoding="utf-8",
        )
        MODULE.load_and_verify_source_snapshot(
            self.root, str(self.source_snapshot_path)
        )

        # Authoritative capability changes must still invalidate the snapshot.
        capability.write_text(
            '{"identifier":"main","permissions":["core:default","core:window:allow-set-title"]}\n',
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            ValueError,
            r"Tracked source changed after the prepared build snapshot: "
            r".*capabilities/default\.json",
        ):
            MODULE.load_and_verify_source_snapshot(
                self.root, str(self.source_snapshot_path)
            )

    def test_changed_working_tree_source_invalidates_reuse(self):
        source = self.root / "backend/source.py"
        source.write_bytes(b"BACKEND_INPUT = 2\n")
        with self.assertRaisesRegex(
            ValueError,
            r"Source fingerprint mismatch; changed tracked paths: "
            r"backend/source\.py \[expected mode=100644 sha256=[0-9a-f]{64} "
            r"bytes=18; current mode=100644 sha256=[0-9a-f]{64} bytes=18\]",
        ):
            self._verify()

    def test_changed_github_build_script_invalidates_reuse(self):
        source = self.root / ".github/scripts/build-helper.py"
        source.write_text("BUILD_HELPER = 2\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Source fingerprint mismatch"):
            self._verify()

    def test_modified_artifact_is_rejected(self):
        self.artifact.write_bytes(b"tampered executable")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self._verify()

    def test_wrong_architecture_is_rejected(self):
        self.expected["architecture"] = "ARM64"
        with self.assertRaisesRegex(ValueError, "Build metadata mismatch for architecture"):
            self._verify()

    def test_changed_toolchain_invalidates_reuse(self):
        different = dict(self.toolchain)
        different["rustc"] = "different rustc"
        with patch.object(MODULE, "_toolchain_versions", return_value=different):
            with self.assertRaisesRegex(ValueError, "Toolchain mismatch"):
                self._verify()

    def test_changed_runner_invalidates_reuse(self):
        different = dict(self.runner)
        different["image_version"] = "different-image"
        with patch.object(MODULE, "_runner_identity", return_value=different):
            with self.assertRaisesRegex(
                ValueError,
                r"Runner environment mismatch; differing fields: "
                r"image_version \[expected='image-test'; current='different-image'\]",
            ):
                self._verify()

    def test_linux_azure_to_aws_kernel_build_release_change_is_rejected(self):
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        manifest["runner"]["release"] = "7.0.0-1020-azure"
        self.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        current_runner = dict(self.runner)
        current_runner["release"] = "7.0.0-1018-aws"
        with patch.object(
            MODULE,
            "_runner_identity",
            return_value=current_runner,
        ):
            with self.assertRaisesRegex(
                ValueError,
                r"Runner environment mismatch; differing fields: "
                r"release \[expected='7\.0\.0-1020-azure'; "
                r"current='7\.0\.0-1018-aws'\]",
            ):
                self._verify()

    def test_malformed_fingerprint_inventory_is_rejected(self):
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        manifest["source"]["source_fingerprint_entries"][0][3] = "not-a-sha256"
        self.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "fingerprint digest is invalid"):
            self._verify()

    def test_source_snapshot_is_reused_for_manifest_after_unchanged_build(self):
        snapshot = json.loads(self.source_snapshot_path.read_text(encoding="utf-8"))
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(
            manifest["source"]["source_fingerprint_sha256"],
            snapshot["source_fingerprint_sha256"],
        )
        self.assertEqual(
            manifest["source"]["source_fingerprint_entries"],
            snapshot["source_fingerprint_entries"],
        )

    def test_tracked_build_mutation_after_snapshot_prevents_manifest(self):
        source = self.root / "backend/source.py"
        source.write_text("BACKEND_INPUT = 999\n", encoding="utf-8")
        with self.assertRaisesRegex(
            ValueError,
            r"Tracked source changed after the prepared build snapshot: "
            r"backend/source\.py",
        ):
            MODULE.create_manifest(
                self.root,
                str(self.artifact),
                self.metadata,
                str(self.source_snapshot_path),
            )

    def test_lockfile_mutation_after_snapshot_prevents_manifest(self):
        lockfile = self.root / "rdt_connect/src-tauri/Cargo.lock"
        lockfile.write_text("changed cargo lock\n", encoding="utf-8")
        with self.assertRaisesRegex(
            ValueError,
            r"Tracked source changed after the prepared build snapshot: "
            r"rdt_connect/src-tauri/Cargo\.lock",
        ):
            MODULE.create_manifest(
                self.root,
                str(self.artifact),
                self.metadata,
                str(self.source_snapshot_path),
            )

    def test_forged_snapshot_lockfile_digest_is_rejected(self):
        snapshot = json.loads(self.source_snapshot_path.read_text(encoding="utf-8"))
        snapshot["lockfiles"]["rdt_connect/src-tauri/Cargo.lock"] = "0" * 64
        self.source_snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        with self.assertRaisesRegex(
            ValueError,
            "Prepared source snapshot lockfile digest is inconsistent",
        ):
            MODULE.load_and_verify_source_snapshot(
                self.root,
                str(self.source_snapshot_path),
            )

    def test_snapshot_cli_captures_and_verifies_source_inputs(self):
        cli_snapshot = self.root / "cli-source-snapshot.json"
        snapshot_command = subprocess.run(
            [
                sys.executable,
                str(HELPER),
                "snapshot",
                "--repo-root",
                str(self.root),
                "--output",
                str(cli_snapshot),
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(snapshot_command.returncode, 0, snapshot_command.stderr)
        self.assertTrue(cli_snapshot.is_file())

        verify_command = subprocess.run(
            [
                sys.executable,
                str(HELPER),
                "verify-snapshot",
                "--repo-root",
                str(self.root),
                "--snapshot",
                str(cli_snapshot),
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(verify_command.returncode, 0, verify_command.stderr)
        self.assertIn("remains unchanged", verify_command.stdout)




class RustTargetEnvironmentTests(unittest.TestCase):
    def test_native_runner_host_mismatch_is_rejected(self):
        with patch.object(
            MODULE,
            "_capture_command",
            side_effect=[
                "rustc fixture\nhost: aarch64-unknown-linux-gnu",
                "x86_64-unknown-linux-gnu",
            ],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Native Rust host target mismatch",
            ):
                CHECK_RUST_TARGET_ENVIRONMENT(
                    "x86_64-unknown-linux-gnu",
                    require_native_host=True,
                )

    def test_missing_installed_target_is_rejected(self):
        with patch.object(
            MODULE,
            "_capture_command",
            side_effect=[
                "rustc fixture\nhost: x86_64-unknown-linux-gnu",
                "aarch64-unknown-linux-gnu",
            ],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Required Rust target is not installed",
            ):
                CHECK_RUST_TARGET_ENVIRONMENT(
                    "x86_64-unknown-linux-gnu",
                    require_native_host=True,
                )

    def test_matching_native_target_is_recorded(self):
        with patch.object(
            MODULE,
            "_capture_command",
            side_effect=[
                "rustc fixture\nhost: x86_64-unknown-linux-gnu",
                "x86_64-unknown-linux-gnu\naarch64-unknown-linux-gnu",
            ],
        ):
            result = CHECK_RUST_TARGET_ENVIRONMENT(
                "x86_64-unknown-linux-gnu",
                require_native_host=True,
            )
        self.assertEqual(result["rustc_host"], "x86_64-unknown-linux-gnu")
        self.assertEqual(
            result["installed_targets"],
            ["aarch64-unknown-linux-gnu", "x86_64-unknown-linux-gnu"],
        )
        self.assertTrue(result["native_host_required"])

    def test_windows_cross_target_only_requires_installation(self):
        with patch.object(
            MODULE,
            "_capture_command",
            side_effect=[
                "rustc fixture\nhost: aarch64-pc-windows-msvc",
                "x86_64-pc-windows-msvc",
            ],
        ):
            result = CHECK_RUST_TARGET_ENVIRONMENT(
                "x86_64-pc-windows-msvc",
                require_native_host=False,
            )
        self.assertEqual(result["rustc_host"], "aarch64-pc-windows-msvc")
        self.assertEqual(
            result["installed_targets"],
            ["x86_64-pc-windows-msvc"],
        )
        self.assertFalse(result["native_host_required"])


if __name__ == "__main__":
    unittest.main()
