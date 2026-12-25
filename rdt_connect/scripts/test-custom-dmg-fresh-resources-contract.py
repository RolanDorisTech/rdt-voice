#!/usr/bin/env python3
"""Regression contract for the fresh V70 custom-DMG resource pipeline."""

import json
import pathlib


ROOT = pathlib.Path(__file__).resolve().parents[1]
V70 = "dev13-alpha-r99-v70-settings-modal-scroll-hush-flicker-20261225-015246-babb97ec0b"
INDEX_SHA = "29bc30e67bfe2f4e3a82e599dfd1ec5e11dee5be2709a86423cae17b48202eae"
WORKER_SHA = "cc9e04bb86b0c3043f30b5adbae05ad28241862ce5e6ba0f298a1218f770f787"
MODELS_SHA = "85d95a3de65e1824b3ca1882d75be8a6afd5a73b6182cc09fba45a7a1731c8d7"


def require(condition, message):
    if not condition:
        raise SystemExit("FAIL: " + message)


def main():
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    command = package.get("scripts", {}).get("build:desktop:custom-dmg:macos", "")
    require("RDT_CUSTOM_DMG_BUILD=1" in command,
            "custom DMG command does not select fresh-resource mode")
    require("RDT_BUILD_APP_ONLY=1" in command,
            "custom DMG command must build app-only")
    require("RDT_SKIP_UPDATER_ARTIFACTS=1" in command,
            "custom candidate build must not alter updater artifacts")
    require("scripts/build-custom-dmg.py" in command,
            "approved custom DMG builder is not invoked")

    build = (ROOT / "scripts/build-macos-with-marker.sh").read_text(encoding="utf-8")
    require('if [[ "${RDT_CUSTOM_DMG_BUILD:-0}" == "1" ]]' in build,
            "macOS marker builder does not route custom builds through orchestrator")
    require("prepare-custom-dmg-resources.sh" in build,
            "macOS marker builder is missing custom resource preparation")
    require("npm run prepare:desktop-resources" in build,
            "ordinary macOS resource preparation route was unexpectedly removed")

    preserve = (ROOT / "scripts/prepare-macos-bundle-preserve.sh").read_text(encoding="utf-8")
    require('RUN_ROOT="${RDT_MACOS_BUILD_STAGING_ROOT:-' in preserve,
            "preservation-safe packager does not accept the unique staging root")
    require("refresh-macos-voice-manifest.py" in preserve,
            "preservation-safe packager does not refresh the candidate manifest first")
    require("verify-alpha-r99-staging.py" in preserve,
            "existing R99 staging verifier is no longer invoked")
    require("test-hush-private-mode-contract.py" in preserve,
            "preservation-safe packager no longer verifies staged Hush source")

    refresh = (ROOT / "scripts/refresh-macos-voice-manifest.py").read_text(encoding="utf-8")
    for expected in (V70, INDEX_SHA, WORKER_SHA, MODELS_SHA, "OLD_BUILD"):
        require(expected in refresh,
                f"candidate manifest refresher is missing expected V70 pin or baseline: {expected}")
    require(
        "source_label not in (OLD_BUILD, EXPECTED_BUILD)" in refresh,
        "candidate refresher must accept only the exact V63 or V70 source identity",
    )
    require(
        "verify_existing_v70_pins(source, alpha)" in refresh,
        "already-refreshed V70 manifests must verify all 65 existing pins before refresh",
    )
    require(
        "existing V70 manifest pin mismatch" in refresh,
        "V70 manifest verification must reject any stale or altered pin",
    )
    require(
        'len(alpha) != 65' in refresh,
        "V70 baseline verification must require exactly 65 source entries",
    )

    orchestrator = (ROOT / "scripts/prepare-custom-dmg-resources.sh").read_text(encoding="utf-8")
    require("prepare-macos-bundle-preserve.sh" in orchestrator,
            "custom orchestrator does not use preservation-safe staging")
    require("RDT_PROMOTE_STAGED_ONLY=1" in orchestrator,
            "custom orchestrator does not use guarded promotion")
    require("source_build_label" in orchestrator and V70 in orchestrator,
            "custom orchestrator does not enforce the exact V70 manifest identity before promotion")
    require(INDEX_SHA in orchestrator and WORKER_SHA in orchestrator and MODELS_SHA in orchestrator,
            "custom orchestrator does not enforce all frozen V70 source hashes")
    require("verify-macos-backend-provenance.py" in orchestrator,
            "custom orchestrator does not verify backend provenance")
    require("test-hush-private-mode-contract.py" in orchestrator,
            "custom orchestrator does not verify staged Hush backend source")
    require("test-hush-frozen-backend-runtime.py" in orchestrator,
            "custom orchestrator does not qualify the candidate backend executable")
    require("desktop-resources-old" in orchestrator,
            "custom orchestrator does not retain the full prior-resource backup")

    payload = (ROOT / "scripts/verify-custom-dmg-payload.py").read_text(encoding="utf-8")
    for expected in (V70, INDEX_SHA, WORKER_SHA, MODELS_SHA):
        require(expected in payload,
                f"payload verifier is missing frozen V70 pin: {expected}")
    require("backend_executable_sha256" in payload,
            "payload verifier does not validate backend executable provenance")
    require("test-hush-frozen-backend-runtime.py" in payload,
            "payload verifier does not run the packaged backend health test")

    dmg_builder = (ROOT / "scripts/build-custom-dmg.py").read_text(encoding="utf-8")
    require(dmg_builder.count("verify-custom-dmg-payload.py") == 2,
            "custom DMG builder must validate both source app and mounted DMG app")

    release = (ROOT / "scripts/run-release-contracts.sh").read_text(encoding="utf-8")
    require(release.count("test-custom-dmg-fresh-resources-contract.py") == 1,
            "custom DMG fresh-resource contract must be registered exactly once")

    print("PASS: custom DMG command selects V70 fresh-resource mode.")
    print("PASS: preservation-safe staging, candidate manifest refresh and guarded promotion are wired.")
    print("PASS: exact V70 source identity and fingerprints are required before promotion.")
    print("PASS: built app and mounted DMG both verify V70 and packaged Hush backend provenance.")
    print("RDT_CONNECT_CUSTOM_DMG_FRESH_RESOURCES_CONTRACT=PASS")


if __name__ == "__main__":
    main()
