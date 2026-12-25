from __future__ import annotations

import ast
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
VERIFY_SCRIPT = SCRIPTS / "verify-macos-updater-release.py"

spec = importlib.util.spec_from_file_location(
    "rdt_release_verifier_cargo_resolution_tests",
    VERIFY_SCRIPT,
)
if spec is None or spec.loader is None:
    raise RuntimeError("Could not import the release verifier.")

VERIFIER = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = VERIFIER
spec.loader.exec_module(VERIFIER)


def make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


class CargoToolResolutionTests(unittest.TestCase):
    def isolated_env(self, root: Path, **overrides) -> dict[str, str]:
        home = root / "isolated-home"
        home.mkdir(exist_ok=True)
        result = {
            "HOME": str(home),
            "CARGO_HOME": str(root / "isolated-cargo-home"),
            "RDT_CARGO_BIN": "",
            "PATH": "",
        }
        result.update(overrides)
        return result

    def test_explicit_override_has_priority(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cargo-override-") as temp:
            root = Path(temp)
            override = make_executable(root / "override" / "cargo")
            fallback = make_executable(
                root / "cargo-home" / "bin" / "cargo"
            )

            with patch.dict(
                os.environ,
                self.isolated_env(
                    root,
                    RDT_CARGO_BIN=str(override),
                    CARGO_HOME=str(root / "cargo-home"),
                ),
                clear=True,
            ):
                with patch.object(VERIFIER.shutil, "which", return_value=None):
                    result = VERIFIER.resolve_tool_command(
                        ["cargo", "test", "--locked"]
                    )

            self.assertEqual(
                result,
                [str(override), "test", "--locked"],
            )
            self.assertTrue(fallback.is_file())

    def test_cargo_home_bin_fallback(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cargo-home-") as temp:
            root = Path(temp)
            cargo = make_executable(root / "cargo-home" / "bin" / "cargo")

            with patch.dict(
                os.environ,
                self.isolated_env(root, CARGO_HOME=str(root / "cargo-home")),
                clear=True,
            ):
                with patch.object(VERIFIER.shutil, "which", return_value=None):
                    result = VERIFIER.resolve_tool_command(
                        ["cargo", "test", "--manifest-path", "Cargo.toml"]
                    )

            self.assertEqual(
                result,
                [str(cargo), "test", "--manifest-path", "Cargo.toml"],
            )

    def test_shutil_which_fallback(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cargo-path-") as temp:
            root = Path(temp)
            cargo = make_executable(root / "path-bin" / "cargo")

            with patch.dict(
                os.environ,
                self.isolated_env(root),
                clear=True,
            ):
                with patch.object(
                    VERIFIER.shutil,
                    "which",
                    return_value=str(cargo),
                ):
                    result = VERIFIER.resolve_tool_command(
                        ["cargo", "--version"]
                    )

            self.assertEqual(result, [str(cargo), "--version"])

    def test_cargo_proxy_symlink_path_is_preserved(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cargo-symlink-") as temp:
            root = Path(temp)
            proxy_target = make_executable(root / "rustup-proxy")
            cargo_link = root / "cargo-home" / "bin" / "cargo"
            cargo_link.parent.mkdir(parents=True)
            cargo_link.symlink_to(proxy_target)

            with patch.dict(
                os.environ,
                self.isolated_env(root, CARGO_HOME=str(root / "cargo-home")),
                clear=True,
            ):
                with patch.object(VERIFIER.shutil, "which", return_value=None):
                    result = VERIFIER.resolve_tool_command(["cargo", "test"])

            self.assertEqual(result[0], str(cargo_link))
            self.assertTrue(Path(result[0]).is_symlink())

    def test_non_cargo_command_is_unchanged(self):
        command = ["python3", "scripts/example.py", "--check"]
        self.assertEqual(VERIFIER.resolve_tool_command(command), command)

    def test_missing_cargo_fails_actionably(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cargo-missing-") as temp:
            root = Path(temp)

            with patch.dict(
                os.environ,
                self.isolated_env(root),
                clear=True,
            ):
                with patch.object(VERIFIER.shutil, "which", return_value=None):
                    with self.assertRaisesRegex(
                        RuntimeError,
                        "Cargo executable not found",
                    ):
                        VERIFIER.resolve_tool_command(["cargo", "test"])

    def test_run_visible_passes_command_through_resolver(self):
        tree = ast.parse(
            VERIFY_SCRIPT.read_text(encoding="utf-8"),
            filename=str(VERIFY_SCRIPT),
        )
        functions = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "run_visible"
        ]
        self.assertEqual(len(functions), 1)

        calls = [
            node for node in ast.walk(functions[0])
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "run"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "subprocess"
        ]
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].args)

        first_arg = calls[0].args[0]
        self.assertIsInstance(first_arg, ast.Call)
        self.assertIsInstance(first_arg.func, ast.Name)
        self.assertEqual(first_arg.func.id, "resolve_tool_command")
        self.assertEqual(len(first_arg.args), 1)
        self.assertIsInstance(first_arg.args[0], ast.Name)
        self.assertEqual(first_arg.args[0].id, "command")


if __name__ == "__main__":
    unittest.main(verbosity=2)
