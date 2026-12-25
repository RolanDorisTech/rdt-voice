#!/usr/bin/env python3
"""Diagnose the fail-closed native OOM bridge anchor mismatch against V70."""

from pathlib import Path
import hashlib
import re
import sys

APP = Path(__file__).resolve().parent.parent
ALPHA = Path.home() / "dev/rdt-voice/alpha_testing"
LABEL = "native OOM bridge live response mapping"

CANDIDATES = [
    APP / "scripts/prepare-offline-runtime.py",
    APP / "scripts/stage-macos-voice-assets.py",
    APP / "scripts/patch_desktop_backend.py",
    APP / "scripts/prepare-custom-dmg-resources.sh",
    APP / "scripts/prepare-macos-bundle-preserve.sh",
    APP / "scripts/prepare-macos-bundle.sh",
]

TERMS = (
    "native OOM bridge",
    "live response mapping",
    "expected one anchor",
    "rdtIsNativeServerOutOfMemory",
    "rdtNativeServerOutOfMemoryMessage",
    "RDT_NATIVE_SERVER_OUT_OF_MEMORY",
    "rdt_connect_native_oom_message",
    "out_of_memory",
    "response.status",
    "response.ok",
    "503",
)

def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def show_context(path: Path, term: str, radius: int = 5, limit: int = 8) -> int:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return 0

    hits = [i for i, line in enumerate(lines) if term.lower() in line.lower()]
    for index in hits[:limit]:
        lo = max(0, index - radius)
        hi = min(len(lines), index + radius + 1)
        print(f"\n--- {path.relative_to(APP) if path.is_relative_to(APP) else path}: lines {lo + 1}-{hi} [{term}] ---")
        for n in range(lo, hi):
            print(f"{n + 1:6}: {lines[n]}")
    if len(hits) > limit:
        print(f"... {len(hits) - limit} additional matches omitted.")
    return len(hits)

def show_index(path: Path) -> None:
    if not path.is_file():
        print(f"Not present: {path}")
        return
    print(f"\nINDEX: {path}")
    print(f"Bytes: {path.stat().st_size}")
    print(f"SHA-256: {digest(path)}")

    for term in (
        "rdtIsNativeServerOutOfMemory",
        "rdtNativeServerOutOfMemoryMessage",
        "RDT_NATIVE_SERVER_OUT_OF_MEMORY",
        "rdt_connect_native_oom_message",
        "response.status",
        "response.ok",
        "transcriptions",
        "503",
    ):
        count = show_context(path, term, radius=3, limit=3)
        print(f"MATCH COUNT [{term}]: {count}")

def main() -> int:
    print("========== PATCHER SOURCE AND ANCHOR LOCATION ==========")

    located = False
    for path in CANDIDATES:
        if not path.is_file():
            continue
        print(f"\nSOURCE: {path}")
        for term in (
            LABEL,
            "expected one anchor, found",
            "live response mapping",
        ):
            count = show_context(path, term, radius=12, limit=10)
            if count:
                located = True
                print(f"TOTAL [{term}]: {count}")

    if not located:
        print("No exact label in the candidate files.")
        print("Searching all Python scripts for the anchor-error construction.")

        for path in sorted((APP / "scripts").rglob("*.py")):
            count = show_context(path, "expected one anchor, found", radius=8, limit=2)
            if count:
                located = True

    print("\n========== CANONICAL V70 SOURCE IDENTITY ==========")
    for name, expected in (
        ("index.html", "29bc30e67bfe2f4e3a82e599dfd1ec5e11dee5be2709a86423cae17b48202eae"),
        ("worker.js", "cc9e04bb86b0c3043f30b5adbae05ad28241862ce5e6ba0f298a1218f770f787"),
        ("models.manifest.json", "85d95a3de65e1824b3ca1882d75be8a6afd5a73b6182cc09fba45a7a1731c8d7"),
    ):
        path = ALPHA / name
        if not path.is_file():
            raise SystemExit(f"STOP: frozen V70 file is missing: {path}")
        actual = digest(path)
        print(f"{name}: {actual}")
        if actual != expected:
            raise SystemExit(f"STOP: frozen V70 fingerprint changed: {name}")
        print(f"PASS: {name} remains exact frozen V70.")

    print("\n========== CURRENT V70 LIVE RESPONSE IMPLEMENTATION ==========")
    show_index(ALPHA / "index.html")

    print("\n========== PRESERVED 1D55 STAGING CANDIDATES ==========")
    build = APP / "build"
    stages = sorted(
        (
            p for p in build.glob("rdt-connect-1D55-fresh-resource-stage-*")
            if p.is_dir()
        ),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ) if build.is_dir() else []

    if not stages:
        print("No preserved fresh-resource stage directory found.")
    else:
        for stage in stages[:3]:
            print(f"\nSTAGE: {stage}")
            for relative in (
                "desktop-resources-new/rdt_voice_web/index.html",
                "desktop-resources-new/rdt_voice_web_manifest.json",
                "server.py",
            ):
                path = stage / relative
                if path.is_file():
                    print(f"PRESENT: {relative}")
                    if path.name == "index.html":
                        show_index(path)
                    else:
                        print(f"SHA-256: {digest(path)}")
                else:
                    print(f"NOT PRESENT: {relative}")

    print("\n========== CONNECT APPLE BACKEND OOM RESPONSE REFERENCES ==========")
    apple = APP.parent.parent / "backend/apple/server.py"
    if apple.is_file():
        print(f"Backend: {apple}")
        for term in ("out_of_memory", "503", "HTTPException", "detail="):
            count = show_context(apple, term, radius=3, limit=4)
            print(f"MATCH COUNT [{term}]: {count}")
    else:
        print(f"Apple backend not found at expected path: {apple}")

    print("\n========== DIAGNOSTIC COMPLETE ==========")
    print("No source or staged resource was modified by this diagnostic.")
    print("The failing OOM bridge anchor must be reconciled before promotion.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
