from __future__ import annotations

import ast
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
BUILDER = SCRIPTS / "build-custom-dmg.py"
HELPER = SCRIPTS / "dedupe-macos-mlx-dylibs.py"

NAMES = ("libmlx.dylib", "libjaccl.dylib")
PAYLOADS = {
    "libmlx.dylib": b"RDT MLX future symlink fixture\n" * 64,
    "libjaccl.dylib": b"RDT JACCL future symlink fixture\n" * 64,
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_fixture(root: Path, mismatch: bool = False) -> Path:
    internal = root / "Contents" / "Resources" / "rdt_voice_backend" / "_internal"
    nested = internal / "mlx" / "lib"
    nested.mkdir(parents=True)

    for name in NAMES:
        (internal / name).write_bytes(PAYLOADS[name])
        data = PAYLOADS[name]
        if mismatch and name == "libjaccl.dylib":
            data += b"INTENTIONALLY DIFFERENT"
        (nested / name).write_bytes(data)

    return internal


def run_helper(internal: Path, *extra: str):
    return subprocess.run(
        [sys.executable, str(HELPER), str(internal), *extra],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def ast_strings(node):
    return {
        item.value
        for item in ast.walk(node)
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    }


def ast_identifiers(node):
    return {
        item.id.lower()
        for item in ast.walk(node)
        if isinstance(item, ast.Name)
    }


def find_builder_commands():
    source = BUILDER.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(BUILDER))
    ditto = []
    normalize = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Name) or node.func.id != "run":
            continue
        if not node.args or not isinstance(node.args[0], (ast.List, ast.Tuple)):
            continue

        command = node.args[0]
        values = ast_strings(command)

        if any("dedupe-macos-mlx-dylibs.py" in value for value in values):
            normalize.append((node, command))

        if len(command.elts) < 5:
            continue

        if "ditto" not in ast.unparse(command.elts[0]).lower():
            continue

        if not {"--rsrc", "--extattr", "--acl"}.issubset(values):
            continue

        source_expr = command.elts[-2]
        destination_expr = command.elts[-1]
        terms = (
            ast_identifiers(source_expr)
            | ast_strings(source_expr)
            | ast_identifiers(destination_expr)
            | ast_strings(destination_expr)
        )

        app_hint = any(
            "app" in term.lower() or "bundle" in term.lower()
            for term in terms
        )
        stage_hint = any(
            "stage" in term.lower()
            for term in (
                ast_identifiers(destination_expr)
                | ast_strings(destination_expr)
            )
        )

        if app_hint and stage_hint:
            ditto.append((node, command))

    return ditto, normalize


class CustomDmgMlxDylibDedupTests(unittest.TestCase):
    def test_identical_dylibs_become_nested_relative_symlinks(self):
        with tempfile.TemporaryDirectory(prefix="rdt-mlx-stage-test-") as temp:
            internal = make_fixture(Path(temp))
            result = run_helper(internal)

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            for name in NAMES:
                top = internal / name
                nested = internal / "mlx" / "lib" / name

                self.assertTrue(top.is_file())
                self.assertFalse(top.is_symlink())
                self.assertTrue(nested.is_symlink())
                self.assertEqual(nested.readlink().as_posix(), f"../../{name}")
                self.assertEqual(nested.resolve(strict=True), top.resolve(strict=True))
                self.assertEqual(
                    digest(top),
                    hashlib.sha256(PAYLOADS[name]).hexdigest(),
                )

            verify = run_helper(internal, "--verify-only")
            self.assertEqual(
                verify.returncode,
                0,
                verify.stdout + verify.stderr,
            )

    def test_mismatched_dylibs_are_rejected_without_partial_changes(self):
        with tempfile.TemporaryDirectory(prefix="rdt-mlx-stage-mismatch-") as temp:
            internal = make_fixture(Path(temp), mismatch=True)

            before = {
                item.relative_to(internal).as_posix(): digest(item)
                for item in internal.rglob("*.dylib")
                if item.is_file()
            }

            result = run_helper(internal)
            self.assertNotEqual(result.returncode, 0)

            after = {
                item.relative_to(internal).as_posix(): digest(item)
                for item in internal.rglob("*.dylib")
                if item.is_file()
            }

            self.assertEqual(before, after)
            self.assertFalse(
                any(item.is_symlink() for item in internal.rglob("*.dylib"))
            )

    def test_custom_builder_normalizes_after_staging_copy(self):
        ditto, normalize = find_builder_commands()

        self.assertEqual(len(ditto), 1, "expected one app-to-staging ditto copy")
        self.assertEqual(len(normalize), 1, "expected one dylib normalization call")

        copy_node, copy_command = ditto[0]
        normalize_node, normalize_command = normalize[0]

        self.assertGreater(
            normalize_node.lineno,
            copy_node.end_lineno,
            "normalization must run after the app is copied into staging",
        )

        self.assertEqual(len(normalize_command.elts), 3)

        helper_values = ast_strings(normalize_command)
        self.assertTrue(
            any("dedupe-macos-mlx-dylibs.py" in value for value in helper_values)
        )

        destination = copy_command.elts[-1]
        normalize_argument = normalize_command.elts[2]

        embedded_path_calls = []
        for item in ast.walk(normalize_argument):
            if not isinstance(item, ast.Call):
                continue

            function = item.func
            if not isinstance(function, ast.Attribute) or function.attr != "Path":
                continue

            importer = function.value
            if not isinstance(importer, ast.Call):
                continue
            if not isinstance(importer.func, ast.Name):
                continue
            if importer.func.id != "__import__":
                continue
            if not importer.args or not isinstance(importer.args[0], ast.Constant):
                continue
            if importer.args[0].value != "pathlib":
                continue
            if not item.args:
                continue

            if ast.dump(item.args[0], include_attributes=False) == ast.dump(
                destination, include_attributes=False
            ):
                embedded_path_calls.append(item)


        self.assertEqual(
            len(embedded_path_calls),
            1,
            "helper must derive its target from the actual staged app destination",
        )

        helper_path_parts = ast_strings(normalize_argument)
        self.assertTrue(
            {
                "Contents",
                "Resources",
                "rdt_voice_backend",
                "_internal",
            }.issubset(helper_path_parts)
        )

    def test_builder_helper_is_not_run_before_app_copy(self):
        ditto, normalize = find_builder_commands()
        self.assertEqual(len(ditto), 1)
        self.assertEqual(len(normalize), 1)
        self.assertGreater(normalize[0][0].lineno, ditto[0][0].end_lineno)


    def test_main_does_not_load_local_sys_before_binding(self):
        tree = ast.parse(BUILDER.read_text(encoding="utf-8"))
        mains = [
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "main"
        ]
        self.assertEqual(len(mains), 1)

        def current_scope_nodes(root):
            pending = [root]
            while pending:
                node = pending.pop()
                yield node
                for child in ast.iter_child_nodes(node):
                    if child is not root and isinstance(
                        child,
                        (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda),
                    ):
                        continue
                    pending.append(child)

        nodes = list(current_scope_nodes(mains[0]))
        binding_lines = []

        for node in nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    if bound == "sys":
                        binding_lines.append(node.lineno)
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    bound = alias.asname or alias.name
                    if bound == "sys":
                        binding_lines.append(node.lineno)
            elif isinstance(node, ast.Name) and node.id == "sys":
                if isinstance(node.ctx, (ast.Store, ast.Param)):
                    binding_lines.append(node.lineno)
            elif isinstance(node, ast.ExceptHandler) and node.name == "sys":
                binding_lines.append(node.lineno)

        if not binding_lines:
            return

        first_binding = min(binding_lines)
        early_loads = [
            node for node in nodes
            if isinstance(node, ast.Name)
            and node.id == "sys"
            and isinstance(node.ctx, ast.Load)
            and node.lineno < first_binding
        ]
        self.assertEqual(
            early_loads,
            [],
            "main() reads local sys before its local binding",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
