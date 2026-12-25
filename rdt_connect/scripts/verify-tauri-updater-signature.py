#!/usr/bin/env python3
"""Verify a Tauri Base64-wrapped Minisign updater signature."""

from __future__ import annotations

import argparse
import base64
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def decode_base64_payload(value: str, description: str) -> bytes:
    compact = "".join(value.split())
    if not compact:
        raise ValueError(f"{description} is empty")

    try:
        decoded = base64.b64decode(compact, validate=True)
    except Exception as error:
        raise ValueError(f"{description} is not valid Base64: {error}") from error

    if not decoded:
        raise ValueError(f"{description} decoded to an empty payload")

    return decoded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--signature", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--minisign", default=None)
    args = parser.parse_args()

    archive = args.archive.expanduser().resolve()
    signature = args.signature.expanduser().resolve()
    config_path = args.config.expanduser().resolve()

    for path in (archive, signature, config_path):
        if not path.is_file():
            raise FileNotFoundError(f"Required verification input is missing: {path}")

    minisign = args.minisign or shutil.which("minisign")
    if not minisign:
        raise RuntimeError("Minisign executable was not found")

    config = json.loads(config_path.read_text(encoding="utf-8"))
    encoded_key = config["plugins"]["updater"]["pubkey"]
    public_key_bytes = decode_base64_payload(encoded_key, "Configured updater public key")

    encoded_signature = signature.read_text(encoding="ascii").strip()
    if "\n" in encoded_signature or "\r" in encoded_signature:
        raise ValueError("Tauri signature must be a single Base64 payload line")

    signature_bytes = decode_base64_payload(
        encoded_signature,
        "Tauri updater signature",
    )

    with tempfile.TemporaryDirectory(prefix="rdt-tauri-minisign-") as temporary:
        directory = Path(temporary)
        public_key_file = directory / "configured-updater.pub"
        minisign_file = directory / "updater.minisig"

        public_key_file.write_bytes(public_key_bytes)
        minisign_file.write_bytes(signature_bytes)

        print("PASS: decoded configured Tauri public key.")
        print("PASS: decoded Tauri Base64 signature into Minisign format.")
        print("========== MINISIGN CRYPTOGRAPHIC VERIFICATION ==========")

        result = subprocess.run(
            [
                minisign,
                "-Vm",
                str(archive),
                "-x",
                str(minisign_file),
                "-p",
                str(public_key_file),
            ],
            check=False,
        )

        if result.returncode != 0:
            print(
                f"FAIL: Minisign rejected the updater artifact (exit {result.returncode}).",
                file=sys.stderr,
            )
            return result.returncode or 1

    print("PASS: updater archive signature verifies against the Tauri-configured public key.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"STOP: {error}", file=sys.stderr)
        raise SystemExit(1)
