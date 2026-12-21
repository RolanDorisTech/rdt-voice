[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$OutputDirectory,
  [Parameter(Mandatory = $true)][string]$CudaArchitectures,
  [Parameter(Mandatory = $true)][string]$InputsManifestPath,
  [Parameter(Mandatory = $false)][string]$CheckpointIdentityPath
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$hostArchitecture = [System.Runtime.InteropServices.RuntimeInformation]::ProcessArchitecture.ToString()
if ($hostArchitecture -ne 'X64') {
  throw "The ARM64 CUDA cross-worker must be built on an x64 Windows host; got $hostArchitecture."
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$pinFile = Join-Path $repoRoot 'backend/whisper_cpp/engine-pins.json'
$pins = Get-Content -LiteralPath $pinFile -Raw | ConvertFrom-Json
$sourceCommit = [string]$pins.source_commit
$sourceRepository = [string]$pins.source_repository
if ($sourceCommit -notmatch '^[0-9a-f]{40}$' -or
    $sourceRepository -notmatch '^https://') {
  throw 'The pinned whisper.cpp repository or commit is invalid.'
}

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
foreach ($tool in @('cmake', 'ninja', 'git', 'python')) {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
    throw "Required cross-build tool is missing: $tool"
  }
}
$env:CMAKE_GENERATOR = 'Ninja'
$ninjaCommand = Get-Command ninja.exe -ErrorAction Stop | Select-Object -First 1
$ninjaPath = [System.IO.Path]::GetFullPath($ninjaCommand.Source).Replace('\', '/')

$inputHelper = Join-Path $PSScriptRoot 'prepare-windows-arm64-cuda-worker-inputs.ps1'
$currentInputsPath = Join-Path $env:RUNNER_TEMP 'rdt-windows-arm64-cuda-worker-inputs-rechecked.json'
& $inputHelper -CudaArchitectures $CudaArchitectures -OutputPath $currentInputsPath
if ($LASTEXITCODE -ne 0) { throw 'Could not revalidate the current ARM64 CUDA worker inputs.' }
$preparedInputs = Get-Content -LiteralPath $InputsManifestPath -Raw | ConvertFrom-Json
$recheckedInputs = Get-Content -LiteralPath $currentInputsPath -Raw | ConvertFrom-Json
if ($preparedInputs.input_fingerprint_sha256 -ne $recheckedInputs.input_fingerprint_sha256) {
  throw 'ARM64 CUDA worker build inputs changed after artifact selection; refusing to build against a different fingerprint.'
}

$cudaBase = 'https://developer.download.nvidia.com/compute/cuda/13.5.0'
$checksumFile = Join-Path $env:RUNNER_TEMP 'cuda-13.5-md5sum.txt'
curl.exe --fail --location --retry 5 --retry-all-errors --retry-delay 10 `
  --output $checksumFile "$cudaBase/docs/sidebar/md5sum.txt"
if ($LASTEXITCODE -ne 0) { throw "NVIDIA checksum manifest download failed: $LASTEXITCODE" }

function Get-OfficialNvidiaMd5([string]$FileName) {
  $rows = @(Select-String -LiteralPath $checksumFile -SimpleMatch $FileName)
  if ($rows.Count -ne 1) {
    throw "Expected exactly one NVIDIA MD5 entry for $FileName; found $($rows.Count)."
  }
  $match = [regex]::Match($rows[0].Line, '(?i)\b[0-9a-f]{32}\b')
  if (-not $match.Success) { throw "Could not parse NVIDIA MD5 entry for $FileName." }
  return $match.Value.ToLowerInvariant()
}

function Install-VerifiedCudaComponents(
  [string]$FileName,
  [string[]]$Components
) {
  $installer = Join-Path $env:RUNNER_TEMP $FileName
  $url = "$cudaBase/local_installers/$FileName"
  Write-Host "Downloading official NVIDIA installer: $FileName"
  curl.exe --fail --location --retry 5 --retry-all-errors --retry-delay 10 `
    --output $installer $url
  if ($LASTEXITCODE -ne 0) { throw "NVIDIA installer download failed: $LASTEXITCODE ($FileName)" }
  $expected = Get-OfficialNvidiaMd5 $FileName
  $actual = (Get-FileHash -LiteralPath $installer -Algorithm MD5).Hash.ToLowerInvariant()
  if ($actual -ne $expected) {
    throw "NVIDIA installer MD5 mismatch for $FileName. Expected $expected; got $actual."
  }
  Write-Host "Verified NVIDIA MD5: $actual"
  $process = Start-Process -FilePath $installer `
    -ArgumentList (@('-s') + $Components) -NoNewWindow -Wait -PassThru
  if ($process.ExitCode -notin @(0, 3010)) {
    throw "NVIDIA component installation failed for ${FileName}: $($process.ExitCode)"
  }
  Remove-Item -LiteralPath $installer -Force
}

Install-VerifiedCudaComponents `
  'cuda_13.5.0_windows_x86_64.exe' `
  @('cudart_13.5', 'nvcc_13.5', 'cublas_dev_13.5', 'crt_13.5', 'nvvm_13.5', 'nvptxcompiler_13.5')
Install-VerifiedCudaComponents `
  'cuda_cross_arm64_13.5.0_windows.exe' `
  @('cudart_cross_13.5', 'nvcc_cross_13.5', 'cublas_cross_13.5')

$cudaRoot = Join-Path $env:ProgramFiles 'NVIDIA GPU Computing Toolkit/CUDA/v13.5'
$nvcc = Join-Path $cudaRoot 'bin/nvcc.exe'
$arm64Lib = Join-Path $cudaRoot 'lib/arm64'
if (-not (Test-Path -LiteralPath $nvcc -PathType Leaf)) {
  throw "CUDA 13.5 x64 nvcc compiler is missing: $nvcc"
}
if (-not (Test-Path -LiteralPath $arm64Lib -PathType Container)) {
  throw "CUDA 13.5 ARM64 import-library directory is missing: $arm64Lib"
}
foreach ($library in @('cudart.lib', 'cudart_static.lib', 'cuda.lib', 'cublas.lib', 'cublasLt.lib')) {
  if (-not (Test-Path -LiteralPath (Join-Path $arm64Lib $library) -PathType Leaf)) {
    throw "Required CUDA ARM64 import library is missing: $library"
  }
}
$env:CUDA_PATH = $cudaRoot
$env:CUDAToolkit_ROOT = $cudaRoot
$env:CUDACXX = $nvcc
$env:PATH = "$(Join-Path $cudaRoot 'bin');$env:PATH"
$nvccOutput = & $nvcc --version
if ($LASTEXITCODE -ne 0 -or ($nvccOutput -join "`n") -notmatch 'release 13\.5') {
  throw "Expected CUDA 13.5 nvcc; compiler verification failed: $($nvccOutput -join '; ')"
}
$nvccOutput
python (Join-Path $repoRoot 'rdt_connect/scripts/cuda_architecture_policy.py') `
  --value $CudaArchitectures --nvcc $nvcc
if ($LASTEXITCODE -ne 0) {
  throw 'Configured CUDA SASS/PTX targets are not supported by the CUDA 13.5 cross-build compiler.'
}

$whisperRoot = Join-Path $env:RUNNER_TEMP 'rdt-pinned-whisper-cpp-arm64'
if (Test-Path -LiteralPath $whisperRoot) {
  throw "Refusing to reuse an existing whisper.cpp checkout: $whisperRoot"
}
git clone --no-checkout $sourceRepository $whisperRoot
if ($LASTEXITCODE -ne 0) { throw 'Could not clone the pinned whisper.cpp repository.' }
git -C $whisperRoot fetch --depth 1 origin $sourceCommit
if ($LASTEXITCODE -ne 0) { throw 'Could not fetch the pinned whisper.cpp commit.' }
git -C $whisperRoot checkout --detach $sourceCommit
if ($LASTEXITCODE -ne 0) { throw 'Could not check out the pinned whisper.cpp commit.' }
git -C $whisperRoot submodule update --init --recursive
if ($LASTEXITCODE -ne 0) { throw 'Could not initialize pinned whisper.cpp submodules.' }
$pinReport = Join-Path $env:RUNNER_TEMP 'rdt-arm64-cuda-engine-pin-report.json'
python (Join-Path $repoRoot 'backend/whisper_cpp/scripts/verify_engine_checkout.py') `
  --source $whisperRoot --pins $pinFile --output $pinReport
if ($LASTEXITCODE -ne 0) { throw 'Pinned whisper.cpp source/submodule verification failed.' }

$buildDir = Join-Path $env:RUNNER_TEMP 'rdt-arm64-cuda-worker-build'
$workerSource = Join-Path $repoRoot 'backend/whisper_cpp/worker'
$cudaLib = $arm64Lib.Replace('\', '/')
$cudaRootCmake = $cudaRoot.Replace('\', '/')
if (-not ('RdtCudaPathInterop' -as [type])) {
  Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
using System.Text;
public static class RdtCudaPathInterop {
  [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
  public static extern uint GetShortPathName(
    string longPath, StringBuilder shortPath, uint bufferLength
  );
}
'@
}

function Get-RdtShortPath([string]$Path) {
  $buffer = [System.Text.StringBuilder]::new(32768)
  $written = [RdtCudaPathInterop]::GetShortPathName(
    $Path, $buffer, [uint32]$buffer.Capacity
  )
  if ($written -eq 0 -or $written -ge $buffer.Capacity) {
    throw "Could not normalize MSVC compiler path with GetShortPathName: $Path"
  }
  return $buffer.ToString()
}

$clShortPath = Get-RdtShortPath ([System.IO.Path]::GetFullPath($cl.Source))
$clDirectory = Split-Path -Parent $clShortPath

# Normalize the compiler directory and remove equivalent PATH entries.
$clDirectory = (Split-Path -Parent $clShortPath).TrimEnd('\')
$remainingPathEntries = [System.Collections.Generic.List[string]]::new()

foreach ($pathEntry in ($env:PATH -split ';')) {
  if ([string]::IsNullOrWhiteSpace($pathEntry)) {
    continue
  }

  $candidate = $pathEntry.Trim().Trim('"')
  try {
    $candidateFullPath = [System.IO.Path]::GetFullPath($candidate)
    $candidateShortPath = (Get-RdtShortPath $candidateFullPath).TrimEnd('\')
    if ($candidateShortPath -ieq $clDirectory) {
      continue
    }
  } catch {
    # Preserve unrelated PATH entries that cannot be safely normalized.
  }

  $remainingPathEntries.Add($pathEntry)
}

$env:PATH = "$clDirectory;$($remainingPathEntries -join ';')"

# NVCC must resolve the same textual compiler path CMake receives as -ccbin.
$pathCompilerOutput = @(& where.exe cl.exe)
$whereExitCode = $LASTEXITCODE
if ($whereExitCode -ne 0 -or $pathCompilerOutput.Count -lt 1) {
  throw 'Could not resolve ARM64 MSVC cl.exe through the normalized PATH.'
}

$pathCompilerShortPath = (
  Get-RdtShortPath ([string]$pathCompilerOutput[0]).Trim()
).TrimEnd('\')

if ($pathCompilerShortPath -ine $clShortPath.TrimEnd('\')) {
  throw "PATH cl.exe differs from the selected CMake/NVCC host compiler: PATH=$pathCompilerShortPath CMAKE=$clShortPath"
}

$clPath = $clShortPath.Replace('\', '/')
Write-Host "Verified identical MSVC PATH and CUDA host compiler: $clShortPath"
$nvccPath = $nvcc.Replace('\', '/')
$whisperPath = $whisperRoot.Replace('\', '/')
$toolchainPath = Join-Path $env:RUNNER_TEMP 'rdt-windows-arm64-toolchain.cmake'
$toolchainLines = @(
  'set(CMAKE_SYSTEM_NAME Windows)'
  'set(CMAKE_SYSTEM_PROCESSOR ARM64)'
  "set(CMAKE_C_COMPILER `"$clPath`")"
  "set(CMAKE_CXX_COMPILER `"$clPath`")"
  'set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)'
)
Set-Content -LiteralPath $toolchainPath -Value $toolchainLines -Encoding ascii

$configureArgs = @(
  '-S', $workerSource,
  '-B', $buildDir,
  '-G', 'Ninja',
  "-DCMAKE_MAKE_PROGRAM:FILEPATH=$ninjaPath",
  "-DCMAKE_TOOLCHAIN_FILE:FILEPATH=$toolchainPath",
  '-DCMAKE_SYSTEM_NAME:STRING=Windows',
  '-DCMAKE_SYSTEM_PROCESSOR:STRING=ARM64',
  "-DWHISPER_CPP_SOURCE=$whisperPath",
  "-DRDT_WHISPER_CPP_COMMIT=$sourceCommit",
  '-DRDT_ENABLE_CUDA=ON',
  '-DRDT_ENABLE_VULKAN=OFF',
  '-DRDT_ENABLE_ARM_DOTPROD=OFF',
  "-DCMAKE_CUDA_ARCHITECTURES:STRING=$CudaArchitectures",
  '-DCMAKE_BUILD_TYPE=Release',
  "-DCMAKE_C_COMPILER:FILEPATH=$clPath",
  "-DCMAKE_CXX_COMPILER:FILEPATH=$clPath",
  "-DCMAKE_CUDA_COMPILER:FILEPATH=$nvccPath",
  # MSVC ARM64 is already initialized by Enter-VsDevShell above.
  # Prevent NVCC from invoking vcvarsamd64_arm64.bat a second time.
  '-DCMAKE_CUDA_FLAGS:STRING=--use-local-env',
  "-DCMAKE_CUDA_HOST_COMPILER:FILEPATH=$clPath",
  "-DCUDAToolkit_ROOT=$cudaRootCmake",
  "-DCUDAToolkit_LIBRARY_DIR:PATH=$cudaLib",
  "-DCUDA_CUDART:FILEPATH=$cudaLib/cudart.lib",
  "-DCUDA_cudart_LIBRARY:FILEPATH=$cudaLib/cudart.lib",
  "-DCUDA_cudart_static_LIBRARY:FILEPATH=$cudaLib/cudart_static.lib",
  "-DCUDA_cuda_driver_LIBRARY:FILEPATH=$cudaLib/cuda.lib",
  "-DCUDA_cublas_LIBRARY:FILEPATH=$cudaLib/cublas.lib",
  "-DCUDA_cublasLt_LIBRARY:FILEPATH=$cudaLib/cublasLt.lib"
)

$checkpointHelper = Join-Path $repoRoot 'rdt_connect/scripts/windows_arm64_cuda_build_checkpoint.py'
$checkpointManifestPath = Join-Path $env:RUNNER_TEMP 'rdt-arm64-cuda-ninja-checkpoint.json'
if (-not [string]::IsNullOrWhiteSpace($CheckpointIdentityPath) -and
    (Test-Path -LiteralPath $CheckpointIdentityPath -PathType Leaf)) {
  Write-Host '===== VERIFY RESTORED ARM64 CUDA NINJA CHECKPOINT ====='
  python $checkpointHelper verify `
    --identity $CheckpointIdentityPath `
    --build-dir $buildDir `
    --manifest $checkpointManifestPath
  if ($LASTEXITCODE -ne 0) {
    throw 'ARM64 CUDA checkpoint verification helper failed; refusing to use the restored tree.'
  }
} else {
  Write-Host 'ARM64_CUDA_NINJA_CHECKPOINT=not-available; configuring a fresh build tree'
}

Write-Host '===== CONFIGURE WINDOWS ARM64 CUDA WORKER (X64 HOST) ====='
cmake @configureArgs
if ($LASTEXITCODE -ne 0) { throw "ARM64 CUDA worker CMake configuration failed: $LASTEXITCODE" }

$cmakeCachePath = Join-Path $buildDir 'CMakeCache.txt'
if (-not (Test-Path -LiteralPath $cmakeCachePath -PathType Leaf)) {
  throw "CMake did not produce its expected cache: $cmakeCachePath"
}

$cmakeCacheValues = @{}
foreach ($cacheLine in [System.IO.File]::ReadAllLines($cmakeCachePath)) {
  if ($cacheLine -match '^(?<key>[^#:]+):[^=]*=(?<value>.*)$') {
    $cmakeCacheValues[$Matches['key']] = $Matches['value']
  }
}

$requiredCacheValues = [ordered]@{
  CMAKE_HOME_DIRECTORY = $workerSource
  CMAKE_GENERATOR = 'Ninja'
  CMAKE_MAKE_PROGRAM = $ninjaPath
  CMAKE_BUILD_TYPE = 'Release'
  CMAKE_SYSTEM_NAME = 'Windows'
  CMAKE_SYSTEM_PROCESSOR = 'ARM64'
  CMAKE_TOOLCHAIN_FILE = $toolchainPath
  WHISPER_CPP_SOURCE = $whisperPath
  RDT_WHISPER_CPP_COMMIT = $sourceCommit
  CMAKE_C_COMPILER = $clPath
  CMAKE_CXX_COMPILER = $clPath
  CMAKE_CUDA_COMPILER = $nvccPath
  CMAKE_CUDA_HOST_COMPILER = $clPath
  CMAKE_CUDA_ARCHITECTURES = $CudaArchitectures
  CMAKE_CUDA_FLAGS = '--use-local-env'
  CUDAToolkit_ROOT = $cudaRootCmake
  CUDAToolkit_LIBRARY_DIR = $cudaLib
  CUDA_CUDART = "$cudaLib/cudart.lib"
  CUDA_cudart_LIBRARY = "$cudaLib/cudart.lib"
  CUDA_cudart_static_LIBRARY = "$cudaLib/cudart_static.lib"
  CUDA_cuda_driver_LIBRARY = "$cudaLib/cuda.lib"
  CUDA_cublas_LIBRARY = "$cudaLib/cublas.lib"
  CUDA_cublasLt_LIBRARY = "$cudaLib/cublasLt.lib"
}

$pathCacheKeys = @(
  'CMAKE_HOME_DIRECTORY', 'CMAKE_MAKE_PROGRAM', 'CMAKE_TOOLCHAIN_FILE',
  'WHISPER_CPP_SOURCE', 'CMAKE_C_COMPILER', 'CMAKE_CXX_COMPILER',
  'CMAKE_CUDA_COMPILER', 'CMAKE_CUDA_HOST_COMPILER',
  'CUDAToolkit_ROOT', 'CUDAToolkit_LIBRARY_DIR',
  'CUDA_CUDART', 'CUDA_cudart_LIBRARY', 'CUDA_cudart_static_LIBRARY',
  'CUDA_cuda_driver_LIBRARY', 'CUDA_cublas_LIBRARY', 'CUDA_cublasLt_LIBRARY'
)

foreach ($key in $requiredCacheValues.Keys) {
  if (-not $cmakeCacheValues.ContainsKey($key)) {
    throw "Required ARM64 CUDA CMake cache entry is missing: $key"
  }

  $actualValue = [string]$cmakeCacheValues[$key]
  $expectedValue = [string]$requiredCacheValues[$key]

  if ($key -in $pathCacheKeys) {
    $actualNormalized = [System.IO.Path]::GetFullPath($actualValue).Replace('/', '\').TrimEnd([char[]]@('\','/')).ToLowerInvariant()
    $expectedNormalized = [System.IO.Path]::GetFullPath($expectedValue).Replace('/', '\').TrimEnd([char[]]@('\','/')).ToLowerInvariant()
  } elseif ($key -eq 'CMAKE_CUDA_ARCHITECTURES') {
    $actualNormalized = (($actualValue -split '[;,\s]+' | Where-Object { $_ }) -join ';')
    $expectedNormalized = (($expectedValue -split '[;,\s]+' | Where-Object { $_ }) -join ';')
  } else {
    $actualNormalized = $actualValue.Trim()
    $expectedNormalized = $expectedValue.Trim()
  }

  if ($actualNormalized -cne $expectedNormalized) {
    throw "ARM64 CUDA CMake cache mismatch for $key. Expected '$expectedNormalized', found '$actualNormalized'."
  }
}

Write-Host 'PASS: ARM64 CUDA CMakeCache matches the requested target, compilers, toolkit, source and Ninja configuration.'
Write-Host 'ARM64_CMAKE_TARGET_ARCHITECTURE=ARM64'

Write-Host '===== BUILD WINDOWS ARM64 CUDA WORKER ====='
cmake --build $buildDir --target rdt_whisper_worker --config Release --parallel 2 --verbose
if ($LASTEXITCODE -ne 0) { throw "ARM64 CUDA worker compilation failed: $LASTEXITCODE" }

$builtWorker = Join-Path $buildDir 'bin/rdt_whisper_worker.exe'
if (-not (Test-Path -LiteralPath $builtWorker -PathType Leaf)) {
  throw "CMake did not produce the expected CUDA worker: $builtWorker"
}

function Get-PeMachine([string]$Path) {
  $stream = [IO.File]::OpenRead($Path)
  $reader = [IO.BinaryReader]::new($stream)
  try {
    if ($reader.ReadUInt16() -ne 0x5A4D) { throw "Invalid PE/DOS header: $Path" }
    $stream.Position = 0x3C
    $offset = $reader.ReadInt32()
    $stream.Position = $offset
    if ($reader.ReadUInt32() -ne 0x4550) { throw "Invalid PE signature: $Path" }
    return [int]$reader.ReadUInt16()
  } finally {
    $reader.Dispose()
    $stream.Dispose()
  }
}
$machine = Get-PeMachine $builtWorker
if ($machine -ne 0xAA64) {
  throw ('Cross-built CUDA worker has PE machine 0x{0:X4}; expected ARM64 0xAA64.' -f $machine)
}

$output = [IO.Path]::GetFullPath($OutputDirectory)
if (Test-Path -LiteralPath $output) {
  throw "Refusing to reuse an existing output directory: $output"
}
New-Item -ItemType Directory -Force -Path $output | Out-Null
$workerName = 'rdt_whisper_worker_cuda.exe'
$workerPath = Join-Path $output $workerName
Copy-Item -LiteralPath $builtWorker -Destination $workerPath
$nvccVersion = (& $nvcc --version 2>&1 | Out-String).Trim()
if ($nvccVersion -notmatch 'release 13\.5') {
  throw "Installed CUDA compiler is not verified as 13.5: $nvccVersion"
}
$helper = Join-Path $repoRoot 'rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py'
$manifestPath = Join-Path $output 'rdt_whisper_worker_cuda.manifest.json'
python $helper create `
  --inputs $InputsManifestPath `
  --worker $workerPath `
  --manifest $manifestPath `
  --repository $env:GITHUB_REPOSITORY `
  --run-id $env:GITHUB_RUN_ID `
  --attempt $env:GITHUB_RUN_ATTEMPT `
  --ref $env:GITHUB_REF `
  --commit-sha $env:GITHUB_SHA `
  --nvcc-version $nvccVersion
if ($LASTEXITCODE -ne 0) { throw 'Could not create Windows ARM64 CUDA worker provenance manifest.' }
Write-Host "ARM64_CUDA_WORKER=$workerPath"
Write-Host "ARM64_CUDA_NVCC_VERSION=$nvccVersion"
Write-Host 'ARM64_CUDA_WORKER_PE_MACHINE=0xAA64'
