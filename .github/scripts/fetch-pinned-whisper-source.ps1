[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$RepoRoot,
  [Parameter(Mandatory = $true)][string]$Destination
)
$ErrorActionPreference = 'Stop'
$pinPath = Join-Path $RepoRoot 'backend/whisper_cpp/engine-pins.json'
$pins = Get-Content -LiteralPath $pinPath -Raw | ConvertFrom-Json
$sourceUrl = [string]$pins.source_repository
$sourceCommit = [string]$pins.source_commit
if ($sourceUrl -notmatch '^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?$') {
  throw "Pinned whisper.cpp repository URL is invalid: '$sourceUrl'."
}
if ($sourceCommit -notmatch '^[0-9a-f]{40}$') {
  throw "Pinned whisper.cpp commit identity is invalid: '$sourceCommit'."
}
if (Test-Path -LiteralPath $Destination) {
  if (-not (Test-Path -LiteralPath (Join-Path $Destination '.git') -PathType Container)) {
    throw "Existing whisper.cpp source destination is not a Git checkout: $Destination"
  }
} else {
  git clone --filter=blob:none --no-checkout $sourceUrl $Destination
  if ($LASTEXITCODE -ne 0) { throw 'Could not clone the pinned whisper.cpp repository.' }
}
git -C $Destination fetch --depth 1 origin $sourceCommit
if ($LASTEXITCODE -ne 0) { throw 'Could not fetch the pinned whisper.cpp commit.' }
git -C $Destination checkout --detach $sourceCommit
if ($LASTEXITCODE -ne 0) { throw 'Could not check out the pinned whisper.cpp commit.' }
git -C $Destination submodule update --init --recursive
if ($LASTEXITCODE -ne 0) { throw 'Could not initialize pinned whisper.cpp submodules.' }
$actual = (git -C $Destination rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $actual -ne $sourceCommit) {
  throw "whisper.cpp checkout differs from the required pin. Expected $sourceCommit; got $actual."
}
$status = git -C $Destination status --porcelain --untracked-files=all
if ($LASTEXITCODE -ne 0 -or $status) { throw 'Pinned whisper.cpp checkout is not clean after submodule initialization.' }
"WHISPER_CPP_SOURCE=$Destination" | Out-File $env:GITHUB_ENV -Encoding utf8 -Append
Write-Host "Verified pinned whisper.cpp source: $actual"
