from __future__ import annotations

import base64
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

HELPER_PATH = Path(__file__).with_name("tauri-updater-public-key.py")
VERIFIER_PATH = Path(__file__).with_name("verify-macos-updater-release.py")

def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path.name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

HELPER = load_module("rdt_signature_decode_helper_test", HELPER_PATH)
VERIFIER_SOURCE = VERIFIER_PATH.read_text(encoding="utf-8")


class MinisignSignatureDecodeTests(unittest.TestCase):
    def test_valid_signature_file_decodes_without_modification(self):
        signature_file = (
            b"untrusted comment: signature from minisign secret key\n"
            b"c2lnbmF0dXJlLWRhdGE=\n"
            b"trusted comment: timestamp:1\tfile:release.tar.gz\n"
            b"Z2xvYmFsLXNpZ25hdHVyZQ==\n"
        )
        encoded = base64.b64encode(signature_file).decode("ascii")
        self.assertEqual(
            HELPER.decode_minisign_signature(encoded),
            signature_file,
        )

    def test_empty_signature_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "empty"):
            HELPER.decode_minisign_signature("")

    def test_invalid_base64_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Base64"):
            HELPER.decode_minisign_signature("this is not base64!")

    def test_multiline_base64_payload_is_rejected(self):
        encoded = base64.b64encode(b"untrusted comment: valid").decode("ascii")
        split = encoded[:8] + "\n" + encoded[8:]
        with self.assertRaisesRegex(ValueError, "Base64"):
            HELPER.decode_minisign_signature(split)

    def test_decoded_payload_must_have_minisign_header(self):
        encoded = base64.b64encode(b"not a minisign signature").decode("ascii")
        with self.assertRaisesRegex(ValueError, "header"):
            HELPER.decode_minisign_signature(encoded)

    def test_release_verifier_restores_decoded_signature_variable(self):
        tree = __import__("ast").parse(
            VERIFIER_SOURCE,
            filename=str(VERIFIER_PATH),
        )
        assignments = []
        for node in __import__("ast").walk(tree):
            if not isinstance(node, (__import__("ast").Assign, __import__("ast").AnnAssign)):
                continue
            targets = (
                node.targets
                if isinstance(node, __import__("ast").Assign)
                else [node.target]
            )
            target_names = {
                child.id
                for target in targets
                for child in __import__("ast").walk(target)
                if isinstance(child, __import__("ast").Name)
            }
            if "decoded_signature" in target_names:
                assignments.append(node)

        self.assertEqual(len(assignments), 1)
        call = assignments[0].value
        self.assertIsInstance(call, __import__("ast").Call)
        self.assertEqual(call.func.attr, "decode_minisign_signature")
        self.assertEqual(call.args[0].id, "encoded_signature")

    def test_release_verifier_keeps_signature_header_and_minisign_checks(self):
        self.assertIn(
            "decoded_signature.startswith(b\"untrusted comment:\")",
            VERIFIER_SOURCE,
        )
        self.assertIn('"-V"', VERIFIER_SOURCE)
        self.assertIn('"-x", sig.name', VERIFIER_SOURCE)
        self.assertIn('"-p", pub.name', VERIFIER_SOURCE)

    def test_signature_decode_failure_is_reported_as_a_release_gate_failure(self):
        self.assertIn(
            "FAIL: detached updater signature is invalid:",
            VERIFIER_SOURCE,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
