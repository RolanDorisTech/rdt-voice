#!/usr/bin/env python3
"""Verify one immutable, previously built Windows NSIS installer."""

import argparse
import base64
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def decode_envelope(value, label):
    try:
        decoded = base64.b64decode("".join(value.split()), validate=True)
    except Exception as exc:
        raise ValueError(f"{label} is not valid base64") from exc
    require(decoded.startswith(b"untrusted comment:"), f"{label} has an invalid minisign envelope")
    return decoded


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_artifact(root, filename, expected_size, expected_sha256, config_path, minisign):
    root = Path(root)
    require(root.is_dir() and not root.is_symlink(), "artifact root is missing or is a symlink")

    matches = [
        path for path in root.rglob(filename)
        if path.is_file() and not path.is_symlink()
    ]
    require(len(matches) == 1, f"expected exactly one {filename}; found {len(matches)}")
    installer = matches[0]

    require(installer.stat().st_size == expected_size, "installer byte count mismatch")
    actual_sha256 = sha256_file(installer)
    require(actual_sha256 == expected_sha256.lower(), "installer SHA-256 mismatch")

    checksum_path = Path(str(installer) + ".sha256")
    signature_path = Path(str(installer) + ".sig")
    require(checksum_path.is_file() and not checksum_path.is_symlink(), "adjacent SHA-256 sidecar missing")
    require(signature_path.is_file() and not signature_path.is_symlink(), "adjacent updater signature missing")

    checksum_lines = checksum_path.read_text(encoding="utf-8").splitlines()
    require(len(checksum_lines) == 1, "SHA-256 sidecar must contain exactly one line")
    checksum_match = re.fullmatch(r"([0-9a-fA-F]{64})\s+(.+)", checksum_lines[0].strip())
    require(checksum_match is not None, "SHA-256 sidecar format is invalid")
    sidecar_digest, sidecar_filename = checksum_match.groups()
    require(sidecar_digest.lower() == expected_sha256.lower(), "SHA-256 sidecar digest mismatch")
    require(sidecar_filename.lstrip("*") == installer.name, "SHA-256 sidecar filename mismatch")

    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    public_key_text = config["plugins"]["updater"]["pubkey"]
    require(isinstance(public_key_text, str) and public_key_text.strip(), "Tauri updater public key missing")

    public_key = decode_envelope(public_key_text, "Tauri public key")
    signature_text = signature_path.read_text(encoding="ascii")
    signature = decode_envelope(signature_text, "installer signature")

    with tempfile.TemporaryDirectory(prefix="rdt-windows-minisign-") as temporary:
        public_key_path = Path(temporary) / "updater.pub"
        signature_file_path = Path(temporary) / "installer.minisig"
        public_key_path.write_bytes(public_key)
        signature_file_path.write_bytes(signature)

        subprocess.run(
            [
                minisign, "-V", "-m", str(installer),
                "-x", str(signature_file_path),
                "-p", str(public_key_path),
            ],
            check=True,
        )

    print(
        f"VERIFIED: {filename} bytes={expected_size} "
        f"sha256={actual_sha256} signature=VALID"
    )
    return installer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifact-root", required=True, type=Path)
    parser.add_argument("--installer", required=True)
    parser.add_argument("--expected-size", required=True, type=int)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--tauri-config", required=True, type=Path)
    parser.add_argument("--minisign", default="minisign")
    args = parser.parse_args()

    try:
        verify_artifact(
            args.artifact_root,
            args.installer,
            args.expected_size,
            args.expected_sha256,
            args.tauri_config,
            args.minisign,
        )
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError,
            subprocess.CalledProcessError) as exc:
        raise SystemExit(f"FAIL: {exc}") from exc


if __name__ == "__main__":
    main()
