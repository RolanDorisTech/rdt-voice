#!/usr/bin/env python3
"""Validate the Connect-only OOM transformation against frozen V70."""

from pathlib import Path
import hashlib
import importlib.util
import os
import sys

APP = Path(__file__).resolve().parents[1]
PATCHER = APP / "scripts/prepare-offline-runtime.py"
ALPHA = Path(
    os.environ.get(
        "RDT_VOICE_WEB_SOURCE",
        str(Path.home() / "dev/rdt-voice/alpha_testing"),
    )
).expanduser().resolve()
INDEX = ALPHA / "index.html"

EXPECTED = "29bc30e67bfe2f4e3a82e599dfd1ec5e11dee5be2709a86423cae17b48202eae"

def require(value, message):
    if not value:
        raise AssertionError(message)

def load_module():
    spec = importlib.util.spec_from_file_location("rdt_connect_offline_runtime", PATCHER)
    require(spec and spec.loader, "Could not load the Connect offline runtime preparer")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    require(
        callable(getattr(module, "apply_connect_native_oom_bridge", None)),
        "Connect OOM bridge function is missing",
    )
    return module

def main():
    before = INDEX.read_bytes()
    before_sha = hashlib.sha256(before).hexdigest()
    require(before_sha == EXPECTED, f"Frozen V70 index SHA mismatch: {before_sha}")

    original = before.decode("utf-8")
    transformed = load_module().apply_connect_native_oom_bridge(original)
    require(isinstance(transformed, str), "Transformer did not return text")
    require(transformed != original, "Transformer did not change the V70 HTML")

    for marker in (
        "rdtIsNativeServerOutOfMemory",
        "rdtNativeServerOutOfMemoryMessage",
        "RDT_NATIVE_SERVER_OUT_OF_MEMORY",
        "rdt_connect_native_oom_message",
    ):
        require(marker in transformed, f"Missing bridge marker: {marker}")

    start = transformed.index("async function transcribeLiveChunk(blob)")
    end = transformed.index("function rdtBuildPcm16WavBlob", start)
    live = transformed[start:end]

    generation = live.index("if(!isCurrent()) return;", live.index("const resp=await fetch"))
    detector = live.index("rdtIsNativeServerOutOfMemory(resp.status,t)")
    sentinel = live.index('throw new Error("RDT_NATIVE_SERVER_OUT_OF_MEMORY")')
    ordinary_http_error = live.index(
        'throw new Error(resp.status+" "+t.slice(0,200))',
        sentinel,
    )
    require(generation < detector < sentinel < ordinary_http_error,
            "V70 current-generation guard / OOM / ordinary HTTP error ordering changed")

    catch_guard = live.index('if(isCurrent() && e && e.name!=="AbortError")')
    catch_sentinel = live.index('e.message === "RDT_NATIVE_SERVER_OUT_OF_MEMORY"')
    localized_error = live.index("setError(rdtNativeServerOutOfMemoryMessage())")
    regular_error = live.index('setError("LIVE chunk failed:')
    regular_timeout = live.index('setTimeout(()=>setError(""),2500)')
    require(catch_guard < catch_sentinel < localized_error < regular_error < regular_timeout,
            "V70 catch handling or ordinary error timeout changed")

    require(transformed.count("rdtIsNativeServerOutOfMemory(resp.status,t)") == 1,
            "Expected exactly one live response OOM check")
    require(transformed.count("setError(rdtNativeServerOutOfMemoryMessage())") == 1,
            "Expected exactly one localized live OOM mapping")

    require(hashlib.sha256(INDEX.read_bytes()).hexdigest() == EXPECTED,
            "Canonical V70 source changed during transformation test")

    print("PASS: frozen V70 identity verified.")
    print("PASS: Connect transformation runs against the real V70 response and catch blocks.")
    print("PASS: V70 current-generation and AbortError guards are preserved.")
    print("PASS: native OOM maps to the localized Connect error.")
    print("PASS: ordinary live errors preserve their original timeout.")
    print("PASS: the V70 source remains byte-for-byte unchanged.")

if __name__ == "__main__":
    main()
