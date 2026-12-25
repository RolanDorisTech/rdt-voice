#!/usr/bin/env python3
"""Cross-platform regression contract for RDT Connect private audio mode."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

BACKENDS = {
    "linux": (
        ROOT / "backend/linux/server.py",
        "run_in_threadpool",
    ),
    "windows": (
        ROOT / "backend/windows/server.py",
        "asyncio.to_thread",
    ),
}


def find_function(tree: ast.AST, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    matches = [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == name
    ]
    if len(matches) != 1:
        raise AssertionError(f"expected exactly one {name}(), found {len(matches)}")
    return matches[0]


def call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        return call_name(node.func)
    if isinstance(node, ast.Attribute):
        base = call_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def parameter_defaults(function: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, ast.AST | None]:
    positional = list(function.args.posonlyargs) + list(function.args.args)
    defaults: dict[str, ast.AST | None] = {
        arg.arg: None for arg in positional
    }
    aligned = [None] * (len(positional) - len(function.args.defaults))
    aligned.extend(function.args.defaults)
    for arg, value in zip(positional, aligned):
        defaults[arg.arg] = value

    for arg, value in zip(function.args.kwonlyargs, function.args.kw_defaults):
        defaults[arg.arg] = value
    return defaults


def form_defaults_false(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    default = parameter_defaults(function).get("private_mode")
    if not isinstance(default, ast.Call) or call_name(default) != "Form":
        return False
    return any(
        item.arg == "default"
        and isinstance(item.value, ast.Constant)
        and item.value.value is False
        for item in default.keywords
    )


def python_default_is_false(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    default = parameter_defaults(function).get("private_mode")
    return (
        isinstance(default, ast.Constant)
        and default.value is False
    )


def health_advertises_private_mode(health: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for node in ast.walk(health):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values):
            if (
                isinstance(key, ast.Constant)
                and key.value == "private_mode_no_save"
            ):
                return isinstance(value, ast.Constant) and value.value is True
    return False


def private_mode_branch_is_safe(
    worker: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    for node in ast.walk(worker):
        if not isinstance(node, ast.If):
            continue
        if not (isinstance(node.test, ast.Name) and node.test.id == "private_mode"):
            continue

        private_body = ast.unparse(node.body)
        normal_body = ast.unparse(node.orelse)

        has_null_saved_path = any(
            isinstance(statement, ast.Assign)
            and isinstance(statement.value, ast.Constant)
            and statement.value.value is None
            and any(
                isinstance(target, ast.Name) and target.id == "saved_path"
                for target in statement.targets
            )
            for child in node.body
            for statement in (
                child.body if isinstance(child, (ast.If, ast.Try)) else [child]
            )
        ) or "saved_path = None" in private_body

        if (
            has_null_saved_path
            and "private_no_save" in private_body
            and "shutil.copyfile" not in private_body
            and "shutil.copyfile" in normal_body
        ):
            return True
    return False


def route_forwards_private_mode(
    route: ast.FunctionDef | ast.AsyncFunctionDef,
    expected_call: str,
) -> bool:
    for node in ast.walk(route):
        if not isinstance(node, ast.Call) or call_name(node) != expected_call:
            continue
        if any(
            item.arg == "private_mode"
            and isinstance(item.value, ast.Name)
            and item.value.id == "private_mode"
            for item in node.keywords
        ):
            return True
    return False


def temporary_audio_cleanup_is_preserved(
    worker: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    required_paths = {"inp", "w1", "w2"}
    for node in ast.walk(worker):
        if not isinstance(node, ast.Try) or not node.finalbody:
            continue
        finalizer = ast.Module(body=node.finalbody, type_ignores=[])
        finalizer_text = ast.unparse(finalizer)

        for child in ast.walk(finalizer):
            if not isinstance(child, ast.For):
                continue
            if not (isinstance(child.target, ast.Name) and child.target.id == "p"):
                continue
            if not isinstance(child.iter, (ast.List, ast.Tuple)):
                continue
            paths = {
                item.id for item in child.iter.elts
                if isinstance(item, ast.Name)
            }
            if (
                required_paths.issubset(paths)
                and (".unlink" in finalizer_text or "os.remove" in finalizer_text)
            ):
                return True
    return False


class WindowsLinuxPrivateModeContractTests(unittest.TestCase):
    def assert_backend_contract(self, platform: str) -> None:
        path, expected_thread_call = BACKENDS[platform]
        self.assertTrue(path.is_file(), f"{platform}: backend missing")

        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        compile(source, str(path), "exec")

        health = find_function(tree, "health")
        route = find_function(tree, "trans")
        worker = find_function(tree, "_transcribe_sync")

        self.assertTrue(
            health_advertises_private_mode(health),
            f"{platform}: /health must advertise private_mode_no_save=true",
        )
        self.assertTrue(
            form_defaults_false(route),
            f"{platform}: HTTP route must default private_mode to Form(default=False)",
        )
        self.assertTrue(
            route_forwards_private_mode(route, expected_thread_call),
            f"{platform}: HTTP route must forward private_mode to its worker",
        )
        self.assertIsNotNone(
            parameter_defaults(worker).get("private_mode"),
            f"{platform}: synchronous worker must expose private_mode",
        )
        self.assertTrue(
            python_default_is_false(worker),
            f"{platform}: worker must preserve ordinary-request default private_mode=False",
        )
        self.assertTrue(
            private_mode_branch_is_safe(worker),
            f"{platform}: private mode must set saved_path=None and skip persistent copy",
        )
        self.assertTrue(
            temporary_audio_cleanup_is_preserved(worker),
            f"{platform}: temporary inp/w1/w2 files must remain in finally cleanup",
        )

        print(
            f"PASS: {platform} health capability, HTTP field, worker forwarding, "
            "no-save branch and temporary-file cleanup"
        )

    def test_linux_private_mode_contract(self) -> None:
        self.assert_backend_contract("linux")

    def test_windows_private_mode_contract(self) -> None:
        self.assert_backend_contract("windows")


if __name__ == "__main__":
    unittest.main(verbosity=2)
