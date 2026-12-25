#!/usr/bin/env python3
"""Behavioral source contract for RDT Voice Hush with server backends."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CLIENTS = {
    "GitHub Pages site": ROOT / "site" / "index.html",
    "pinned Voice source": (
        ROOT / "rdt_connect/vendor/rdt-voice-embedded-source/index.html"
    ),
    "promoted embedded Voice": (
        ROOT / "rdt_connect/src-tauri/resources/rdt_voice_web/index.html"
    ),
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def function_region(source: str, name: str, next_name: str) -> str:
    match = re.search(
        rf"(?:async\s+)?function\s+{re.escape(name)}\s*\([^)]*\)\s*\{{",
        source,
    )
    require(match is not None, f"missing {name}()")

    end = re.search(
        rf"\n\s*(?:async\s+)?function\s+{re.escape(next_name)}\s*\(",
        source[match.end():],
    )
    require(end is not None, f"cannot locate end boundary after {name}()")
    return source[match.start():match.end() + end.start()]


def compact(source: str) -> str:
    return re.sub(r"\s+", "", source)


def verify_client(label: str, path: Path) -> None:
    require(path.is_file() and not path.is_symlink(),
            f"{label}: missing or unsafe client file: {path}")
    text = path.read_text(encoding="utf-8")
    tight = compact(text)

    # Hush must verify the selected backend's actual health capability.
    enable = function_region(
        text,
        "enableHushMode",
        "clearDraftAfterInactivity",
    )
    enable_tight = compact(enable)

    require('fetch(baseUrl+"/health"' in enable_tight,
            f"{label}: Hush does not probe the selected backend /health")
    require(
        "features.private_mode_no_save===true" in enable_tight,
        f"{label}: Hush does not require the exact no-retention capability",
    )
    require(
        "hushServerProtectionRef.current={url:baseUrl,token:backendToken,backendId:selectedId,verified:true}" in enable_tight,
        f"{label}: successful health proof is not bound to backend URL/token/ID",
    )
    require(
        'setHushBackendStatus("protected")' in enable_tight,
        f"{label}: verified backend is not marked protected",
    )
    require(
        'setHushBackendStatus("unsupported")' in enable_tight
        and "private_mode_no_save" in enable_tight,
        f"{label}: unsupported backend status is not handled",
    )
    require(
        "Server audio uploads are blocked while Hush is on." in enable,
        f"{label}: unsupported server upload warning is missing",
    )

    # Batch transcription must refuse an unverified/stale server proof.
    batch = function_region(
        text,
        "transcribeBatch",
        "transcribeBatchEasyWhisper",
    )
    batch_tight = compact(batch)
    require(
        "if(rdtIsHushMode()&&transcriptionBackend!==\"easywhisper\")" in batch_tight,
        f"{label}: batch transcription lacks Hush server guard",
    )
    require(
        "protectedServer.backendId!==selectedId"
        in batch_tight
        and "protectedServer.url!==baseUrl" in batch_tight
        and "protectedServer.token!==backendToken" in batch_tight,
        f"{label}: batch transcription does not bind proof to selected backend",
    )

    # Live chunks must apply the same guard before network upload.
    live = function_region(
        text,
        "transcribeLiveChunk",
        "rdtBuildPcm16WavBlob",
    )
    live_tight = compact(live)
    require(
        "rdtIsHushMode()&&transcriptionBackend!==\"easywhisper\""
        in live_tight,
        f"{label}: live chunks lack the Hush server guard",
    )
    require(
        "protectedServer.backendId!==selectedId"
        in live_tight
        and "protectedServer.url!==baseUrl" in live_tight
        and "protectedServer.token!==backendToken" in live_tight,
        f"{label}: live chunks do not bind proof to selected backend",
    )

    # Both batch and live FormData must send an explicit boolean string.
    private_fields = re.findall(
        r'append\(\s*["\']private_mode["\']\s*,\s*'
        r'rdtIsHushMode\(\)\s*\?\s*["\']true["\']\s*:\s*["\']false["\']\s*\)',
        text,
    )
    require(
        len(private_fields) >= 2,
        f"{label}: expected private_mode=true/false in batch and live requests; "
        f"found {len(private_fields)} field(s)",
    )

    # A changed selected server invalidates prior proof.
    require(
        "proof.backendId!==selectedId"
        in tight
        and "proof.url!==baseUrl" in tight
        and "proof.token!==backendToken" in tight,
        f"{label}: backend identity change does not invalidate Hush proof",
    )

    # Existing Hush draft/history behavior must remain active.
    require(
        "if(rdtIsHushMode()){setSaveStatus(\"private\");return;}"
        in tight,
        f"{label}: Hush autosave guard is missing",
    )

    print(f"PASS: {label} health-capability handshake and session-bound proof.")
    print(f"PASS: {label} batch and live requests send private_mode=true in Hush.")
    print(f"PASS: {label} missing/stale proof blocks batch and live server uploads.")
    print(f"PASS: {label} non-Hush requests explicitly send private_mode=false.")
    print(f"PASS: {label} backend changes invalidate prior Hush proof.")


def main() -> None:
    for label, path in CLIENTS.items():
        verify_client(label, path)

    print("RDT_CONNECT_HUSH_CLIENT_INTEGRATION_CONTRACT=PASS")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"RDT_CONNECT_HUSH_CLIENT_INTEGRATION_CONTRACT=FAIL: {error}",
              file=sys.stderr)
        raise SystemExit(1)
