$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$oldRunnerTemp = $env:RUNNER_TEMP
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) (
    'rdt-artifact-extractor-tests-' + [guid]::NewGuid().ToString('N')
)
[void][System.IO.Directory]::CreateDirectory($testRoot)
$env:RUNNER_TEMP = $testRoot

$helper = Join-Path $PSScriptRoot 'extract-verified-actions-artifact.ps1'

function New-TestZip {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][object[]]$Entries
    )

    $rawDirectory = Join-Path $testRoot "$Name-raw"
    [void][System.IO.Directory]::CreateDirectory($rawDirectory)

    # Deliberately use a non-.zip filename; skip-decompress preserves the
    # server-provided artifact filename, which is not assumed to end in .zip.
    $archivePath = Join-Path $rawDirectory 'artifact-payload'
    $zip = [System.IO.Compression.ZipFile]::Open(
        $archivePath,
        [System.IO.Compression.ZipArchiveMode]::Create
    )

    try {
        foreach ($spec in $Entries) {
            $entry = $zip.CreateEntry($spec.Name)
            if ($spec.Symlink) {
                $entry.ExternalAttributes = -1610612736
                continue
            }

            $stream = $entry.Open()
            try {
                $bytes = [System.Text.Encoding]::UTF8.GetBytes([string]$spec.Content)
                $stream.Write($bytes, 0, $bytes.Length)
            }
            finally {
                $stream.Dispose()
            }
        }
    }
    finally {
        $zip.Dispose()
    }

    return $rawDirectory
}

function Assert-Rejected {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$RawDirectory,
        [Parameter(Mandatory)][string]$Destination,
        [long]$MaximumExpandedBytes = 8589934592,
        [int]$MaximumEntries = 100000
    )

    $rejected = $false
    try {
        & $helper `
            -ArchiveDirectory $RawDirectory `
            -DestinationDirectory $Destination `
            -MaximumExpandedBytes $MaximumExpandedBytes `
            -MaximumEntries $MaximumEntries
    }
    catch {
        $rejected = $true
    }

    if (-not $rejected) {
        throw "SECURITY_TEST_FAILED: extractor accepted invalid fixture '$Name'."
    }
    if (Test-Path -LiteralPath $Destination) {
        throw "SECURITY_TEST_FAILED: rejected fixture created destination '$Destination'."
    }

    Write-Host "ARTIFACT_EXTRACTOR_REJECTED=$Name"
}

try {
    # Valid fixture: raw archive has no .zip suffix and contains nested files.
    $validRaw = New-TestZip -Name 'valid' -Entries @(
        @{ Name = 'manifest.json'; Content = '{"schema":1}' },
        @{ Name = 'worker/rdt_whisper_worker_cuda.exe'; Content = 'PE-fixture' }
    )
    $validDestination = Join-Path $testRoot 'valid-output'
    & $helper -ArchiveDirectory $validRaw -DestinationDirectory $validDestination

    $worker = Join-Path $validDestination 'worker/rdt_whisper_worker_cuda.exe'
    if (-not (Test-Path -LiteralPath $worker -PathType Leaf)) {
        throw 'VALID_EXTRACTION_FAILED: nested worker file is missing.'
    }
    if ((Get-Content -LiteralPath $worker -Raw) -ne 'PE-fixture') {
        throw 'VALID_EXTRACTION_FAILED: extracted worker content differs.'
    }
    if (@(Get-ChildItem -LiteralPath $validRaw -Force).Count -ne 1) {
        throw 'VALID_EXTRACTION_FAILED: raw artifact archive was not preserved.'
    }
    Write-Host 'ARTIFACT_EXTRACTOR_VALID_ARCHIVE=passed'

    # Path traversal must be rejected before any destination is published.
    $traversalRaw = New-TestZip -Name 'traversal' -Entries @(
        @{ Name = '../escaped.txt'; Content = 'outside' }
    )
    Assert-Rejected -Name 'path-traversal' -RawDirectory $traversalRaw `
        -Destination (Join-Path $testRoot 'traversal-output')
    if (Test-Path -LiteralPath (Join-Path $testRoot 'escaped.txt')) {
        throw 'SECURITY_TEST_FAILED: path traversal wrote outside the extraction root.'
    }

    # Windows case-insensitive collisions must fail closed.
    $collisionRaw = New-TestZip -Name 'collision' -Entries @(
        @{ Name = 'Payload/worker.exe'; Content = 'first' },
        @{ Name = 'payload/WORKER.EXE'; Content = 'second' }
    )
    Assert-Rejected -Name 'case-collision' -RawDirectory $collisionRaw `
        -Destination (Join-Path $testRoot 'collision-output')

    # Symlinks must never be recreated from ZIP external attributes.
    $symlinkRaw = New-TestZip -Name 'symlink' -Entries @(
        @{ Name = 'link'; Content = ''; Symlink = $true }
    )
    Assert-Rejected -Name 'symlink' -RawDirectory $symlinkRaw `
        -Destination (Join-Path $testRoot 'symlink-output')

    # Declared expanded size is checked before opening extracted output files.
    $largeRaw = New-TestZip -Name 'size-limit' -Entries @(
        @{ Name = 'large.bin'; Content = ('X' * 1024) }
    )
    Assert-Rejected -Name 'expanded-size-limit' -RawDirectory $largeRaw `
        -Destination (Join-Path $testRoot 'size-limit-output') `
        -MaximumExpandedBytes 128

    # Entry-count bounds are enforced before extraction.
    $countRaw = New-TestZip -Name 'entry-limit' -Entries @(
        @{ Name = 'one.txt'; Content = '1' },
        @{ Name = 'two.txt'; Content = '2' }
    )
    Assert-Rejected -Name 'entry-count-limit' -RawDirectory $countRaw `
        -Destination (Join-Path $testRoot 'entry-limit-output') `
        -MaximumEntries 1

    # An existing destination is never overwritten or merged.
    $existingRaw = New-TestZip -Name 'existing-destination' -Entries @(
        @{ Name = 'new.txt'; Content = 'new' }
    )
    $existingDestination = Join-Path $testRoot 'existing-output'
    [void][System.IO.Directory]::CreateDirectory($existingDestination)
    $marker = Join-Path $existingDestination 'preserve.txt'
    [System.IO.File]::WriteAllText($marker, 'preserve')
    $rejected = $false
    try {
        & $helper -ArchiveDirectory $existingRaw -DestinationDirectory $existingDestination
    }
    catch {
        $rejected = $true
    }
    if (-not $rejected -or (Get-Content -LiteralPath $marker -Raw) -ne 'preserve') {
        throw 'SECURITY_TEST_FAILED: existing destination was not preserved.'
    }
    Write-Host 'ARTIFACT_EXTRACTOR_EXISTING_DESTINATION=preserved'

    Write-Host 'ARTIFACT_EXTRACTOR_ADVERSARIAL_TESTS=PASSED'
}
finally {
    $env:RUNNER_TEMP = $oldRunnerTemp
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
