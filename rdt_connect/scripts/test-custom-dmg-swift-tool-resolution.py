#!/usr/bin/env python3
"""Regression tests for explicit macOS SDK selection in the custom DMG builder."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
BUILDER_PATH = SCRIPT_DIR / "build-custom-dmg.py"

spec = importlib.util.spec_from_file_location(
    "rdt_custom_dmg_builder_sdk_test",
    BUILDER_PATH,
)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load custom DMG builder: {BUILDER_PATH}")

builder = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = builder
spec.loader.exec_module(builder)


class SwiftSDKResolutionTests(unittest.TestCase):
    def test_passes_resolved_macos_sdk_to_swift(self) -> None:
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            if command == [
                "/usr/bin/xcrun",
                "--sdk",
                "macosx",
                "--show-sdk-path",
            ]:
                return subprocess.CompletedProcess(
                    command,
                    0,
                    stdout="/Mock/MacOSX.sdk\n",
                    stderr="",
                )
            if command == [
                "/usr/bin/xcrun",
                "--sdk",
                "macosx",
                "--find",
                "swift",
            ]:
                return subprocess.CompletedProcess(
                    command,
                    0,
                    stdout="/Mock/Toolchain/usr/bin/swift\n",
                    stderr="",
                )
            return subprocess.CompletedProcess(
                command,
                0,
                stdout="",
                stderr="",
            )

        with mock.patch("os.path.isfile", return_value=True):
            with mock.patch("os.path.isdir", return_value=True):
                with mock.patch("os.access", return_value=True):
                    with mock.patch("subprocess.run", side_effect=fake_run):
                        with mock.patch(
                            "builtins.print"
                        ):
                            builder.run(["swift", "helper.swift", "guide.html"])

        self.assertEqual(len(calls), 3)
        self.assertEqual(
            calls[2],
            [
                "/Mock/Toolchain/usr/bin/swift",
                "-sdk",
                "/Mock/MacOSX.sdk",
                "helper.swift",
                "guide.html",
            ],
        )

    def test_stops_if_macos_sdk_cannot_be_resolved(self) -> None:
        command = [
            "/usr/bin/xcrun",
            "--sdk",
            "macosx",
            "--show-sdk-path",
        ]

        with mock.patch("os.path.isfile", return_value=True):
            with mock.patch("os.access", return_value=True):
                with mock.patch(
                    "subprocess.run",
                    return_value=subprocess.CompletedProcess(
                        command,
                        1,
                        stdout="",
                        stderr="macOS SDK not found",
                    ),
                ):
                    with self.assertRaisesRegex(
                        RuntimeError,
                        "Could not resolve a valid macOS SDK",
                    ):
                        builder.run(["swift", "--version"])

    def test_stops_if_xcrun_is_missing(self) -> None:
        with mock.patch("os.path.isfile", return_value=False):
            with self.assertRaisesRegex(
                RuntimeError,
                "macOS xcrun is unavailable",
            ):
                builder.run(["swift", "--version"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
