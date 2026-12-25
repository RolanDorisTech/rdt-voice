from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
from pathlib import Path


def configured_public_key_bytes(config_path: str | Path) -> bytes:
    """Decode the authoritative Minisign public-key file bytes from Tauri config."""
    path = Path(config_path)
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read Tauri updater configuration: {path}") from exc

    try:
        encoded = config["plugins"]["updater"]["pubkey"]
    except (KeyError, TypeError) as exc:
        raise ValueError("Tauri plugins.updater.pubkey is missing.") from exc

    if not isinstance(encoded, str) or not encoded.strip():
        raise ValueError("Tauri plugins.updater.pubkey must be a non-empty Base64 string.")

    try:
        decoded = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise ValueError("Tauri plugins.updater.pubkey is not valid Base64.") from exc

    if not decoded:
        raise ValueError("Decoded Tauri updater public key is empty.")

    # Parse it now so malformed config cannot be materialized as a trusted key.
    minisign_public_key_packet(decoded)
    return decoded


def minisign_public_key_packet(public_key_file_bytes: bytes) -> bytes:
    """Return the binary public-key packet, ignoring comment/line-ending differences."""
    raw = public_key_file_bytes.strip()
    if not raw:
        raise ValueError("Minisign public-key data is empty.")

    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("Minisign public-key file must be ASCII text.") from exc

    payload_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(
            ("untrusted comment:", "trusted comment:", "comment:")
        ):
            continue
        payload_lines.append(stripped)

    if len(payload_lines) != 1:
        raise ValueError(
            "Minisign public-key file must contain exactly one Base64 key packet."
        )

    try:
        packet = base64.b64decode(payload_lines[0], validate=True)
    except Exception as exc:
        raise ValueError("Minisign public-key packet is not valid Base64.") from exc

    if not packet:
        raise ValueError("Minisign public-key packet is empty.")

    return packet


def decode_minisign_signature(encoded_signature: str) -> bytes:
    """Strictly decode Tauri's Base64-wrapped Minisign signature file."""
    if not isinstance(encoded_signature, str) or not encoded_signature:
        raise ValueError("Detached Minisign signature is empty.")

    try:
        decoded = base64.b64decode(encoded_signature, validate=True)
    except Exception as exc:
        raise ValueError(
            "Detached Minisign signature is not valid Base64."
        ) from exc

    if not decoded.startswith(b"untrusted comment:"):
        raise ValueError(
            "Decoded detached signature has an unexpected Minisign header."
        )

    return decoded


def public_key_fingerprint(public_key_file_bytes: bytes) -> str:
    """Stable SHA-256 fingerprint of the key packet, not its comment wrapper."""
    packet = minisign_public_key_packet(public_key_file_bytes)
    return hashlib.sha256(packet).hexdigest()


def public_keys_match(first: bytes, second: bytes) -> bool:
    """Compare actual Minisign public-key packets, not surrounding text."""
    return minisign_public_key_packet(first) == minisign_public_key_packet(second)


def compare_configured_key_to_file(
    config_path: str | Path,
    candidate_path: str | Path,
) -> dict[str, object]:
    """Return safe identity diagnostics without treating the candidate as authoritative."""
    configured = configured_public_key_bytes(config_path)
    path = Path(candidate_path)

    if not path.is_file():
        return {
            "exists": False,
            "exact_match": False,
            "key_match": False,
            "configured_fingerprint": public_key_fingerprint(configured),
            "candidate_fingerprint": None,
        }

    candidate = path.read_bytes()
    try:
        candidate_fingerprint = public_key_fingerprint(candidate)
        key_match = public_keys_match(configured, candidate)
    except ValueError:
        candidate_fingerprint = None
        key_match = False

    return {
        "exists": True,
        "exact_match": candidate.strip() == configured.strip(),
        "key_match": key_match,
        "configured_fingerprint": public_key_fingerprint(configured),
        "candidate_fingerprint": candidate_fingerprint,
    }


def write_configured_public_key(
    config_path: str | Path,
    destination: str | Path,
) -> Path:
    """Atomically materialize the configured key for Minisign verification."""
    configured = configured_public_key_bytes(config_path)
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)

    if output.is_symlink():
        raise ValueError("Refusing to overwrite a symlink as a public-key destination.")

    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.",
        suffix=".tmp",
        dir=str(output.parent),
    )
    temporary = Path(temporary_name)

    try:
        os.fchmod(file_descriptor, 0o600)
        with os.fdopen(file_descriptor, "wb") as stream:
            stream.write(configured)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    except Exception:
        try:
            os.close(file_descriptor)
        except OSError:
            pass
        try:
            temporary.unlink()
        except OSError:
            pass
        raise

    if output.read_bytes() != configured:
        raise OSError("Materialized public key does not match Tauri configuration.")

    return output
