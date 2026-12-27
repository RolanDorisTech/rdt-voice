[CmdletBinding()]
param(
  [ValidateSet('x64','ARM64')][string]$TargetArch = '',
  [string]$Python = '',
  [string]$FfmpegDir = $env:RDT_FFMPEG_DIR,
  [string]$WhisperCppSource = $env:WHISPER_CPP_SOURCE,
  [switch]$EnableVulkan,
  [switch]$EnableCuda,
  [string]$PrebuiltCudaWorker = '',
  [string]$PrebuiltCudaWorkerManifest = '',
  [string]$CudaArchitectures = $env:RDT_CUDA_ARCHITECTURES,
  [switch]$RequireGpuWorker,
  [switch]$WorkerOnly,
  [string]$WorkerVariant = '',
  [string]$WorkerOutputDirectory = '',
  [string]$PrebuiltWorkerComponentsDirectory = ''
)
$ErrorActionPreference = 'Stop'

# RDT_CONNECT_EMBEDDED_VOICE_PREFLIGHT
$RdtConnectScriptDir = $PSScriptRoot
if (-not $WorkerOnly) {
  $RdtConnectRoot = Split-Path -Parent $RdtConnectScriptDir
  Push-Location $RdtConnectRoot
  try {
      & node (Join-Path $RdtConnectScriptDir "prepare-embedded-rdt-voice.mjs")
      if ($LASTEXITCODE -ne 0) { throw "Embedded RDT Voice preflight failed." }
  } finally {
      Pop-Location
  }
}

if ($WorkerOnly) {
  $validWorkerVariants = @('cpu', 'cuda', 'vulkan', 'dotprod')
  if ([string]::IsNullOrWhiteSpace($WorkerVariant) -or
      $validWorkerVariants -notcontains $WorkerVariant -or
      [string]::IsNullOrWhiteSpace($WorkerOutputDirectory)) {
    throw 'Worker-only mode requires one known -WorkerVariant and a -WorkerOutputDirectory.'
  }
  if ($RequireGpuWorker -or $PrebuiltCudaWorker -or $PrebuiltCudaWorkerManifest -or $PrebuiltWorkerComponentsDirectory) {
    throw 'Worker-only mode does not accept full-bundle GPU requirements or prebuilt worker package inputs.'
  }
} elseif ($WorkerVariant -or $WorkerOutputDirectory) {
  throw '-WorkerVariant and -WorkerOutputDirectory are valid only with -WorkerOnly.'
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$ProjectDir = Join-Path $RepoRoot 'rdt_connect'
$ResourceRoot = Join-Path $ProjectDir 'src-tauri/resources'
$PinFile = Join-Path $RepoRoot 'backend/whisper_cpp/engine-pins.json'
$Pins = Get-Content $PinFile -Raw | ConvertFrom-Json
if (-not $TargetArch) {
  $machine = [System.Runtime.InteropServices.RuntimeInformation]::ProcessArchitecture.ToString()
  $TargetArch = if ($machine -eq 'Arm64') { 'ARM64' } elseif ($machine -eq 'X64') { 'x64' } else { throw "Unsupported native build architecture: $machine" }
}
$nativeMachine = [System.Runtime.InteropServices.RuntimeInformation]::ProcessArchitecture.ToString()
$expectedMachine = if ($TargetArch -eq 'ARM64') { 'Arm64' } else { 'X64' }
if ($nativeMachine -ne $expectedMachine) { throw "A native $TargetArch build requires a native $TargetArch process. Current Python/PowerShell architecture is $nativeMachine." }
if ($WorkerOnly) {
  if ($WorkerVariant -eq 'dotprod' -and $TargetArch -ne 'ARM64') {
    throw 'The dot-product worker is supported only for native Windows ARM64.'
  }
  if ($WorkerVariant -eq 'cuda' -and $TargetArch -eq 'ARM64') {
    throw 'Windows ARM64 CUDA must use the existing verified x64-host cross-build artifact.'
  }
  $expectedCuda = $WorkerVariant -eq 'cuda'
  $expectedVulkan = $WorkerVariant -eq 'vulkan'
  if ([bool]$EnableCuda -ne $expectedCuda) {
    throw 'Worker-only CUDA mode must enable CUDA only for the CUDA component.'
  }
  if ([bool]$EnableVulkan -ne $expectedVulkan) {
    throw 'Worker-only Vulkan mode must enable Vulkan only for the Vulkan component.'
  }
}
if (-not $Python) { $Python = (Get-Command py -ErrorAction SilentlyContinue).Source }
if (-not $Python) { throw 'Python launcher/executable missing. Provide -Python with a native Python 3.13.16 executable.' }
$pyInfo = & $Python -c 'import platform,sys; print("%d.%d.%d|%s" % (*sys.version_info[:3], platform.machine()))'
if ($LASTEXITCODE -ne 0 -or -not $pyInfo.StartsWith('3.13.16|')) { throw "Requires Python 3.13.16 for reproducible qualification; found: $pyInfo" }
if (-not $WorkerOnly) {
  if (-not $FfmpegDir -or -not (Test-Path (Join-Path $FfmpegDir 'ffmpeg.exe')) -or -not (Test-Path (Join-Path $FfmpegDir 'ffprobe.exe'))) {
    throw 'Set RDT_FFMPEG_DIR to a verified native-architecture FFmpeg distribution containing ffmpeg.exe, ffprobe.exe, and its license notices. The script will not download or guess binaries.'
  }
  $noticesRoot = Join-Path $RepoRoot 'licenses/third-party'
  if (-not (Test-Path (Join-Path $noticesRoot 'opencc-js/NOTICE.md'))) { throw 'Required OpenCC-JS notice is missing.' }
  $directRequirements = Join-Path $RepoRoot 'backend/windows/requirements-windows.txt'
  $RequirementsLock = if ($TargetArch -eq 'ARM64') {
    Join-Path $RepoRoot 'backend/windows/requirements-windows-arm64.txt'
  } else {
    Join-Path $RepoRoot 'backend/windows/requirements-windows-x64.txt'
  }
  if (-not (Test-Path -LiteralPath $RequirementsLock -PathType Leaf)) {
    throw "Required architecture-specific hash lock is missing: $RequirementsLock. Generate and qualify it on the target architecture; direct requirements are not a release-install fallback."
  }
}

$buildRoot = Join-Path $ProjectDir "build/windows-$TargetArch"
$venv = Join-Path $buildRoot 'venv'
$pythonExe = Join-Path $venv 'Scripts/python.exe'
if ($WorkerOnly) {
  # Native worker compilation uses the pinned interpreter, not the app venv.
  $pythonExe = $Python
} else {
  if (-not (Test-Path $pythonExe)) { & $Python -m venv $venv; if ($LASTEXITCODE -ne 0) { throw 'Could not create isolated native build venv.' } }
  $pythonVersion = & $pythonExe -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])'
  if ($pythonVersion -ne '3.13.16') { throw "Build venv has Python $pythonVersion, expected 3.13.16." }

  & $pythonExe (Join-Path $RepoRoot 'backend/windows/scripts/validate_windows_requirements_lock.py') --lock $RequirementsLock --target-arch $TargetArch --direct-requirements $directRequirements
  if ($LASTEXITCODE -ne 0) { throw "Architecture-specific dependency lock validation failed for $TargetArch." }

  & $pythonExe -m pip install --disable-pip-version-check --require-hashes --only-binary=:all: -r $RequirementsLock
  if ($LASTEXITCODE -ne 0) { throw "Hash-verified binary-wheel dependency installation failed for $TargetArch." }
}

if (-not $WhisperCppSource) {
  $WhisperCppSource = Join-Path $buildRoot 'whisper.cpp'
  if (-not (Test-Path (Join-Path $WhisperCppSource '.git'))) {
    New-Item -ItemType Directory -Force -Path $buildRoot | Out-Null
    git clone --no-checkout $Pins.source_repository $WhisperCppSource
    if ($LASTEXITCODE -ne 0) { throw 'Could not clone whisper.cpp.' }
  }
  git -C $WhisperCppSource fetch --depth 1 origin $Pins.source_commit
  if ($LASTEXITCODE -ne 0) { throw 'Could not fetch the pinned whisper.cpp commit.' }
  git -C $WhisperCppSource checkout --detach $Pins.source_commit
  if ($LASTEXITCODE -ne 0) { throw 'Could not detach at the pinned whisper.cpp commit.' }
  git -C $WhisperCppSource submodule update --init --recursive
  if ($LASTEXITCODE -ne 0) { throw 'Could not initialize pinned whisper.cpp submodules.' }
}
& $pythonExe (Join-Path $RepoRoot 'backend/whisper_cpp/scripts/verify_engine_checkout.py') --source $WhisperCppSource --pins $PinFile --output (Join-Path $buildRoot 'engine-pin-report.json')
if ($LASTEXITCODE -ne 0) { throw 'whisper.cpp source/submodule pin verification failed.' }
$whisperCmakeLists = Join-Path $WhisperCppSource 'CMakeLists.txt'
if (-not (Test-Path -LiteralPath $whisperCmakeLists -PathType Leaf)) {
  throw "Pinned whisper.cpp CMakeLists.txt is missing at: $WhisperCppSource"
}
$WhisperCppSource = (Resolve-Path -LiteralPath $WhisperCppSource).Path
$cmakeWhisperSource = $WhisperCppSource.Replace('\', '/')
Write-Host "Verified whisper.cpp source root: $cmakeWhisperSource"

$hasPrebuiltCudaWorker = -not [string]::IsNullOrWhiteSpace($PrebuiltCudaWorker)
$hasPrebuiltCudaManifest = -not [string]::IsNullOrWhiteSpace($PrebuiltCudaWorkerManifest)
if ($hasPrebuiltCudaWorker -ne $hasPrebuiltCudaManifest) {
  throw 'A prebuilt CUDA worker and its manifest must be supplied together.'
}
if ($hasPrebuiltCudaWorker -and (-not $EnableCuda -or $TargetArch -ne 'ARM64')) {
  throw 'The prebuilt CUDA worker handoff is supported only for an enabled ARM64 CUDA package.'
}
if ($EnableCuda) {
  $cudaArchitectureList = @($CudaArchitectures -split ';' | ForEach-Object { $_.Trim() })
  if ([string]::IsNullOrWhiteSpace($CudaArchitectures) -or
      $CudaArchitectures -match '\s' -or
      @($cudaArchitectureList | Where-Object { $_ -notmatch '^[1-9][0-9]*-(real|virtual)$' }).Count -gt 0 -or
      @($cudaArchitectureList | Select-Object -Unique).Count -ne $cudaArchitectureList.Count) {
    throw 'RDT_CUDA_ARCHITECTURES must contain unique explicit <compute>-real SASS targets and exactly one <compute>-virtual PTX target.'
  }
  $realCudaArchitectures = @($cudaArchitectureList | Where-Object { $_ -match '-real$' })
  $virtualCudaArchitectures = @($cudaArchitectureList | Where-Object { $_ -match '-virtual$' })
  if ($realCudaArchitectures.Count -lt 1 -or $virtualCudaArchitectures.Count -ne 1) {
    throw 'RDT_CUDA_ARCHITECTURES requires at least one -real SASS target and exactly one -virtual PTX target.'
  }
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

function Invoke-NativeVisibleProcess {
  param(
    [Parameter(Mandatory)][object]$FilePath,
    [Parameter(Mandatory)][string[]]$ArgumentList,
    [ValidateRange(1, 3600)][int]$TimeoutSeconds = 840
  )

  if ($FilePath -is [System.Array]) {
    $candidatePaths = @(
      foreach ($candidate in $FilePath) {
        $candidateValue = $null

        if ($candidate -is [string]) {
          $candidateValue = $candidate
        } elseif ($candidate -is [System.Management.Automation.CommandInfo]) {
          $candidateValue = $candidate.Source
          if ([string]::IsNullOrWhiteSpace([string]$candidateValue)) {
            $candidateValue = $candidate.Path
          }
        } elseif ($candidate -is [System.IO.FileInfo]) {
          $candidateValue = $candidate.FullName
        } elseif ($null -ne $candidate) {
          $sourceProperty = $candidate.PSObject.Properties['Source']
          $pathProperty = $candidate.PSObject.Properties['Path']
          if ($sourceProperty -and $sourceProperty.Value -is [string]) {
            $candidateValue = $sourceProperty.Value
          } elseif ($pathProperty -and $pathProperty.Value -is [string]) {
            $candidateValue = $pathProperty.Value
          }
        }

        if (-not [string]::IsNullOrWhiteSpace([string]$candidateValue) -and
            (Test-Path -LiteralPath $candidateValue -PathType Leaf)) {
          (Resolve-Path -LiteralPath $candidateValue -ErrorAction Stop).Path
        }
      }
    )

    $uniqueCandidatePaths = @($candidatePaths | Select-Object -Unique)
    if ($uniqueCandidatePaths.Count -eq 0) {
      throw "Native process FilePath array contains no existing executable path."
    }

    # Preserve caller order: Get-Command/runner discovery order expresses
    # executable precedence. Select the first existing path deterministically.
    $FilePath = [string]$uniqueCandidatePaths[0]
    if ($uniqueCandidatePaths.Count -gt 1) {
      $candidateMessage = (
        "Native process resolved {0} executable candidates; selected first " +
        "valid candidate in caller order: {1}"
      ) -f $uniqueCandidatePaths.Count, $FilePath
      Write-Host $candidateMessage
    }
  }

  if ($FilePath -is [System.Management.Automation.CommandInfo]) {
    $sourceProperty = $FilePath.PSObject.Properties['Source']
    $pathProperty = $FilePath.PSObject.Properties['Path']
    if ($sourceProperty -and $sourceProperty.Value -is [string] -and
        -not [string]::IsNullOrWhiteSpace($sourceProperty.Value)) {
      $FilePath = $sourceProperty.Value
    } elseif ($pathProperty -and $pathProperty.Value -is [string]) {
      $FilePath = $pathProperty.Value
    }
  } elseif ($FilePath -is [System.IO.FileInfo]) {
    $FilePath = $FilePath.FullName
  } elseif ($FilePath -isnot [string]) {
    $pathProperty = $FilePath.PSObject.Properties['Path']
    if ($pathProperty -and $pathProperty.Value -is [string]) {
      $FilePath = $pathProperty.Value
    }
  }

  if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
    throw "Native process FilePath does not identify an existing executable file."
  }
  $FilePath = (Resolve-Path -LiteralPath $FilePath -ErrorAction Stop).Path

  if ($FilePath -isnot [string] -or [string]::IsNullOrWhiteSpace($FilePath)) {
    throw "Native process FilePath did not resolve to a non-empty executable path."
  }

  # Inherit the runner console handles: stdout/stderr remain live and visible,
  # but are not emitted into this PowerShell function's success/output stream.
  $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
  $startInfo.FileName = $FilePath
  $startInfo.UseShellExecute = $false
  $startInfo.CreateNoWindow = $false
  $startInfo.RedirectStandardOutput = $false
  $startInfo.RedirectStandardError = $false

  foreach ($argument in $ArgumentList) {
    [void]$startInfo.ArgumentList.Add([string]$argument)
  }

  $process = [System.Diagnostics.Process]::new()
  $process.StartInfo = $startInfo
  try {
    if (-not $process.Start()) {
      throw "Could not start native build process: $FilePath"
    }
    $timeoutMilliseconds = [int]($TimeoutSeconds * 1000)
    if (-not $process.WaitForExit($timeoutMilliseconds)) {
      Write-Warning (
        "Native process exceeded its {0}-second execution budget. " +
        "Terminating its complete process tree while preserving the CMake build directory."
      ) -f $TimeoutSeconds
      try {
        $process.Kill($true)
      } catch {
        throw (
          "Native process timed out after {0} seconds, and its process tree " +
          "could not be terminated safely: {1}"
        ) -f $TimeoutSeconds, $_.Exception.Message
      }
      if (-not $process.WaitForExit(30000)) {
        throw "Timed-out native process did not exit within the 30-second termination grace period."
      }
      throw (
        "Native process exceeded its {0}-second execution budget. " +
        "Its process tree was terminated; the CMake build directory was preserved for checkpointing."
      ) -f $TimeoutSeconds
    }
    return [int]$process.ExitCode
  } finally {
    $process.Dispose()
  }
}

function Build-WorkerVariant {
  param(
    [string]$Variant,
    [string]$Cuda,
    [string]$Vulkan,
    [string]$ArmDotprod = 'OFF',
    [string]$CudaArch = ''
  )
  if ($Vulkan -eq 'ON' -and -not $env:VULKAN_SDK) {
    throw 'Vulkan worker compilation requires VULKAN_SDK. Install the Vulkan SDK before building.'
  }
  $workerBuildBase = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [System.IO.Path]::GetTempPath() }
  $dir = Join-Path $workerBuildBase "rdt-$TargetArch-worker-$Variant"
  $cmakeArgs = @(
    '-S', (Join-Path $RepoRoot 'backend/whisper_cpp/worker'),
    '-B', $dir, '-A', $TargetArch,
    "-DWHISPER_CPP_SOURCE=$cmakeWhisperSource",
    "-DRDT_ENABLE_CUDA=$Cuda",
    "-DRDT_ENABLE_VULKAN=$Vulkan",
    "-DRDT_ENABLE_ARM_DOTPROD=$ArmDotprod",
    '-DCMAKE_BUILD_TYPE=Release'
  )
  if ($Cuda -eq 'ON') {
    if ([string]::IsNullOrWhiteSpace($CudaArch)) { throw 'CUDA worker configuration requires the approved numeric RDT_CUDA_ARCHITECTURES list.' }
    $cmakeArgs += "-DCMAKE_CUDA_ARCHITECTURES:STRING=$CudaArch"
  }
  $cmakeExecutable = (Get-Command cmake -CommandType Application -ErrorAction Stop).Source
  if ([string]::IsNullOrWhiteSpace($cmakeExecutable)) {
    throw 'Could not resolve the CMake executable path.'
  }
  $cmakeExitCode = Invoke-NativeVisibleProcess -FilePath $cmakeExecutable -ArgumentList $cmakeArgs
  if ($cmakeExitCode -ne 0) {
    $runnerTemp = if ($env:RUNNER_TEMP) {
      $env:RUNNER_TEMP
    } else {
      [System.IO.Path]::GetTempPath()
    }
    $workerLogPrefix = if ($TargetArch -ieq 'ARM64') {
      'rdt-ARM64-worker'
    } else {
      'rdt-x64-worker'
    }
    $workerLog = Join-Path $runnerTemp "$workerLogPrefix-$Variant-cmake.log"
    $diagnosticRoot = Join-Path $runnerTemp "$workerLogPrefix-$Variant-cmake-diagnostics"
    try {
      $null = New-Item -ItemType Directory -Path $diagnosticRoot -Force
      Set-Content -LiteralPath $workerLog -Value @(
        "variant=$Variant"
        "cmake_exit_code=$cmakeExitCode"
        "cmake_build_directory=$dir"
        "diagnostics_directory=$diagnosticRoot"
      ) -Encoding utf8

      $cmakeFiles = Join-Path $dir 'CMakeFiles'
      foreach ($relativePath in @(
        'CMakeConfigureLog.yaml',
        'CMakeError.log',
        'CMakeOutput.log'
      )) {
        $sourcePath = Join-Path $cmakeFiles $relativePath
        if (Test-Path -LiteralPath $sourcePath -PathType Leaf) {
          $destinationPath = Join-Path $diagnosticRoot $relativePath
          Copy-Item -LiteralPath $sourcePath -Destination $destinationPath -Force
          Add-Content -LiteralPath $workerLog -Value "`n===== BEGIN $relativePath ====="
          Add-Content -LiteralPath $workerLog -Value (
            Get-Content -LiteralPath $sourcePath -Raw
          )
          Add-Content -LiteralPath $workerLog -Value "`n===== END $relativePath ====="
        }
      }

      $cachePath = Join-Path $dir 'CMakeCache.txt'
      if (Test-Path -LiteralPath $cachePath -PathType Leaf) {
        Copy-Item -LiteralPath $cachePath -Destination $diagnosticRoot -Force
      }

      if (Test-Path -LiteralPath $cmakeFiles -PathType Container) {
        $versionDirectories = @(
          Get-ChildItem -LiteralPath $cmakeFiles -Directory -ErrorAction SilentlyContinue
        )
        foreach ($versionDirectory in $versionDirectories) {
          $compilerIdDirectory = Join-Path $versionDirectory.FullName 'CompilerIdCUDA'
          if (Test-Path -LiteralPath $compilerIdDirectory -PathType Container) {
            $destinationDirectory = Join-Path (
              Join-Path $diagnosticRoot "CMakeFiles\$($versionDirectory.Name)"
            ) 'CompilerIdCUDA'
            $null = New-Item -ItemType Directory -Path $destinationDirectory -Force
            $compilerIdItems = @(
              Get-ChildItem -LiteralPath $compilerIdDirectory -Force
            )
            foreach ($item in $compilerIdItems) {
              Copy-Item -LiteralPath $item.FullName -Destination $destinationDirectory -Recurse -Force
            }
          }
        }
      }

      Write-Host "WINDOWS_CMAKE_DIAGNOSTICS_LOG=$workerLog"
      Write-Host "WINDOWS_CMAKE_DIAGNOSTICS_DIRECTORY=$diagnosticRoot"
    } catch {
      Write-Warning "Could not preserve all CMake diagnostics: $($_.Exception.Message)"
    }
    throw "CMake configuration failed for $Variant worker (exit $cmakeExitCode). See $workerLog."
  }

  $buildExitCode = Invoke-NativeVisibleProcess -FilePath $cmakeExecutable -ArgumentList @(
    '--build', $dir, '--config', 'Release', '--parallel', '2', '--verbose'
  )
  if ($buildExitCode -ne 0) {
    throw "Native $Variant worker build failed (exit $buildExitCode)."
  }

  $exe = Join-Path $dir 'bin/rdt_whisper_worker.exe'
  if ([string]::IsNullOrWhiteSpace([string]$exe) -or
      -not (Test-Path -LiteralPath $exe -PathType Leaf)) {
    throw "Expected $Variant worker executable missing or invalid: $exe"
  }
  return [string]$exe
}

$verifiedPrebuiltWorkerPaths = @{}
if ($PrebuiltWorkerComponentsDirectory) {
  if ($WorkerOnly) {
    throw 'Prebuilt worker component directories are valid only during full backend packaging.'
  }
  $prebuiltRoot = [System.IO.Path]::GetFullPath($PrebuiltWorkerComponentsDirectory)
  if (-not (Test-Path -LiteralPath $prebuiltRoot -PathType Container)) {
    throw "Prebuilt worker component directory is missing: $prebuiltRoot"
  }
  $prebuiltRootItem = Get-Item -LiteralPath $prebuiltRoot
  if ($prebuiltRootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw "Prebuilt worker component directory must not be a reparse point: $prebuiltRoot"
  }
  if (-not $env:RUNNER_TEMP) {
    throw 'RUNNER_TEMP is required to verify prebuilt worker components.'
  }

  $requiredPrebuiltComponents = if ($TargetArch -eq 'ARM64') {
    @('cpu', 'dotprod', 'vulkan')
  } else {
    @('cpu', 'cuda', 'vulkan')
  }
  $prebuiltWorkerNames = @{
    cpu = 'rdt_whisper_worker.exe'
    cuda = 'rdt_whisper_worker_cuda.exe'
    vulkan = 'rdt_whisper_worker_vulkan.exe'
    dotprod = 'rdt_whisper_worker_dotprod.exe'
  }
  $componentArtifactHelper = Join-Path $RepoRoot 'rdt_connect/scripts/windows_native_worker_component_artifact.py'

  foreach ($component in $requiredPrebuiltComponents) {
    $cacheDirectory = Join-Path $prebuiltRoot $component
    $inputsManifest = Join-Path $cacheDirectory 'inputs.json'
    if (-not (Test-Path -LiteralPath $cacheDirectory -PathType Container) -or
        -not (Test-Path -LiteralPath $inputsManifest -PathType Leaf)) {
      throw "Required verified prebuilt worker component is incomplete: $component"
    }

    $verifiedDirectory = Join-Path $env:RUNNER_TEMP (
      "rdt-verified-$TargetArch-$component-" + [guid]::NewGuid().ToString('N')
    )
    & $pythonExe $componentArtifactHelper verify `
      --repo-root $RepoRoot `
      --inputs $inputsManifest `
      --cache-dir $cacheDirectory `
      --destination $verifiedDirectory `
      --expected-architecture $TargetArch `
      --expected-component $component
    if ($LASTEXITCODE -ne 0) {
      throw "Prebuilt Windows $TargetArch $component worker failed provenance, source, PE or SHA-256 verification."
    }

    $workerPath = Join-Path $verifiedDirectory $prebuiltWorkerNames[$component]
    if (-not (Test-Path -LiteralPath $workerPath -PathType Leaf)) {
      throw "Verified prebuilt worker output is missing: $workerPath"
    }
    $verifiedPrebuiltWorkerPaths[$component] = $workerPath
    $workerHash = (Get-FileHash -LiteralPath $workerPath -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "WINDOWS_PREBUILT_WORKER_COMPONENT=$component"
    Write-Host "WINDOWS_PREBUILT_WORKER_SHA256=$workerHash"
  }
}

# A compiler is needed only when this package must build its CUDA worker.
# A verified cached x64 component or the verified ARM64 handoff is sufficient;
# runtime DLL staging remains mandatory later when -EnableCuda is selected.
$hasVerifiedPrebuiltCudaWorker = $hasPrebuiltCudaWorker -or $verifiedPrebuiltWorkerPaths.ContainsKey('cuda')
if ($EnableCuda -and -not $hasVerifiedPrebuiltCudaWorker) {
  $nvccCommand = Get-Command nvcc -ErrorAction SilentlyContinue
  if (-not $nvccCommand) {
    throw 'CUDA worker compilation was requested without a verified prebuilt worker, but nvcc is unavailable.'
  }
  & $pythonExe (Join-Path $RepoRoot 'rdt_connect/scripts/cuda_architecture_policy.py') `
    --value $CudaArchitectures --nvcc $nvccCommand.Source
  if ($LASTEXITCODE -ne 0) {
    throw 'Configured CUDA SASS/PTX targets are not supported by the installed nvcc.'
  }
}

$workers = @()
if ($WorkerOnly) {
  # Independent matrix jobs compile exactly one worker component each.
  switch ($WorkerVariant) {
    'cpu' {
      $workers += [pscustomobject]@{
        Path = (Build-WorkerVariant -Variant 'cpu' -Cuda 'OFF' -Vulkan 'OFF')
        Name = 'rdt_whisper_worker.exe'
      }
    }
    'dotprod' {
      Write-Host 'Building isolated ARM64 dot-product worker.'
      $workers += [pscustomobject]@{
        Path = (Build-WorkerVariant -Variant 'arm-dotprod' -Cuda 'OFF' -Vulkan 'OFF' -ArmDotprod 'ON')
        Name = 'rdt_whisper_worker_dotprod.exe'
      }
    }
    'cuda' {
      $workers += [pscustomobject]@{
        Path = (Build-WorkerVariant -Variant 'cuda' -Cuda 'ON' -Vulkan 'OFF' -CudaArch $CudaArchitectures)
        Name = 'rdt_whisper_worker_cuda.exe'
      }
    }
    'vulkan' {
      $workers += [pscustomobject]@{
        Path = (Build-WorkerVariant -Variant 'vulkan' -Cuda 'OFF' -Vulkan 'ON')
        Name = 'rdt_whisper_worker_vulkan.exe'
      }
    }
  }
} else {
# The portable CPU worker is mandatory; reuse its verified component artifact when available.
$cpuWorkerPath = if ($verifiedPrebuiltWorkerPaths.ContainsKey('cpu')) {
  $verifiedPrebuiltWorkerPaths['cpu']
} else {
  Build-WorkerVariant -Variant 'cpu' -Cuda 'OFF' -Vulkan 'OFF'
}
$workers += [pscustomobject]@{
  Path = $cpuWorkerPath
  Name = 'rdt_whisper_worker.exe'
}
if ($TargetArch -eq 'ARM64') {
  Write-Host 'Building required ARM64 dot-product worker.'
  $dotprodWorker = if ($verifiedPrebuiltWorkerPaths.ContainsKey('dotprod')) {
    $verifiedPrebuiltWorkerPaths['dotprod']
  } else {
    Build-WorkerVariant -Variant 'arm-dotprod' `
      -Cuda 'OFF' -Vulkan 'OFF' -ArmDotprod 'ON'
  }
  $workers += [pscustomobject]@{
    Path = $dotprodWorker
    Name = 'rdt_whisper_worker_dotprod.exe'
  }
}
if ($EnableCuda) {
  if ($hasPrebuiltCudaWorker) {
    foreach ($candidate in @($PrebuiltCudaWorker, $PrebuiltCudaWorkerManifest)) {
      if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {
        throw "Prebuilt ARM64 CUDA worker input is missing: $candidate"
      }
      if ((Get-Item -LiteralPath $candidate).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Prebuilt ARM64 CUDA worker input must not be a symlink: $candidate"
      }
    }
    if ([string]::IsNullOrWhiteSpace($CudaArchitectures)) {
      throw 'RDT_CUDA_ARCHITECTURES is required to validate the prebuilt ARM64 CUDA worker.'
    }
    $artifactHelper = Join-Path $RepoRoot 'rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py'
    & $pythonExe $artifactHelper verify-package `
      --repo-root $RepoRoot `
      --manifest $PrebuiltCudaWorkerManifest `
      --worker $PrebuiltCudaWorker `
      --cuda-architectures $CudaArchitectures `
      --expected-repository $env:GITHUB_REPOSITORY `
      --expected-ref $env:GITHUB_REF
    if ($LASTEXITCODE -ne 0) {
      throw 'Prebuilt ARM64 CUDA worker input fingerprint, provenance, hash, size or PE architecture validation failed.'
    }
    $workerHash = (Get-FileHash -LiteralPath $PrebuiltCudaWorker -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "Using verified cross-built ARM64 CUDA worker SHA256=$workerHash"
    $workers += [pscustomobject]@{
      Path = (Resolve-Path -LiteralPath $PrebuiltCudaWorker).Path
      Name = 'rdt_whisper_worker_cuda.exe'
    }
  } elseif ($verifiedPrebuiltWorkerPaths.ContainsKey('cuda')) {
    $workers += [pscustomobject]@{
      Path = $verifiedPrebuiltWorkerPaths['cuda']
      Name = 'rdt_whisper_worker_cuda.exe'
    }
  } else {
    $workers += [pscustomobject]@{
      Path = (Build-WorkerVariant -Variant 'cuda' -Cuda 'ON' -Vulkan 'OFF' -CudaArch $CudaArchitectures)
      Name = 'rdt_whisper_worker_cuda.exe'
    }
  }
}
if ($EnableVulkan) {
  $vulkanWorkerPath = if ($verifiedPrebuiltWorkerPaths.ContainsKey('vulkan')) {
    $verifiedPrebuiltWorkerPaths['vulkan']
  } else {
    Build-WorkerVariant -Variant 'vulkan' -Cuda 'OFF' -Vulkan 'ON'
  }
  $workers += [pscustomobject]@{
    Path = $vulkanWorkerPath
    Name = 'rdt_whisper_worker_vulkan.exe'
  }
}

}
# A release explicitly requiring GPU support must never silently package
# only the CPU worker. Requested GPU builds already fail on missing SDKs,
# CMake errors, link errors, or missing executables.
$workerNames = @($workers | ForEach-Object { $_.Name })

if ($RequireGpuWorker) {
  if (-not $EnableCuda -or -not $EnableVulkan) {
    throw 'This release requires both CUDA and Vulkan worker builds.'
  }
  foreach ($requiredWorker in @('rdt_whisper_worker_cuda.exe', 'rdt_whisper_worker_vulkan.exe')) {
    if ($workerNames -notcontains $requiredWorker) {
      throw "Required GPU worker is missing: $requiredWorker"
    }
  }
}

if (-not $WorkerOnly -and $TargetArch -eq 'ARM64' -and $workerNames -notcontains 'rdt_whisper_worker_dotprod.exe') {
  throw 'Required ARM64 dot-product worker is missing.'
}

$gpuWorkers = @($workers | Where-Object {
  $_.Name -in @('rdt_whisper_worker_cuda.exe', 'rdt_whisper_worker_vulkan.exe')
})
if ($RequireGpuWorker) {
  Write-Host ("REQUIRED_GPU_WORKERS=" + (($gpuWorkers | ForEach-Object { $_.Name }) -join ','))
}
if ($WorkerOnly) {
  if ($workers.Count -ne 1) {
    throw "Worker-only mode must produce exactly one executable; found $($workers.Count)."
  }
  $workerSourcePath = [string]$workers[0].Path
  if (-not (Test-Path -LiteralPath $workerSourcePath -PathType Leaf)) {
    throw "Worker-only build did not produce its expected executable: $workerSourcePath"
  }
  $expectedPeMachine = if ($TargetArch -eq 'ARM64') { 0xAA64 } else { 0x8664 }
  $actualPeMachine = Get-PeMachine $workerSourcePath
  if ($actualPeMachine -ne $expectedPeMachine) {
    throw ('Worker-only executable has PE machine 0x{0:X4}; expected 0x{1:X4}.' -f $actualPeMachine, $expectedPeMachine)
  }
  $outputRoot = [System.IO.Path]::GetFullPath($WorkerOutputDirectory)
  if (Test-Path -LiteralPath $outputRoot) {
    $outputItem = Get-Item -LiteralPath $outputRoot
    if (-not $outputItem.PSIsContainer -or
        ($outputItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
      throw "Worker-only output path must be a regular directory: $outputRoot"
    }
  } else {
    New-Item -ItemType Directory -Path $outputRoot -Force | Out-Null
  }
  $workerDestination = Join-Path $outputRoot ([string]$workers[0].Name)
  if (Test-Path -LiteralPath $workerDestination) {
    throw "Refusing to overwrite an existing worker-only output: $workerDestination"
  }
  Copy-Item -LiteralPath $workerSourcePath -Destination $workerDestination
  $workerHash = (Get-FileHash -LiteralPath $workerDestination -Algorithm SHA256).Hash.ToLowerInvariant()
  Write-Host "WINDOWS_WORKER_COMPONENT=$WorkerVariant"
  Write-Host "WINDOWS_WORKER_ARCHITECTURE=$TargetArch"
  Write-Host "WINDOWS_WORKER_PE_MACHINE=$('{0:X4}' -f $actualPeMachine)"
  Write-Host "WINDOWS_WORKER_SHA256=$workerHash"
  Write-Host "WINDOWS_WORKER_OUTPUT=$workerDestination"
  return
}

$stage = Join-Path $buildRoot 'stage'
$dist = Join-Path $stage 'pyinstaller-dist'
$work = Join-Path $stage 'pyinstaller-work'
$spec = Join-Path $stage 'pyinstaller-spec'
$notices = Join-Path $stage 'windows-third-party-notices'
$guideStage = Join-Path $stage 'windows_installation_guide'
$guideSource = Join-Path (Split-Path -Parent $PSScriptRoot) 'windows-package/guide'
Remove-Item -Recurse -Force $stage -ErrorAction SilentlyContinue
$stageDirectories = @($dist,$work,$spec,$notices,$guideStage)
New-Item -ItemType Directory -Force -Path $stageDirectories | Out-Null

# The shared preflight above generates and verifies the canonical Dev13/R99
# web tree in src-tauri/resources/rdt_voice_web. Never overwrite it with
# repository-root or legacy web assets during native backend preparation.
$embeddedWeb = Join-Path $ResourceRoot 'rdt_voice_web'
$embeddedWebManifest = Join-Path $ResourceRoot 'rdt_voice_web_manifest.json'
if (-not (Test-Path -LiteralPath $embeddedWeb -PathType Container) -or
    -not (Test-Path -LiteralPath $embeddedWebManifest -PathType Leaf)) {
  throw 'Verified Dev13/R99 embedded web resources or manifest are missing.'
}
$embeddedIndex = Join-Path $embeddedWeb 'index.html'
if (-not (Test-Path -LiteralPath $embeddedIndex -PathType Leaf)) {
  throw 'Verified Dev13/R99 frontend index.html is missing.'
}
if ((Get-Item -LiteralPath $embeddedIndex).Length -le 0) {
  throw 'Verified Dev13/R99 frontend index.html is empty.'
}
if ((Get-Item -LiteralPath $embeddedWebManifest).Length -le 0) {
  throw 'Verified Dev13/R99 embedded web manifest is empty.'
}
Push-Location $ProjectDir
try {
  & node (Join-Path $RdtConnectScriptDir 'check-embedded-rdt-voice.mjs')
  if ($LASTEXITCODE -ne 0) { throw 'Embedded Dev13/R99 resources failed verification before Windows packaging.' }
} finally {
  Pop-Location
}

# Include the complete Windows installation guide in packaged resources.
foreach ($file in @('windows_installation_guide.html','rdt_connect_guide_icon.png','rdt_connect_guide.ico')) {
  $sourceFile = Join-Path $guideSource $file
  if (-not (Test-Path -LiteralPath $sourceFile -PathType Leaf)) {
    throw "Required Windows guide asset is missing: $sourceFile"
  }
  Copy-Item -LiteralPath $sourceFile -Destination (Join-Path $guideStage $file) -Force
}
$serverStaged = Join-Path $stage 'server.py'
& $pythonExe (Join-Path $RepoRoot 'rdt_connect/scripts/patch_windows_desktop_backend.py') (Join-Path $RepoRoot 'backend/windows/server.py') $serverStaged
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the staged Windows backend.' }
$env:PYTHONPATH = Join-Path $RepoRoot 'backend'
$args = @('-m','PyInstaller','--noconfirm','--clean','--onedir','--name','rdt_voice_backend','--distpath',$dist,'--workpath',$work,'--specpath',$spec,'--paths',(Join-Path $RepoRoot 'backend'),'--paths',(Join-Path $RepoRoot 'backend/windows'),'--paths',(Join-Path $RepoRoot 'backend/whisper_cpp'),'--hidden-import','model_registry','--hidden-import','lifetime_statistics','--hidden-import','engine','--hidden-import','whisper_cpp.model_registry','--hidden-import','whisper_cpp.engine','--hidden-import','qrcode.image.svg','--collect-all','qrcode')
& $pythonExe @args $serverStaged
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller onedir backend build failed.' }
$backendStage = Join-Path $dist 'rdt_voice_backend'
if (-not (Test-Path (Join-Path $backendStage 'rdt_voice_backend.exe'))) { throw 'PyInstaller did not produce rdt_voice_backend.exe.' }
$fixtureSource = Join-Path $RepoRoot 'backend/whisper_cpp/tests/fixtures/smoke-multilingual-16k-mono.wav'
$fixtureExpectedSha256 = '296b1feaacbcc9e75ef6ea7b326000e290ce38efb734841691193d26bb1dc017'
if (-not (Test-Path -LiteralPath $fixtureSource -PathType Leaf)) { throw "Mandatory first-start benchmark fixture is missing: $fixtureSource" }
$fixtureActualSha256 = (Get-FileHash -LiteralPath $fixtureSource -Algorithm SHA256).Hash.ToLowerInvariant()
if ($fixtureActualSha256 -ne $fixtureExpectedSha256) { throw "Benchmark fixture SHA-256 mismatch: $fixtureActualSha256" }
Copy-Item -LiteralPath $fixtureSource -Destination (Join-Path $backendStage 'rdt_benchmark_fixture.wav') -Force
# Establish PyInstaller's PE architecture baseline before MSVC runtime injection.
# Emit bounded Windows runner/toolchain identity into the Actions log.
Write-Host "RDT_WINDOWS_TARGET_ARCH=$TargetArch"
Write-Host "RDT_WINDOWS_PROCESSOR_ARCHITECTURE=$env:PROCESSOR_ARCHITECTURE"
Write-Host "RDT_WINDOWS_PROCESSOR_ARCHITEW6432=$env:PROCESSOR_ARCHITEW6432"
Write-Host "RDT_WINDOWS_OS_VERSION=$([Environment]::OSVersion.Version)"
Write-Host "RDT_WINDOWS_POWERSHELL_VERSION=$($PSVersionTable.PSVersion)"
Write-Host "RDT_WINDOWS_PYTHON_EXE=$pythonExe"
& $pythonExe -c 'import platform, struct; print("RDT_WINDOWS_PYTHON_MACHINE=" + platform.machine()); print("RDT_WINDOWS_PYTHON_BITS=" + str(8 * struct.calcsize("P"))); print("RDT_WINDOWS_PYTHON_VERSION=" + platform.python_version())'
if ($LASTEXITCODE -ne 0) { throw 'Could not read Windows runner Python architecture.' }
# Require the Python interpreter used by PyInstaller to match the target PE architecture.
$pythonMachine = (& $pythonExe -c 'import platform; print(platform.machine().lower())').Trim()
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($pythonMachine)) {
    throw 'Could not determine the Windows Python interpreter architecture.'
}
$allowedPythonMachines = @('amd64', 'x86_64')
if ($TargetArch -eq 'ARM64') { $allowedPythonMachines = @('arm64', 'aarch64') }
if ($pythonMachine -notin $allowedPythonMachines) {
    throw (
        'Python architecture mismatch: target {0}, interpreter {1}. Refusing to package.' -f
        $TargetArch, $pythonMachine
    )
}
Write-Host "RDT_WINDOWS_PYTHON_TARGET_ARCH_MATCH=$TargetArch|$pythonMachine"

& $pythonExe (Join-Path $RepoRoot 'rdt_connect/scripts/verify_windows_pe_tree.py') --root $backendStage --target-arch $TargetArch
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller output contains a malformed or wrong-architecture PE binary before MSVC runtime staging.' }
& (Join-Path $RepoRoot 'rdt_connect/scripts/copy-msvc-runtime.ps1') -TargetArch $TargetArch -DestinationDir $backendStage

# Attribute any new PE mismatch to the MSVC runtime-copy phase.
& $pythonExe (Join-Path $RepoRoot 'rdt_connect/scripts/verify_windows_pe_tree.py') --root $backendStage --target-arch $TargetArch
if ($LASTEXITCODE -ne 0) { throw 'MSVC runtime staging introduced a malformed or wrong-architecture PE binary.' }foreach ($variant in $workers) {
  $workerSourcePath = [string]$variant.Path
  if ([string]::IsNullOrWhiteSpace($workerSourcePath)) {
    throw "Worker path for $($variant.Name) is empty; native build output must not contaminate the worker path."
  }
  if (-not (Test-Path -LiteralPath $workerSourcePath -PathType Leaf)) {
    throw "Worker executable for $($variant.Name) is missing: $workerSourcePath"
  }
  Copy-Item -LiteralPath $workerSourcePath -Destination (Join-Path $backendStage $variant.Name) -Force
  Write-Host "Staged worker: $($variant.Name)"
}
if ($hasPrebuiltCudaWorker) {
  Copy-Item -LiteralPath $PrebuiltCudaWorkerManifest `
    -Destination (Join-Path $backendStage 'RDT-CUDA-WORKER-PROVENANCE.json') -Force
}
if ($EnableCuda) {
  if (-not $env:CUDA_PATH -or -not (Test-Path -LiteralPath $env:CUDA_PATH -PathType Container)) {
    throw 'CUDA worker is enabled but CUDA_PATH is not a valid toolkit directory.'
  }
  $cudaRuntimeStage = Join-Path $backendStage 'cuda-runtime'
  & $pythonExe (Join-Path $RepoRoot 'backend/whisper_cpp/stage_cuda_runtime.py') stage `
    --platform windows `
    --cuda-root $env:CUDA_PATH `
    --destination $cudaRuntimeStage `
    --binary (Join-Path $backendStage 'rdt_whisper_worker_cuda.exe')
  if ($LASTEXITCODE -ne 0) { throw 'CUDA runtime DLL dependency staging failed.' }
}
Copy-Item (Join-Path $FfmpegDir 'ffmpeg.exe') $backendStage -Force
Copy-Item (Join-Path $FfmpegDir 'ffprobe.exe') $backendStage -Force

$ffmpegDlls = @(Get-ChildItem -LiteralPath $FfmpegDir -Filter '*.dll' -File -Recurse)
if ($ffmpegDlls.Count -lt 3) {
  throw "Verified FFmpeg shared distribution is missing runtime DLLs."
}
foreach ($requiredLibrary in @('avcodec', 'avformat', 'avutil')) {
  if (-not ($ffmpegDlls | Where-Object { $_.Name -match "^$requiredLibrary-\d+\.dll$" })) {
    throw "Required FFmpeg shared library is missing: $requiredLibrary"
  }
}
$seenFfmpegDllNames = @{}
foreach ($dll in $ffmpegDlls) {
  if ($seenFfmpegDllNames.ContainsKey($dll.Name)) {
    $existingHash = (Get-FileHash -LiteralPath $seenFfmpegDllNames[$dll.Name] -Algorithm SHA256).Hash
    $newHash = (Get-FileHash -LiteralPath $dll.FullName -Algorithm SHA256).Hash
    if ($existingHash -ne $newHash) {
      throw "Conflicting FFmpeg DLL names detected: $($dll.Name)"
    }
    continue
  }
  $seenFfmpegDllNames[$dll.Name] = $dll.FullName
  Copy-Item -LiteralPath $dll.FullName -Destination $backendStage -Force
}
foreach ($metadataFile in @('RDT-FFmpeg-PROVENANCE.json', 'RDT-FFmpeg-SOURCE-AND-LICENSE.txt')) {
  $metadataPath = Join-Path $FfmpegDir $metadataFile
  if (-not (Test-Path -LiteralPath $metadataPath -PathType Leaf)) {
    throw "Verified FFmpeg provenance/license metadata is missing: $metadataFile"
  }
  Copy-Item -LiteralPath $metadataPath -Destination $backendStage -Force
}
Write-Host "Staged $($seenFfmpegDllNames.Count) FFmpeg shared runtime DLLs and provenance files."
# Collect notices from the actual staged binaries, pinned source checkout,
# and installed runtime dependency closure. The collector requires an empty
# destination and fails closed when license material or provenance is missing.
& $pythonExe (Join-Path $RepoRoot 'backend/windows/scripts/collect_third_party_notices.py') `
  --repo-root $RepoRoot `
  --whisper-source $WhisperCppSource `
  --ffmpeg-dir $FfmpegDir `
  --site-packages (Join-Path $venv 'Lib/site-packages') `
  --destination $notices `
  --runtime-roots-file (Join-Path $RepoRoot 'backend/windows/runtime-package-roots.txt')
if ($LASTEXITCODE -ne 0) { throw 'Third-party notice collection or verification failed.' }
if ($EnableCuda) {
  & $pythonExe (Join-Path $RepoRoot 'backend/whisper_cpp/stage_cuda_runtime.py') attach-notices `
    --runtime-dir (Join-Path $backendStage 'cuda-runtime') `
    --notices-root $notices
  if ($LASTEXITCODE -ne 0) { throw 'CUDA runtime license/notice attachment failed.' }
}

# Promote only after all required inputs and build outputs exist. Keep one rollback copy.
# Reject malformed or foreign-architecture PE files before resource promotion.
& $pythonExe (Join-Path $RepoRoot 'rdt_connect/scripts/verify_windows_pe_tree.py') --root $backendStage --target-arch $TargetArch
if ($LASTEXITCODE -ne 0) { throw 'Staged Windows backend contains a malformed or wrong-architecture PE binary.' }
$promote = @('rdt_voice_backend','windows-third-party-notices','windows_installation_guide')
$rollback = Join-Path $buildRoot 'rollback-resources'
Remove-Item -Recurse -Force $rollback -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $rollback | Out-Null
foreach ($name in $promote) {
  $destination = Join-Path $ResourceRoot $name
  if (Test-Path $destination) { Move-Item $destination (Join-Path $rollback $name) }
}
try {
  foreach ($name in $promote) {
    $source = if ($name -eq 'rdt_voice_backend') { $backendStage } elseif ($name -eq 'windows_installation_guide') { $guideStage } else { $notices }
    Copy-Item $source (Join-Path $ResourceRoot $name) -Recurse -Force
  }
} catch {
  foreach ($name in $promote) { Remove-Item -Recurse -Force (Join-Path $ResourceRoot $name) -ErrorAction SilentlyContinue; if (Test-Path (Join-Path $rollback $name)) { Move-Item (Join-Path $rollback $name) (Join-Path $ResourceRoot $name) } }
  throw
}
& node (Join-Path $RdtConnectScriptDir 'check-embedded-rdt-voice.mjs')
if ($LASTEXITCODE -ne 0) { throw 'Embedded Dev13/R99 resources changed or failed verification during Windows backend packaging.' }
Write-Host "Prepared native Windows $TargetArch backend resources at $ResourceRoot; verified Dev13/R99 web resources were preserved. This step does not build or qualify an NSIS installer, Windows TLS trust, or GPU execution."
