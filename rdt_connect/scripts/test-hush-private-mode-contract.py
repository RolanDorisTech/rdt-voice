#!/usr/bin/env python3
"""Regression contract for RDT Voice Hush/private-mode audio handling."""
from __future__ import annotations

import argparse
import ast
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKENDS = {
    "apple": ROOT / "backend/apple/server.py",
    "linux": ROOT / "backend/linux/server.py",
    "windows": ROOT / "backend/windows/server.py",
}


def fail(message: str) -> None:
    raise AssertionError(message)


def find_function(tree: ast.AST, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    matches = [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    ]
    if len(matches) != 1:
        fail(f"expected exactly one {name}(), found {len(matches)}")
    return matches[0]


def call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            return node.func.id
        if isinstance(node.func, ast.Attribute):
            base = call_name(node.func.value)
            return f"{base}.{node.func.attr}" if base else node.func.attr
    if isinstance(node, ast.Attribute):
        base = call_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def calls_in(node: ast.AST, wanted: str) -> list[ast.Call]:
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and call_name(n) == wanted]


def has_keyword_call(node: ast.AST, func: str, keyword: str, value: str) -> bool:
    for call in calls_in(node, func):
        for item in call.keywords:
            if item.arg == keyword and isinstance(item.value, ast.Name) and item.value.id == value:
                return True
    return False


def has_private_branch(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for node in ast.walk(function):
        if not isinstance(node, ast.If):
            continue
        if not (isinstance(node.test, ast.Name) and node.test.id == "private_mode"):
            continue
        body_text = ast.unparse(node.body)
        else_text = ast.unparse(node.orelse)
        if (
            "private_no_save" in body_text
            and "saved_path = None" in body_text
            and "shutil.copyfile" not in body_text
            and "shutil.copyfile" in else_text
        ):
            return True
    return False


def health_advertises_private_mode(health: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for node in ast.walk(health):
        if not isinstance(node, ast.Dict):
            continue
        keys = {
            key.value
            for key in node.keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
        if "private_mode_no_save" in keys:
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "private_mode_no_save":
                    return isinstance(value, ast.Constant) and value.value is True
    return False


def has_form_false_default(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    args = [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]
    defaults = [None] * (len(args) - len(function.args.defaults)) + list(function.args.defaults)
    defaults = defaults[:len(function.args.args)] + list(function.args.kw_defaults)
    for arg, default in zip(args, defaults):
        if arg.arg != "private_mode" or not isinstance(default, ast.Call):
            continue
        if call_name(default) != "Form":
            continue
        if any(
            kw.arg == "default"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value is False
            for kw in default.keywords
        ):
            return True
    return False



def validate_staged_backend(path: Path) -> None:
    if not path.is_file():
        fail(f"staged backend does not exist: {path}")
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    health = find_function(tree, "health")
    trans = find_function(tree, "trans")
    if not health_advertises_private_mode(health):
        fail("staged macOS backend lost /health private_mode_no_save=true")
    if not has_form_false_default(trans):
        fail("staged macOS transcription route lost private_mode=Form(default=False)")
    if not has_private_branch(trans):
        fail("staged macOS transcription route can persist Hush audio")
    if not any(arg.arg == "private_mode" for arg in trans.args.args):
        fail("staged macOS transcription route does not expose private_mode")
    finalizers = [n for n in ast.walk(trans) if isinstance(n, ast.Try) and n.finalbody]
    if not any(
        any(
            isinstance(n, ast.For)
            and ast.unparse(n.target) == "p"
            and isinstance(n.iter, ast.List)
            and {ast.unparse(e) for e in n.iter.elts} >= {"inp", "w1", "w2"}
            for n in ast.walk(finalizer)
        )
        for finalizer in finalizers
    ):
        fail("staged macOS backend lost temporary audio finally-cleanup")
    compile(source, str(path), "exec")
    print("PASS: staged macOS backend preserves Hush health capability, request field, no-save branch and temporary cleanup.")


def exercise_desktop_backend_transformer() -> None:
    patcher = ROOT / "rdt_connect/scripts/patch_desktop_backend.py"
    if not patcher.is_file():
        fail(f"Connect desktop backend transformer is missing: {patcher}")
    with tempfile.TemporaryDirectory(prefix="rdt-hush-stage-contract-") as temporary:
        staged = Path(temporary) / "server.py"
        subprocess.run(
            [sys.executable, str(patcher), str(BACKENDS["apple"]), str(staged)],
            check=True,
        )
        validate_staged_backend(staged)

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--staged-server", type=Path)
    args = parser.parse_args()
    for platform, path in BACKENDS.items():
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        health = find_function(tree, "health")
        trans = find_function(tree, "trans")
        if not health_advertises_private_mode(health):
            fail(f"{platform}: /health does not truthfully advertise private_mode_no_save=true")

        if platform == "apple":
            if not has_form_false_default(trans):
                fail("apple: /v1/audio/transcriptions must accept private_mode=Form(default=False)")
            if not has_private_branch(trans):
                fail("apple: private requests must skip persistent audio-cache copy")
            sync = trans
        else:
            sync = find_function(tree, "_transcribe_sync")
            if not any(arg.arg == "private_mode" for arg in sync.args.args):
                fail(f"{platform}: sync transcription worker lacks private_mode")
            if not has_private_branch(sync):
                fail(f"{platform}: private requests must skip persistent audio-cache copy")
            if not has_form_false_default(trans):
                fail(f"{platform}: HTTP transcription route must accept private_mode=Form(default=False)")
            if not has_keyword_call(trans, "run_in_threadpool" if platform == "linux" else "asyncio.to_thread", "private_mode", "private_mode"):
                fail(f"{platform}: HTTP route does not forward private_mode to its worker")

        # All temporary original/decoded audio paths must remain in the common
        # finally cleanup path for both private and normal requests.
        finalizers = [n for n in ast.walk(sync) if isinstance(n, ast.Try) and n.finalbody]
        if not any(
            any(isinstance(n, ast.For) and ast.unparse(n.target) == "p"
                and isinstance(n.iter, ast.List)
                and {ast.unparse(e) for e in n.iter.elts} >= {"inp", "w1", "w2"}
                for n in ast.walk(finalizer))
            for finalizer in finalizers
        ):
            # The Apple route is one function with a direct finally; Linux/Windows
            # worker uses the same pattern. Fail closed if cleanup is moved away.
            fail(f"{platform}: temporary audio cleanup for inp/w1/w2 is missing")

        print(f"PASS: {platform} advertises private no-save and skips persistent cache copies for Hush requests.")

    print("PASS: normal requests retain the legacy default private_mode=false.")
    print("PASS: temporary processing files remain covered by the existing finally cleanup.")
    if args.staged_server is not None:
        validate_staged_backend(args.staged_server.expanduser().resolve())
    else:
        exercise_desktop_backend_transformer()
    print("RDT_CONNECT_HUSH_PRIVATE_MODE_CONTRACT=PASS")


if __name__ == "__main__":
    main()
