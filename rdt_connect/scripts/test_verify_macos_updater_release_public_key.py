from __future__ import annotations

import ast
import importlib.util
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
VERIFIER_PATH = SCRIPTS / "verify-macos-updater-release.py"
HELPER_PATH = SCRIPTS / "tauri-updater-public-key.py"

def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load module {path.name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

HELPER = load_module("rdt_release_gate_public_key_helper", HELPER_PATH)
VERIFIER_SOURCE = VERIFIER_PATH.read_text(encoding="utf-8")
VERIFIER_TREE = ast.parse(VERIFIER_SOURCE, filename=str(VERIFIER_PATH))


class ReleaseVerifierPublicKeyTests(unittest.TestCase):
    def test_verifier_loads_the_reusable_key_helper(self):
        self.assertIn(
            'CONNECT / "scripts/tauri-updater-public-key.py"',
            VERIFIER_SOURCE,
        )
        self.assertIn(
            "public_key_helper.configured_public_key_bytes(config_path)",
            VERIFIER_SOURCE,
        )

    def test_verifier_does_not_read_local_pub_as_the_authority(self):
        self.assertNotIn("KEY.read_text", VERIFIER_SOURCE)
        self.assertNotIn(
            "public key file differs from Tauri config",
            VERIFIER_SOURCE,
        )

    def test_local_pub_mismatch_is_explicitly_non_blocking(self):
        self.assertIn(
            "ignoring that local copy and using the configured key",
            VERIFIER_SOURCE,
        )
        self.assertIn(
            "local updater .pub diagnostic unavailable",
            VERIFIER_SOURCE,
        )

    def test_configured_decoded_key_is_written_to_minisign_input(self):
        functions = [
            node for node in VERIFIER_TREE.body
            if isinstance(node, ast.FunctionDef)
            and any(
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "configured_public_key_bytes"
                for child in ast.walk(node)
            )
        ]
        self.assertEqual(len(functions), 1)

        calls = [
            node for node in ast.walk(functions[0])
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "write"
            and node.args
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id == "decoded_key"
        ]
        self.assertEqual(len(calls), 1)

    def test_verifier_keeps_minisign_cryptographic_verification(self):
        self.assertIn('"-V"', VERIFIER_SOURCE)
        self.assertIn('"-p", pub.name', VERIFIER_SOURCE)
        self.assertIn('"-x", sig.name', VERIFIER_SOURCE)
        self.assertIn(
            "minisign verification failed",
            VERIFIER_SOURCE,
        )

    def test_success_message_names_the_actual_key_authority(self):
        self.assertIn(
            "PASS: Tauri-configured public key is authoritative",
            VERIFIER_SOURCE,
        )
        self.assertNotIn(
            "PASS: public key matches Tauri configuration",
            VERIFIER_SOURCE,
        )

    def test_key_helper_compares_packets_not_comments(self):
        first = (
            b"untrusted comment: first\n"
            b"cHVibGljLWtleS1wYWNrZXQ=\n"
        )
        second = (
            b"untrusted comment: different comment\r\n"
            b"cHVibGljLWtleS1wYWNrZXQ=\r\n"
        )
        self.assertTrue(HELPER.public_keys_match(first, second))

    def test_key_helper_detects_a_different_packet(self):
        first = (
            b"untrusted comment: key one\n"
            b"a2V5LW9uZQ==\n"
        )
        second = (
            b"untrusted comment: key two\n"
            b"a2V5LXR3bw==\n"
        )
        self.assertFalse(HELPER.public_keys_match(first, second))


if __name__ == "__main__":
    unittest.main(verbosity=2)
