from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "rdt_connect" / "scripts" / "copy-msvc-runtime.ps1"


def test_runtime_copier_maps_target_architecture_to_pe_machine() -> None:
    source = SCRIPT.read_text(encoding="utf-8-sig")

    assert "$TargetArch -eq 'ARM64'" in source
    assert "0xAA64" in source
    assert "0x8664" in source
    assert "$expectedMachine" in source


def test_runtime_copier_parses_and_validates_pe_headers() -> None:
    source = SCRIPT.read_text(encoding="utf-8-sig")

    assert source.count("function Get-RdtPeMachine") == 1
    assert "0x5A4D" in source
    assert "0x3C" in source
    assert "0x4550" in source
    assert "ReadUInt16()" in source
    assert "ReadUInt32()" in source
    assert "Dispose()" in source


def test_every_selected_runtime_dll_is_checked_before_copy() -> None:
    source = SCRIPT.read_text(encoding="utf-8-sig")

    enumerate_marker = "$runtimeDlls = @(Get-ChildItem"
    validation_marker = "$machine = Get-RdtPeMachine $runtimeDll.FullName"
    mismatch_marker = "if ($machine -ne $expectedMachine)"
    copy_pattern = re.compile(
        r"(?m)^[ \t]*Copy-Item\s+-LiteralPath\s+\$_.FullName"
    )

    enumerate_index = source.find(enumerate_marker)
    validation_index = source.find(validation_marker)
    mismatch_index = source.find(mismatch_marker)
    copy_match = copy_pattern.search(source)

    assert enumerate_index >= 0
    assert validation_index > enumerate_index
    assert mismatch_index > validation_index
    assert copy_match is not None
    assert mismatch_index < copy_match.start()


def test_required_runtime_mismatch_aborts_but_optional_auxiliary_dll_is_excluded() -> None:
    source = SCRIPT.read_text(encoding="utf-8-sig")

    assert "$requiredRuntimeNames = @('vcruntime140.dll', 'vcomp140.dll')" in source
    assert "if ($requiredRuntimeNames -contains $runtimeDll.Name)" in source
    assert "Refusing to copy wrong-architecture MSVC runtime:" in source
    assert "MSVC_RUNTIME_OPTIONAL_DLL_EXCLUDED=" in source
    assert "$verifiedRuntimeDlls[$runtimeDll.FullName] = $runtimeDll" in source
    assert "-not $verifiedRuntimeDlls.ContainsKey($_.FullName)" in source
    assert "MSVC_RUNTIME_DLL_NOT_STAGED=" in source

    # Required DLLs are rechecked after copying, not merely checked for presence.
    assert "$stagedMachine = Get-RdtPeMachine $stagedPath" in source
    assert "Runtime staging produced wrong-architecture required DLL:" in source


def test_runtime_copier_emits_source_path_and_sha256_provenance() -> None:
    source = SCRIPT.read_text(encoding="utf-8-sig")

    assert 'MSVC_RUNTIME_TARGET_ARCH=$TargetArch' in source
    assert 'MSVC_RUNTIME_SELECTED_ROOT=$archRoot' in source
    assert 'MSVC_RUNTIME_CRT_DIRECTORY=' in source
    assert 'MSVC_RUNTIME_OPENMP_DIRECTORY=' in source

    assert "vcruntime140.dll" in source
    assert "vcruntime140_1.dll" in source
    assert "vcomp140.dll" in source

    assert (
        'MSVC_RUNTIME_SOURCE=$runtimeName|$runtimePath|$runtimeHash'
        in source
    )
    assert (
        'MSVC_RUNTIME_SOURCE_NOT_PRESENT=$runtimeName'
        in source
    )
    assert (
        'Get-FileHash -LiteralPath $runtimePath -Algorithm SHA256'
        in source
    )

def test_runtime_copier_selects_latest_numeric_redist_version() -> None:
    source = SCRIPT.read_text(encoding="utf-8-sig")

    version_query = "$versions = Get-ChildItem -LiteralPath $root.FullName -Directory |"
    numeric_filter = (
        "Where-Object { $_.Name -match '^\\d+\\.\\d+\\.\\d+$' } |"
    )
    numeric_sort = "Sort-Object { [version]$_.Name } -Descending"
    consumer = "foreach ($version in $versions)"

    assert version_query in source
    assert numeric_filter in source
    assert numeric_sort in source
    assert consumer in source

    assert (
        source.index(version_query)
        < source.index(numeric_filter)
        < source.index(numeric_sort)
        < source.index(consumer)
    )

    assert "$selectedVersion = $version.Name" in source
    assert (
        'MSVC_RUNTIME_SELECTED_VERSION=$selectedVersion'
        in source
    )

def test_runtime_source_fingerprints_are_logged_after_pe_validation_and_before_copy() -> None:
    source = SCRIPT.read_text(encoding="utf-8-sig")

    validation = "$machine = Get-RdtPeMachine $runtimeDll.FullName"
    success = (
        'Write-Host "Verified selected MSVC runtime DLL architecture: $TargetArch"'
    )
    provenance = 'Write-Host "MSVC_RUNTIME_TARGET_ARCH=$TargetArch"'
    fingerprint = (
        "$runtimeHash = (Get-FileHash -LiteralPath $runtimePath "
        "-Algorithm SHA256).Hash.ToLowerInvariant()"
    )
    copy = "Copy-Item -LiteralPath $_.FullName"

    validation_index = source.find(validation)
    success_index = source.find(success)
    provenance_index = source.find(provenance)
    fingerprint_index = source.find(fingerprint)
    copy_index = source.find(copy)

    assert min(
        validation_index,
        success_index,
        provenance_index,
        fingerprint_index,
        copy_index,
    ) >= 0

    assert validation_index < success_index
    assert success_index < provenance_index
    assert provenance_index < fingerprint_index < copy_index

    assert "MSVC_RUNTIME_SELECTED_VERSION=$selectedVersion" in source
    assert "MSVC_RUNTIME_CRT_DIRECTORY=" in source
    assert "MSVC_RUNTIME_OPENMP_DIRECTORY=" in source

def test_runtime_mismatch_emits_source_path_hash_and_machine_before_rejection() -> None:
    source = SCRIPT.read_text(encoding="utf-8-sig")

    source_hash = (
        "$runtimeHash = (Get-FileHash -LiteralPath $runtimeDll.FullName "
        "-Algorithm SHA256).Hash.ToLowerInvariant()"
    )
    source_log = (
        'Write-Host ("MSVC_RUNTIME_CANDIDATE_SOURCE={0}|{1}|{2}" -f'
    )
    pe_parse = "$machine = Get-RdtPeMachine $runtimeDll.FullName"
    machine_log = (
        'Write-Host ("MSVC_RUNTIME_CANDIDATE_MACHINE={0}|0x{1:X4}" -f'
    )
    mismatch = "if ($machine -ne $expectedMachine)"
    rejection = "Refusing to copy wrong-architecture MSVC runtime:"

    markers = (
        source_hash,
        source_log,
        pe_parse,
        machine_log,
        mismatch,
        rejection,
    )
    positions = [source.find(marker) for marker in markers]

    assert all(position >= 0 for position in positions)
    assert positions == sorted(positions)

    assert positions[0] < positions[1] < positions[2]
    assert positions[2] < positions[3] < positions[4] < positions[5]

    assert "$runtimeDll.Name" in source[
        positions[1]:positions[2]
    ]
    assert "$runtimeDll.FullName" in source[
        positions[1]:positions[2]
    ]
    assert "$runtimeHash" in source[
        positions[1]:positions[2]
    ]
