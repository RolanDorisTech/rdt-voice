from __future__ import annotations

import base64
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HELPER_PATH = Path(__file__).with_name("tauri-updater-public-key.py")
SPEC = importlib.util.spec_from_file_location("rdt_tauri_updater_public_key", HELPER_PATH)

if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Could not load Tauri public-key helper.")

HELPER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = HELPER
SPEC.loader.exec_module(HELPER)


def key_file(comment: str, packet: bytes) -> bytes:
    return (
        f"untrusted comment: {comment}\n".encode("ascii")
        + base64.b64encode(packet)
        + b"\n"
    )


def write_config(path: Path, key_bytes: bytes) -> None:
    path.write_text(
        json.dumps({
            "plugins": {
                "updater": {
                    "pubkey": base64.b64encode(key_bytes).decode("ascii")
                }
            }
        }),
        encoding="utf-8",
    )


class TauriPublicKeyTests(unittest.TestCase):
    def test_configured_key_is_decoded_exactly(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "tauri.conf.json"
            key = key_file("configured key", b"minisign-packet-A")
            write_config(config, key)
            self.assertEqual(
                HELPER.configured_public_key_bytes(config),
                key,
            )

    def test_comment_and_newline_changes_preserve_key_identity(self):
        first = key_file("original comment", b"same-packet")
        second = (
            b"untrusted comment: a changed comment\r\n"
            + base64.b64encode(b"same-packet")
            + b"\r\n"
        )
        self.assertNotEqual(first, second)
        self.assertTrue(HELPER.public_keys_match(first, second))
        self.assertEqual(
            HELPER.public_key_fingerprint(first),
            HELPER.public_key_fingerprint(second),
        )

    def test_different_key_packets_do_not_match(self):
        first = key_file("key A", b"packet-A")
        second = key_file("key B", b"packet-B")
        self.assertFalse(HELPER.public_keys_match(first, second))
        self.assertNotEqual(
            HELPER.public_key_fingerprint(first),
            HELPER.public_key_fingerprint(second),
        )

    def test_missing_or_stale_local_key_is_diagnostic_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "tauri.conf.json"
            stale = root / "old-key.pub"
            write_config(config, key_file("current", b"current-packet"))
            stale.write_bytes(key_file("old", b"old-packet"))

            result = HELPER.compare_configured_key_to_file(config, stale)

            self.assertTrue(result["exists"])
            self.assertFalse(result["key_match"])
            self.assertIsNotNone(result["configured_fingerprint"])
            self.assertIsNotNone(result["candidate_fingerprint"])

            missing = HELPER.compare_configured_key_to_file(
                config,
                root / "missing.pub",
            )
            self.assertFalse(missing["exists"])
            self.assertFalse(missing["key_match"])

    def test_configured_key_materialization_is_exact_and_private(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "tauri.conf.json"
            destination = root / "runtime" / "configured.pub"
            key = key_file("configured key", b"packet-materialization")
            write_config(config, key)

            result = HELPER.write_configured_public_key(config, destination)

            self.assertEqual(result, destination)
            self.assertEqual(destination.read_bytes(), key)
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)

    def test_refuses_symlink_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "tauri.conf.json"
            target = root / "target.pub"
            link = root / "linked.pub"
            key = key_file("configured key", b"packet")
            write_config(config, key)
            target.write_bytes(b"do not alter")
            link.symlink_to(target)

            with self.assertRaisesRegex(ValueError, "symlink"):
                HELPER.write_configured_public_key(config, link)

            self.assertEqual(target.read_bytes(), b"do not alter")

    def test_invalid_base64_in_tauri_config_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "tauri.conf.json"
            config.write_text(
                json.dumps({"plugins": {"updater": {"pubkey": "not base64 !"}}}),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Base64"):
                HELPER.configured_public_key_bytes(config)

    def test_missing_public_key_configuration_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "tauri.conf.json"
            config.write_text(json.dumps({"plugins": {"updater": {}}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing"):
                HELPER.configured_public_key_bytes(config)

    def test_empty_and_malformed_minisign_files_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "empty"):
            HELPER.minisign_public_key_packet(b" \n ")

        with self.assertRaisesRegex(ValueError, "exactly one"):
            HELPER.minisign_public_key_packet(
                b"untrusted comment: invalid\n"
                b"not base64!\n"
                b"another line\n"
            )

    def test_materialized_file_is_not_a_private_key_or_secret_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "tauri.conf.json"
            key = key_file("configured", b"public-only-packet")
            write_config(config, key)
            destination = root / "runtime" / "public.pub"

            HELPER.write_configured_public_key(config, destination)

            self.assertEqual(destination.read_bytes(), key)
            self.assertNotIn(b"PRIVATE", destination.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
