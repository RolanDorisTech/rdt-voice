[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$CudaArchitectures,
  [Parameter(Mandatory = $true)][string]$OutputPath
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$architectures = @($CudaArchitectures.Split(';') | ForEach-Object { $_.Trim() })
if ([string]::IsNullOrWhiteSpace($CudaArchitectures) -or
    $CudaArchitectures -match '\s' -or
    @($architectures | Where-Object { $_ -notmatch '^[1-9][0-9]*-(real|virtual)$' }).Count -gt 0 -or
    @($architectures | Select-Object -Unique).Count -ne $architectures.Count) {
  throw 'RDT_CUDA_ARCHITECTURES must contain unique explicit <compute>-real SASS targets and exactly one <compute>-virtual PTX target.'
}
$realArchitectures = @($architectures | Where-Object { $_ -match '-real$' })
$virtualArchitectures = @($architectures | Where-Object { $_ -match '-virtual$' })
if ($realArchitectures.Count -lt 1 -or $virtualArchitectures.Count -ne 1) {
  throw 'RDT_CUDA_ARCHITECTURES requires at least one -real SASS target and exactly one -virtual PTX target.'
}

$runnerArchitecture = [string]$env:RUNNER_ARCH
if ($runnerArchitecture -ne 'X64') {
  throw "Windows ARM64 CUDA worker cross-build requires an X64 host runner; got '$runnerArchitecture'."
}
if ([string]::IsNullOrWhiteSpace($env:ImageOS) -or [string]::IsNullOrWhiteSpace($env:ImageVersion)) {
  throw 'GitHub hosted runner ImageOS and ImageVersion are required for safe worker artifact reuse.'
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$programFilesX86 = [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
$vswhere = Join-Path $programFilesX86 'Microsoft Visual Studio/Installer/vswhere.exe'
if (-not (Test-Path -LiteralPath $vswhere -PathType Leaf)) {
  throw "Visual Studio locator is missing: $vswhere"
}
$vsInstall = & $vswhere -latest -products '*' `
  -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 Microsoft.VisualStudio.Component.VC.Tools.ARM64 `
  -property installationPath | Select-Object -First 1
if (-not $vsInstall -or -not (Test-Path -LiteralPath $vsInstall)) {
  throw 'Visual Studio x64-hosted ARM64 MSVC tools are not installed.'
}
$visualStudioVersion = & $vswhere -latest -products '*' `
  -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 Microsoft.VisualStudio.Component.VC.Tools.ARM64 `
  -property installationVersion | Select-Object -First 1
if (-not $visualStudioVersion) {
  throw 'Could not establish the installed Visual Studio toolchain version.'
}
$devShell = Join-Path $vsInstall 'Common7/Tools/Microsoft.VisualStudio.DevShell.dll'
if (-not (Test-Path -LiteralPath $devShell -PathType Leaf)) {
  throw "Visual Studio developer shell is missing: $devShell"
}
Import-Module $devShell
Enter-VsDevShell -VsInstallPath $vsInstall -SkipAutomaticLocation `
  -DevCmdArguments '-arch=arm64 -host_arch=x64 -no_logo'

$cl = Get-Command cl.exe -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $cl -or $cl.Source -notmatch '[\\/]Hostx64[\\/]arm64[\\/]cl\.exe$') {
  throw 'The active MSVC compiler is not the x64-hosted ARM64-target compiler.'
}
foreach ($tool in @('cmake', 'ninja', 'python', 'curl.exe')) {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
    throw "Required cross-build tool is missing: $tool"
  }
}

$cudaBase = 'https://developer.download.nvidia.com/compute/cuda/13.5.0'
$checksumFile = Join-Path $env:RUNNER_TEMP 'rdt-cuda-13.5-official-md5sum.txt'
curl.exe --fail --location --retry 5 --retry-all-errors --retry-delay 5 `
  --output $checksumFile "$cudaBase/docs/sidebar/md5sum.txt"
if ($LASTEXITCODE -ne 0) {
  throw "NVIDIA CUDA 13.5 checksum manifest download failed: $LASTEXITCODE"
}

function Get-OfficialNvidiaMd5([string]$FileName) {
  $rows = @(Select-String -LiteralPath $checksumFile -SimpleMatch $FileName)
  if ($rows.Count -ne 1) {
    throw "Expected exactly one NVIDIA MD5 entry for $FileName; found $($rows.Count)."
  }
  $match = [regex]::Match($rows[0].Line, '(?i)\b[0-9a-f]{32}\b')
  if (-not $match.Success) { throw "Could not parse NVIDIA MD5 entry for $FileName." }
  return $match.Value.ToLowerInvariant()
}

$clVersion = (& $cl.Source /Bv 2>&1 | Out-String).Trim()
if ([string]::IsNullOrWhiteSpace($clVersion)) {
  throw 'Could not establish the active MSVC compiler version.'
}
$cmakeVersion = (& cmake --version 2>&1 | Out-String).Trim()
$ninjaVersion = (& ninja --version 2>&1 | Out-String).Trim()
$pythonVersion = (& python --version 2>&1 | Out-String).Trim()
$toolVersions = @(
  [pscustomobject]@{ Name = 'CMake'; Version = $cmakeVersion },
  [pscustomobject]@{ Name = 'Ninja'; Version = $ninjaVersion },
  [pscustomobject]@{ Name = 'Python'; Version = $pythonVersion }
)
foreach ($toolInfo in $toolVersions) {
  if ([string]::IsNullOrWhiteSpace($toolInfo.Version)) {
    throw "Could not establish the $($toolInfo.Name) version."
  }
}

$environment = [ordered]@{
  cuda_architectures = ($architectures -join ';')
  runner = [ordered]@{
    runner_os = 'Windows'
    runner_arch = $runnerArchitecture
    system = 'Windows'
    release = [Environment]::OSVersion.Version.ToString()
    machine = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
    image_os = [string]$env:ImageOS
    image_version = [string]$env:ImageVersion
  }
  toolchain = [ordered]@{
    visual_studio_version = [string]$visualStudioVersion
    cl_version = $clVersion
    cmake_version = $cmakeVersion
    ninja_version = $ninjaVersion
    python_version = $pythonVersion
  }
  cuda_installer_md5 = [ordered]@{
    'cuda_13.5.0_windows_x86_64.exe' = Get-OfficialNvidiaMd5 'cuda_13.5.0_windows_x86_64.exe'
    'cuda_cross_arm64_13.5.0_windows.exe' = Get-OfficialNvidiaMd5 'cuda_cross_arm64_13.5.0_windows.exe'
  }
}

$environmentPath = Join-Path $env:RUNNER_TEMP 'rdt-windows-arm64-cuda-worker-environment.json'
$environment | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $environmentPath -Encoding utf8
$helper = Join-Path $repoRoot 'rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py'
python $helper prepare --repo-root $repoRoot --environment-json $environmentPath --output $OutputPath
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the Windows ARM64 CUDA worker input fingerprint.' }
Write-Host "ARM64_CUDA_INPUTS=$OutputPath"
