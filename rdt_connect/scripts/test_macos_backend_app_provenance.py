#!/usr/bin/env python3
"""Regression tests for macOS Tauri app-copy backend provenance.

These tests exercise the real verify-app-copy CLI against a minimal, synthetic
PyInstaller resource tree and its explicitly allowed Tauri materializations.
No application build, resource promotion, or canonical Voice source is needed.
"""

from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HELPER = Path(__file__).with_name("verify-macos-backend-provenance.py")
BUILD_ID = "1D55"


class BackendAppCopyProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rdt-app-provenance-test-")
        self.root = Path(self.temp.name)
        self.source = self.root / "canonical-backend.py"
        self.patcher = self.root / "connect-patcher.py"
        self.staged = self.root / "staged-server.py"
        self.source_resource = self.root / "source-resources"
        self.app_resource = self.root / "app-resources"

        self.source.write_text(
            "print('canonical backend fixture')\n", encoding="utf-8"
        )
        self.patcher.write_text(
            "import shutil, sys\nshutil.copyfile(sys.argv[1], sys.argv[2])\n",
            encoding="utf-8",
        )
        subprocess.run(
            [sys.executable, str(self.patcher), str(self.source), str(self.staged)],
            check=True,
        )
        self._create_source_resource_tree()
        self._create_source_manifest()
        self._materialize_tauri_app_copy()

    def tearDown(self):
        self.temp.cleanup()

    def _write(self, relative, payload, mode=0o644):
        path = self.source_resource / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        path.chmod(mode)
        return path

    def _create_source_resource_tree(self):
        executable = self._write(
            "rdt_voice_backend", b"frozen backend executable fixture", 0o755
        )
        executable.chmod(0o755)

        python_root = "_internal/Python.framework/Versions/3.14"
        self._write(
            f"{python_root}/Python",
            b"canonical embedded Python runtime fixture",
            0o755,
        )
        self._write(
            f"{python_root}/Resources/Info.plist",
            b"<?xml version='1.0'?><plist><dict/></plist>\n",
        )
        self._write(
            "_internal/mlx/lib/libmlx.dylib",
            b"canonical MLX dylib fixture",
            0o755,
        )
        self._write(
            "_internal/mlx/lib/libjaccl.dylib",
            b"canonical JACCL dylib fixture",
            0o755,
        )
        self._write(
            "_internal/mlx/mlx.metallib",
            b"canonical MLX metallib fixture",
        )

        links = {
            "_internal/Python": "Python.framework/Versions/3.14/Python",
            "_internal/Python.framework/Python": "Versions/Current/Python",
            "_internal/Python.framework/Resources": "Versions/Current/Resources",
            "_internal/Python.framework/Versions/Current": "3.14",
            "_internal/libmlx.dylib": "mlx/lib/libmlx.dylib",
            "_internal/libjaccl.dylib": "mlx/lib/libjaccl.dylib",
            "_internal/mlx.metallib": "mlx/mlx.metallib",
            "_internal/mlx/lib/mlx.metallib": "../mlx.metallib",
        }
        for relative, target in links.items():
            link = self.source_resource / relative
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(target)

    def _run(self, action, resource_dir, expected=0, extra=()):
        command = [
            sys.executable,
            str(HELPER),
            action,
            "--resource-dir",
            str(resource_dir),
            "--source",
            str(self.source),
            "--patcher",
            str(self.patcher),
        ]
        if action == "create":
            command.extend(["--staged", str(self.staged)])
        if action == "verify-app-copy":
            command.extend(["--source-resource-dir", str(self.source_resource)])
        command.extend(extra)
        env = os.environ.copy()
        env["RDT_BUILD_ID"] = BUILD_ID
        result = subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        )
        self.assertEqual(
            result.returncode,
            expected,
            "Unexpected provenance command result:\n" + result.stdout,
        )
        return result.stdout

    def _create_source_manifest(self):
        output = self._run("create", self.source_resource)
        self.assertIn("PASS: Connect backend provenance manifest created.", output)
        self.assertTrue(
            (self.source_resource / "rdt_connect_backend_provenance.json").is_file()
        )

    def _materialize_tauri_app_copy(self):
        shutil.copytree(
            self.source_resource,
            self.app_resource,
            symlinks=True,
        )

        # Tauri materializes these two Python file aliases as regular files.
        python_canonical = (
            "_internal/Python.framework/Versions/3.14/Python"
        )
        for alias in ("_internal/Python", "_internal/Python.framework/Python"):
            target = self.app_resource / alias
            target.unlink()
            shutil.copy2(self.app_resource / python_canonical, target)

        # Tauri omits these two source directory symlinks while retaining the
        # canonical framework directory tree and resources.
        for alias in (
            "_internal/Python.framework/Resources",
            "_internal/Python.framework/Versions/Current",
        ):
            (self.app_resource / alias).unlink()

        # Tauri materializes top-level MLX dylib aliases and retains relative
        # links from the nested MLX directory back to those top-level files.
        for top_alias, nested_source, nested_alias in (
            (
                "_internal/libmlx.dylib",
                "_internal/mlx/lib/libmlx.dylib",
                "_internal/mlx/lib/libmlx.dylib",
            ),
            (
                "_internal/libjaccl.dylib",
                "_internal/mlx/lib/libjaccl.dylib",
                "_internal/mlx/lib/libjaccl.dylib",
            ),
        ):
            top = self.app_resource / top_alias
            top.unlink()
            shutil.copy2(self.source_resource / nested_source, top)
            nested = self.app_resource / nested_alias
            nested.unlink()
            nested.symlink_to("../../" + Path(top_alias).name)

    def _verify_app(self, app_resource=None, expected=0, build_id=BUILD_ID):
        target = app_resource or self.app_resource
        env = os.environ.copy()
        env["RDT_BUILD_ID"] = build_id
        command = [
            sys.executable,
            str(HELPER),
            "verify-app-copy",
            "--resource-dir",
            str(target),
            "--source-resource-dir",
            str(self.source_resource),
            "--source",
            str(self.source),
            "--patcher",
            str(self.patcher),
        ]
        result = subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        )
        self.assertEqual(
            result.returncode,
            expected,
            "Unexpected app-copy provenance result:\n" + result.stdout,
        )
        return result.stdout

    def test_accepts_exact_tauri_materialization(self):
        output = self._verify_app()
        self.assertIn(
            "PASS: app-copy provenance verified against the immutable source manifest.",
            output,
        )
        self.assertIn("Explicitly verified Tauri/MLX transformations: 8", output)

    def test_rejects_nonidentical_app_manifest(self):
        manifest = self.app_resource / "rdt_connect_backend_provenance.json"
        manifest.write_bytes(manifest.read_bytes() + b" ")
        output = self._verify_app(expected=1)
        self.assertIn(
            "App-copy provenance manifest is not byte-identical",
            output,
        )

    def test_rejects_unexpected_app_resource(self):
        (self.app_resource / "unexpected-runtime-file").write_bytes(b"unexpected")
        output = self._verify_app(expected=1)
        self.assertIn("App-copy resource inventory differs", output)

    def test_rejects_modified_materialized_python_runtime_alias(self):
        (self.app_resource / "_internal/Python").write_bytes(b"tampered runtime")
        output = self._verify_app(expected=1)
        self.assertIn("Materialized Python alias differs", output)

    def test_rejects_wrong_nested_mlx_dylib_link(self):
        alias = self.app_resource / "_internal/mlx/lib/libmlx.dylib"
        alias.unlink()
        alias.symlink_to("../../libjaccl.dylib")
        output = self._verify_app(expected=1)
        self.assertIn("App MLX dylib has an unexpected nested alias", output)

    def test_rejects_wrong_metallib_alias_target(self):
        alias = self.app_resource / "_internal/mlx.metallib"
        alias.unlink()
        alias.symlink_to("mlx/../mlx/mlx.metallib")
        output = self._verify_app(expected=1)
        self.assertIn("App-copy resource inventory differs outside", output)

    def test_rejects_source_and_app_resource_roots_that_overlap(self):
        output = self._verify_app(app_resource=self.source_resource, expected=1)
        self.assertIn(
            "Source and app-copy resource roots must be separate directories",
            output,
        )

    def test_rejects_mismatched_outer_build_identity(self):
        output = self._verify_app(expected=1, build_id="1D56")
        self.assertIn("Backend provenance build identity is missing or mismatched", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
