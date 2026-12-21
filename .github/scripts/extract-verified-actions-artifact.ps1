param(
    [string]$ArchiveDirectory,
    [string]$DestinationDirectory,
    [int]$MaximumEntries = 100000,
    [int]$MaximumPathDepth = 64,
    [long]$MaximumExpandedBytes = 8589934592
)
$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($ArchiveDirectory)) {
    throw 'ArchiveDirectory is required.'
}
if ([string]::IsNullOrWhiteSpace($DestinationDirectory)) {
    throw 'DestinationDirectory is required.'
}
if ($MaximumEntries -lt 1 -or $MaximumEntries -gt 1000000) {
    throw 'MaximumEntries must be between 1 and 1000000.'
}
if ($MaximumPathDepth -lt 1 -or $MaximumPathDepth -gt 256) {
    throw 'MaximumPathDepth must be between 1 and 256.'
}
if ($MaximumExpandedBytes -lt 1 -or $MaximumExpandedBytes -gt 1099511627776) {
    throw 'MaximumExpandedBytes must be between 1 and 1099511627776.'
}
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$archiveRoot = [System.IO.Path]::GetFullPath($ArchiveDirectory)
$destinationRoot = [System.IO.Path]::GetFullPath($DestinationDirectory)

if (-not $env:RUNNER_TEMP) {
    throw 'RUNNER_TEMP is required to constrain artifact extraction paths.'
}

$runnerTemp = [System.IO.Path]::GetFullPath($env:RUNNER_TEMP)
$runnerPrefix = $runnerTemp.TrimEnd([char[]]@('\', '/')) + [System.IO.Path]::DirectorySeparatorChar

foreach ($candidatePath in @($archiveRoot, $destinationRoot)) {
    if (-not $candidatePath.StartsWith(
        $runnerPrefix,
        [System.StringComparison]::OrdinalIgnoreCase
    )) {
        throw "Artifact path is outside RUNNER_TEMP: $candidatePath"
    }
}

if ($archiveRoot.Equals(
    $destinationRoot,
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw 'Raw artifact directory and extraction destination must be different.'
}

if (-not (Test-Path -LiteralPath $archiveRoot -PathType Container)) {
    throw "Raw artifact directory does not exist: $archiveRoot"
}

$archiveRootItem = Get-Item -LiteralPath $archiveRoot -Force
if (($archiveRootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
    throw 'Raw artifact directory must not be a reparse point.'
}

$archiveItems = @(Get-ChildItem -LiteralPath $archiveRoot -Force)
if ($archiveItems.Count -ne 1 -or $archiveItems[0].PSIsContainer) {
    throw "Expected exactly one raw GitHub artifact file in '$archiveRoot'; found $($archiveItems.Count)."
}

$archive = $archiveItems[0]
if (($archive.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
    throw 'Raw artifact file must not be a reparse point.'
}
if ($archive.Length -le 0) {
    throw 'Downloaded GitHub artifact file is empty.'
}

if (Test-Path -LiteralPath $destinationRoot) {
    throw "Extraction destination already exists; refusing to overwrite: $destinationRoot"
}

$destinationParent = [System.IO.Path]::GetDirectoryName($destinationRoot)
if (-not (Test-Path -LiteralPath $destinationParent -PathType Container)) {
    throw "Extraction destination parent does not exist: $destinationParent"
}

$checkPath = $destinationParent
while ($checkPath -and $checkPath.StartsWith(
    $runnerTemp,
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    if (Test-Path -LiteralPath $checkPath) {
        $parentItem = Get-Item -LiteralPath $checkPath -Force
        if (($parentItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Extraction parent contains a reparse point: $checkPath"
        }
    }

    if ($checkPath.Equals($runnerTemp, [System.StringComparison]::OrdinalIgnoreCase)) {
        break
    }
    $checkPath = [System.IO.Path]::GetDirectoryName($checkPath)
}

$zip = $null
$stagingRoot = $null
$expectedFiles = 0
$expectedBytes = [long]0
$actualBytes = [long]0

try {
    $zip = [System.IO.Compression.ZipFile]::OpenRead($archive.FullName)

    if ($zip.Entries.Count -eq 0) {
        throw 'Downloaded GitHub artifact ZIP contains no entries.'
    }
    if ($zip.Entries.Count -gt $MaximumEntries) {
        throw "Artifact ZIP entry count $($zip.Entries.Count) exceeds limit $MaximumEntries."
    }

    $entryKinds = [System.Collections.Generic.Dictionary[string,bool]]::new(
        [System.StringComparer]::OrdinalIgnoreCase
    )
    $validatedEntries = [System.Collections.Generic.List[object]]::new()

    foreach ($archiveEntry in $zip.Entries) {
        $entryName = $archiveEntry.FullName
        $trailingSlash = $entryName.EndsWith('/')
        $relative = $entryName.TrimEnd('/')

        if ([string]::IsNullOrWhiteSpace($entryName) -or
            $entryName.Contains('\') -or
            $entryName.StartsWith('/') -or
            $entryName -match '^[A-Za-z]:' -or
            $entryName -match '(^|/)\.\.?(/|$)' -or
            $entryName.Contains('//')) {
            throw "Unsafe ZIP entry path: '$entryName'"
        }

        if ([string]::IsNullOrWhiteSpace($relative)) {
            throw "Empty normalized ZIP entry path: '$entryName'"
        }

        $segments = $relative.Split('/')
        if ($segments.Length -gt $MaximumPathDepth) {
            throw "ZIP entry exceeds maximum directory depth ${MaximumPathDepth}: '$entryName'"
        }

        foreach ($segment in $segments) {
            if ([string]::IsNullOrWhiteSpace($segment) -or
                $segment.Length -gt 255 -or
                $segment -match '[<>:"\\|?*\x00-\x1F]' -or
                $segment.EndsWith('.') -or
                $segment.EndsWith(' ') -or
                $segment -match '^(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$') {
                throw "ZIP entry contains an invalid Windows path segment: '$segment'"
            }
        }

        $unixType = ([long]$archiveEntry.ExternalAttributes -shr 16) -band 0xF000
        if ($unixType -eq 0xA000) {
            throw "Symbolic links are not accepted in artifact ZIPs: '$entryName'"
        }
        if ($unixType -notin @(0, 0x4000, 0x8000)) {
            throw "Unsupported Unix entry type in artifact ZIP: '$entryName'"
        }

        $windowsAttributes = [long]$archiveEntry.ExternalAttributes -band 0xFFFF
        if (($windowsAttributes -band 0x400) -ne 0) {
            throw "Reparse-point ZIP entries are not accepted: '$entryName'"
        }

        $windowsDirectory = ($windowsAttributes -band 0x10) -ne 0
        $unixDirectory = $unixType -eq 0x4000
        $unixFile = $unixType -eq 0x8000
        $isDirectory = $trailingSlash -or $windowsDirectory -or $unixDirectory

        if ($unixFile -and $isDirectory) {
            throw "ZIP entry has conflicting file and directory metadata: '$entryName'"
        }
        if ($unixDirectory -and -not $isDirectory) {
            throw "ZIP directory metadata is inconsistent: '$entryName'"
        }
        if ($isDirectory -and $archiveEntry.Length -ne 0) {
            throw "ZIP directory entry contains file data: '$entryName'"
        }

        if ($entryKinds.ContainsKey($relative)) {
            throw "Duplicate or case-colliding ZIP entry: '$relative'"
        }
        $entryKinds.Add($relative, $isDirectory)

        $target = [System.IO.Path]::GetFullPath(
            [System.IO.Path]::Combine(
                $destinationRoot,
                $relative.Replace('/', [System.IO.Path]::DirectorySeparatorChar)
            )
        )
        $destinationPrefix = $destinationRoot.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar

        if (-not $target.StartsWith(
            $destinationPrefix,
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw "ZIP entry escapes extraction destination: '$entryName'"
        }

        if (-not $isDirectory) {
            if ($archiveEntry.Length -gt $MaximumExpandedBytes - $expectedBytes) {
                throw "Artifact ZIP expanded size exceeds limit $MaximumExpandedBytes bytes."
            }
            $expectedBytes += $archiveEntry.Length
            $expectedFiles++
        }

        $validatedEntries.Add([pscustomobject]@{
            Entry = $archiveEntry
            Relative = $relative
            Segments = $segments
            IsDirectory = $isDirectory
        })
    }

    # Verify the complete path graph independent of ZIP entry ordering.
    foreach ($item in $validatedEntries) {
        $parts = @()
        for ($index = 0; $index -lt ($item.Segments.Length - 1); $index++) {
            $parts += $item.Segments[$index]
            $parent = [string]::Join('/', [string[]]$parts)
            if ($entryKinds.ContainsKey($parent) -and -not $entryKinds[$parent]) {
                throw "ZIP file/directory path collision at '$parent'."
            }
        }
    }

    if ($expectedFiles -eq 0) {
        throw 'Downloaded GitHub artifact ZIP contains no files.'
    }
    if ($expectedBytes -gt $MaximumExpandedBytes) {
        throw "Artifact ZIP expanded size exceeds limit $MaximumExpandedBytes bytes."
    }

    $stagingName = '.rdt-artifact-extract-' + [guid]::NewGuid().ToString('N')
    $stagingRoot = [System.IO.Path]::GetFullPath(
        (Join-Path $destinationParent $stagingName)
    )
    $stagingPrefix = $stagingRoot.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar

    [void][System.IO.Directory]::CreateDirectory($stagingRoot)

    foreach ($item in $validatedEntries) {
        $relativeWindows = $item.Relative.Replace(
            '/',
            [System.IO.Path]::DirectorySeparatorChar
        )
        $target = [System.IO.Path]::GetFullPath(
            [System.IO.Path]::Combine($stagingRoot, $relativeWindows)
        )

        if (-not $target.StartsWith(
            $stagingPrefix,
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw "Validated ZIP entry unexpectedly escaped staging directory: '$($item.Relative)'"
        }

        if ($item.IsDirectory) {
            [void][System.IO.Directory]::CreateDirectory($target)
            continue
        }

        $targetParent = [System.IO.Path]::GetDirectoryName($target)
        [void][System.IO.Directory]::CreateDirectory($targetParent)

        $archiveEntry = $item.Entry
        $entryBytes = [long]0
        $inputStream = $null
        $outputStream = $null

        try {
            $inputStream = $archiveEntry.Open()
            $outputStream = [System.IO.File]::Open(
                $target,
                [System.IO.FileMode]::CreateNew,
                [System.IO.FileAccess]::Write,
                [System.IO.FileShare]::None
            )

            $buffer = [byte[]]::new(1048576)
            while (($read = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                if ($entryBytes -gt $archiveEntry.Length - $read) {
                    throw "ZIP entry expanded beyond its declared length: '$($item.Relative)'"
                }
                if ($actualBytes -gt $MaximumExpandedBytes - $read) {
                    throw "Artifact ZIP exceeded expanded-byte limit $MaximumExpandedBytes."
                }

                $outputStream.Write($buffer, 0, $read)
                $entryBytes += $read
                $actualBytes += $read
            }

            if ($entryBytes -ne $archiveEntry.Length) {
                throw "ZIP entry length mismatch for '$($item.Relative)': expected $($archiveEntry.Length); received $entryBytes."
            }
        }
        finally {
            if ($null -ne $outputStream) { $outputStream.Dispose() }
            if ($null -ne $inputStream) { $inputStream.Dispose() }
        }
    }

    if ($actualBytes -ne $expectedBytes) {
        throw "Artifact expanded-byte total mismatch: expected $expectedBytes; received $actualBytes."
    }

    $actualFiles = @(
        Get-ChildItem -LiteralPath $stagingRoot -File -Recurse -Force
    )
    if ($actualFiles.Count -ne $expectedFiles) {
        throw "Artifact extraction file-count mismatch: expected $expectedFiles; found $($actualFiles.Count)."
    }
}
catch {
    if ($stagingRoot -and (Test-Path -LiteralPath $stagingRoot)) {
        Write-Host "ARTIFACT_EXTRACTION_PARTIAL_EVIDENCE=$stagingRoot"
    }
    throw
}
finally {
    if ($null -ne $zip) {
        $zip.Dispose()
    }
}

# Publish only a fully extracted and verified tree. The raw outer ZIP remains
# untouched for diagnostics, while existing downstream manifest checks remain
# responsible for validating the inner worker and backend bundle contents.
if (Test-Path -LiteralPath $destinationRoot) {
    throw "Extraction destination appeared during extraction; refusing to overwrite: $destinationRoot"
}

[System.IO.Directory]::Move($stagingRoot, $destinationRoot)

Write-Host "OUTER_GITHUB_ARTIFACT_FILE=$($archive.Name)"
Write-Host "OUTER_GITHUB_ARTIFACT_BYTES=$($archive.Length)"
Write-Host "OUTER_GITHUB_ARTIFACT_FILES=$expectedFiles"
Write-Host "OUTER_GITHUB_ARTIFACT_EXPANDED_BYTES=$actualBytes"
Write-Host "OUTER_GITHUB_ARTIFACT_DESTINATION=$destinationRoot"
Write-Host 'OUTER_GITHUB_ARTIFACT_DIGEST=verified by actions/download-artifact before extraction'
Write-Host 'OUTER_GITHUB_ARTIFACT_RAW_FILE=preserved'
