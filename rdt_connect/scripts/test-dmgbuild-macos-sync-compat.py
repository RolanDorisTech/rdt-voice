#!/usr/bin/env python3
"""Test the macOS sync compatibility path used by the custom DMG builder."""

from __future__ import annotations

import importlib.util
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
BUILDER = SCRIPT_DIR / "build-custom-dmg.py"
SYNC_SOURCE = SCRIPT_DIR / "dmgbuild-macos-sync-compat.sh"

spec = importlib.util.spec_from_file_location(
    "rdt_dmgbuild_sync_test_builder",
    BUILDER,
)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load builder: {BUILDER}")

builder = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = builder
spec.loader.exec_module(builder)


class DmgbuildSyncCompatTests(unittest.TestCase):
    def test_dmgbuild_receives_tool_local_sync_shim_first_on_path(self) -> None:
        self.assertTrue(SYNC_SOURCE.is_file())

        with tempfile.TemporaryDirectory(prefix="rdt-dmgbuild-sync-test-") as temp:
            tooling_root = Path(temp) / "dmg-custom-tooling-1D55"
            fake_dmgbuild = tooling_root / "dmgbuild-venv" / "bin" / "dmgbuild"
            fake_dmgbuild.parent.mkdir(parents=True)
            fake_dmgbuild.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

            calls = []

            def fake_run(command, **kwargs):
                calls.append((command, kwargs))
                return subprocess.CompletedProcess(command, 0)

            with mock.patch("subprocess.run", side_effect=fake_run):
                with mock.patch("builtins.print"):
                    builder.run(
                        [
                            str(fake_dmgbuild),
                            "-s",
                            "settings.py",
                            "RDT Connect Test",
                            "output.dmg",
                        ]
                    )

            self.assertEqual(len(calls), 1)

            command, kwargs = calls[0]
            self.assertEqual(command[0], str(fake_dmgbuild))
            self.assertTrue(kwargs.get("check"))

            child_path = kwargs["env"]["PATH"].split(os.pathsep)[0]
            expected_compat = tooling_root / "compat-bin"

            self.assertEqual(Path(child_path).resolve(), expected_compat.resolve())

            shim = expected_compat / "sync"
            self.assertTrue(shim.is_file())
            self.assertEqual(shim.read_bytes(), SYNC_SOURCE.read_bytes())
            self.assertTrue(shim.stat().st_mode & stat.S_IXUSR)

    def test_hdiutil_uses_absolute_macos_tool_when_path_lookup_fails(self) -> None:
        calls = []

        def fake_run(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0)

        with mock.patch("shutil.which", return_value=None):
            with mock.patch("subprocess.run", side_effect=fake_run):
                with mock.patch("builtins.print"):
                    builder.run(["hdiutil", "verify", "candidate.dmg"])

        self.assertEqual(len(calls), 1)
        command, kwargs = calls[0]
        self.assertEqual(command[0], "/usr/bin/hdiutil")
        self.assertTrue(kwargs.get("check"))

        path_entries = kwargs["env"]["PATH"].split(os.pathsep)
        for required in ("/usr/bin", "/bin", "/usr/sbin", "/sbin"):
            self.assertIn(required, path_entries)

    def test_native_hdiutil_verify_help_runs_through_builder(self) -> None:
        # macOS hdiutil uses the verb-specific -help option, not --help.
        # This exercises actual system-tool resolution through builder.run().
        builder.run(["hdiutil", "verify", "-help"])

    def test_builder_cleanup_uses_resolved_hdiutil_and_preserves_primary_error(self) -> None:
        builder_source = Path(builder.__file__).read_text(encoding="utf-8")

        self.assertIn(
            'run(["hdiutil", "detach", str(mount), "-quiet"])',
            builder_source,
        )
        self.assertIn(
            "active_exception = sys.exc_info()[0] is not None",
            builder_source,
        )
        self.assertNotIn(
            'subprocess.run(["hdiutil", "detach", str(mount), "-quiet"]',
            builder_source,
        )

    def test_shim_rejects_unexpected_arguments(self) -> None:
        result = subprocess.run(
            ["/bin/sh", str(SYNC_SOURCE), "unexpected"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        self.assertEqual(result.returncode, 64)

    def test_shim_rejects_nonexistent_mount_point(self) -> None:
        result = subprocess.run(
            [
                "/bin/sh",
                str(SYNC_SOURCE),
                "--file-system",
                "/rdt-test-path-that-does-not-exist",
            ],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        self.assertEqual(result.returncode, 66)


if __name__ == "__main__":
    unittest.main(verbosity=2)
