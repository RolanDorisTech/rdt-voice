[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('x64', 'ARM64')]
    [string]$TargetArch,

    [Parameter(Mandatory)]
    [string]$DestinationDir
)

$ErrorActionPreference = 'Stop'
$arch = if ($TargetArch -eq 'ARM64') { 'arm64' } else { 'x64' }

# Search all standard Visual Studio installation locations.
# Do not depend on vswhere product/component filters: hosted images vary.
$programFilesDirs = @(
    $env:ProgramFiles
    ${env:ProgramFiles(x86)}
) | Where-Object { $_ } | Select-Object -Unique

$redistPatterns = @(
    foreach ($base in $programFilesDirs) {
        Join-Path $base 'Microsoft Visual Studio\*\*\VC\Redist\MSVC'
    }
)

$redistRoots = @(
    Get-ChildItem -Path $redistPatterns -Directory -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending
)

if (-not $redistRoots) {
    throw "No Visual Studio MSVC redistributable folders found. Searched: $($redistPatterns -join '; ')"
}

$archRoot = $null
$selectedVersion = $null
$ompDll = $null
$crtDll = $null

foreach ($root in $redistRoots) {
    $versions = Get-ChildItem -LiteralPath $root.FullName -Directory |
        Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } |
        Sort-Object { [version]$_.Name } -Descending
    foreach ($version in $versions) {
        $candidateRoot = Join-Path $version.FullName $arch
        if (-not (Test-Path $candidateRoot)) { continue }

        $candidateOmp = Get-ChildItem -LiteralPath $candidateRoot `
            -Recurse -File -Filter 'vcomp140.dll' |
            Select-Object -First 1

        $candidateCrt = Get-ChildItem -LiteralPath $candidateRoot `
            -Recurse -File -Filter 'vcruntime140.dll' |
            Where-Object { $_.Directory.Name -match '^Microsoft\.VC\d+\.CRT$' } |
            Select-Object -First 1

        if ($candidateOmp -and $candidateCrt) {
            $archRoot = $candidateRoot
            $selectedVersion = $version.Name
            $ompDll = $candidateOmp
            $crtDll = $candidateCrt
            break
        }
    }

    if ($ompDll -and $crtDll) { break }
}

if (-not $ompDll -or -not $crtDll) {
    throw "Could not locate matching $TargetArch vcruntime140.dll and vcomp140.dll in the discovered redistributable folders."
}

New-Item -ItemType Directory -Force -Path $DestinationDir | Out-Null

$runtimeDirs = @(
    $crtDll.Directory.FullName
    $ompDll.Directory.FullName
) | Select-Object -Unique

# Verify selected CRT/OpenMP DLL PE headers before copying any runtime files.
function Get-RdtPeMachine([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    $reader = [System.IO.BinaryReader]::new($stream)
    try {
        if ($stream.Length -lt 0x40) { throw "Truncated DOS header: $Path" }
        if ($reader.ReadUInt16() -ne 0x5A4D) { throw "Invalid DOS header: $Path" }
        $stream.Position = 0x3C
        $peOffset = $reader.ReadInt32()
        if ($peOffset -lt 0x40 -or $peOffset -gt ($stream.Length - 6)) {
            throw "Invalid PE header offset: $Path"
        }
        $stream.Position = $peOffset
        if ($reader.ReadUInt32() -ne 0x4550) { throw "Invalid PE signature: $Path" }
        return [int]$reader.ReadUInt16()
    } finally {
        $reader.Dispose()
        $stream.Dispose()
    }
}

$expectedMachine = if ($TargetArch -eq 'ARM64') { 0xAA64 } else { 0x8664 }
$requiredRuntimeNames = @('vcruntime140.dll', 'vcomp140.dll')
$verifiedRuntimeDlls = @{}
foreach ($runtimeDir in $runtimeDirs) {
    if (-not (Test-Path -LiteralPath $runtimeDir -PathType Container)) {
        throw "Selected MSVC runtime directory is missing: $runtimeDir"
    }
    $runtimeDlls = @(Get-ChildItem -LiteralPath $runtimeDir -File -Filter '*.dll')
    if ($runtimeDlls.Count -eq 0) {
        throw "Selected MSVC runtime directory contains no DLLs: $runtimeDir"
    }
    foreach ($runtimeDll in $runtimeDlls) {
        # Emit source evidence before PE parsing or mismatch handling.
        $runtimeHash = (Get-FileHash -LiteralPath $runtimeDll.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        Write-Host ("MSVC_RUNTIME_CANDIDATE_SOURCE={0}|{1}|{2}" -f $runtimeDll.Name, $runtimeDll.FullName, $runtimeHash)
        try {
            $machine = Get-RdtPeMachine $runtimeDll.FullName
        } catch {
            if ($requiredRuntimeNames -contains $runtimeDll.Name) {
                throw "Required MSVC runtime has an invalid PE header: $($runtimeDll.FullName): $($_.Exception.Message)"
            }
            Write-Warning ("MSVC_RUNTIME_OPTIONAL_DLL_EXCLUDED={0}|PE_PARSE_FAILED|{1}" -f $runtimeDll.Name, $runtimeDll.FullName)
            continue
        }
        Write-Host ("MSVC_RUNTIME_CANDIDATE_MACHINE={0}|0x{1:X4}" -f $runtimeDll.Name, $machine)
        if ($machine -ne $expectedMachine) {
            if ($requiredRuntimeNames -contains $runtimeDll.Name) {
                throw (
                    "Refusing to copy wrong-architecture MSVC runtime: {0}; " +
                    "expected {1} PE 0x{2:X4}, found 0x{3:X4}." -f
                    $runtimeDll.FullName, $TargetArch, $expectedMachine, $machine
                )
            }
            Write-Warning ("MSVC_RUNTIME_OPTIONAL_DLL_EXCLUDED={0}|WRONG_PE_MACHINE|0x{1:X4}|expected=0x{2:X4}|{3}" -f $runtimeDll.Name, $machine, $expectedMachine, $runtimeDll.FullName)
            continue
        }
        $verifiedRuntimeDlls[$runtimeDll.FullName] = $runtimeDll
    }
}
foreach ($required in $requiredRuntimeNames) {
    $verifiedRequired = @($verifiedRuntimeDlls.Values | Where-Object { $_.Name -ieq $required })
    if ($verifiedRequired.Count -eq 0) {
        throw "Required $TargetArch MSVC runtime DLL is missing or has the wrong PE architecture: $required"
    }
}
Write-Host "Verified selected MSVC runtime DLL architecture: $TargetArch"
Write-Host "MSVC_RUNTIME_TARGET_ARCH=$TargetArch"
Write-Host "MSVC_RUNTIME_SELECTED_ROOT=$archRoot"
Write-Host "MSVC_RUNTIME_SELECTED_VERSION=$selectedVersion"
Write-Host "MSVC_RUNTIME_CRT_DIRECTORY=$($crtDll.Directory.FullName)"
Write-Host "MSVC_RUNTIME_OPENMP_DIRECTORY=$($ompDll.Directory.FullName)"
$sourceRuntimeNames = @('vcruntime140.dll', 'vcruntime140_1.dll', 'vcomp140.dll')
foreach ($runtimeName in $sourceRuntimeNames) {
    $sourceFound = $false
    foreach ($runtimeDir in $runtimeDirs) {
        $runtimePath = Join-Path $runtimeDir $runtimeName
        if (Test-Path -LiteralPath $runtimePath -PathType Leaf) {
            $sourceFound = $true
            $runtimeHash = (Get-FileHash -LiteralPath $runtimePath -Algorithm SHA256).Hash.ToLowerInvariant()
            Write-Host "MSVC_RUNTIME_SOURCE=$runtimeName|$runtimePath|$runtimeHash"
        }
    }
    if (-not $sourceFound) {
        Write-Host "MSVC_RUNTIME_SOURCE_NOT_PRESENT=$runtimeName"
    }
}
foreach ($runtimeDir in $runtimeDirs) {
    Get-ChildItem -LiteralPath $runtimeDir -File |
        ForEach-Object {
            if ($_.Extension -ieq '.dll' -and -not $verifiedRuntimeDlls.ContainsKey($_.FullName)) {
                Write-Host "MSVC_RUNTIME_DLL_NOT_STAGED=$($_.Name)|$($_.FullName)"
            } else {
                Copy-Item -LiteralPath $_.FullName -Destination $DestinationDir -Force
            }
        }
}

foreach ($required in $requiredRuntimeNames) {
    $stagedPath = Join-Path $DestinationDir $required
    if (-not (Test-Path -LiteralPath $stagedPath -PathType Leaf)) {
        throw "Runtime staging failed: $required was not copied."
    }
    $stagedMachine = Get-RdtPeMachine $stagedPath
    if ($stagedMachine -ne $expectedMachine) {
        throw "Runtime staging produced wrong-architecture required DLL: $stagedPath"
    }
}

Write-Host "Staged $TargetArch MSVC CRT and OpenMP runtime."
Write-Host "Source: $archRoot"
