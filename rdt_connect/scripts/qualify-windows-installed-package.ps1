[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("X64", "ARM64")]
    [string]$TargetArch,

    [Parameter(Mandatory = $true)]
    [ValidateSet("large-v3-turbo", "large-v3", "small", "base", "tiny")]
    [string]$ModelId,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$InstallerDirectory,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$EvidenceDirectory
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ExpectedModelRepo = "ggerganov/whisper.cpp"
$ExpectedModelRevision = "fb5ed9369c26eaf08392504d8446da431e0fffb9"
$ExpectedLargeV3TurboSha256 = "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"
$ExpectedFixtureSha256 = "296b1feaacbcc9e75ef6ea7b326000e290ce38efb734841691193d26bb1dc017"

function Normalize-Architecture {
    param([string]$Value)
    switch (($Value ?? "").Trim().ToLowerInvariant()) {
        { $_ -in @("x64", "amd64", "x86_64") } { return "x64" }
        { $_ -in @("arm64", "aarch64") } { return "arm64" }
        default { return "unknown" }
    }
}

function Get-FileSha256 {
    param([Parameter(Mandatory = $true)][string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Get-PeArchitecture {
    param([Parameter(Mandatory = $true)][string]$Path)

    $stream = [System.IO.File]::Open(
        $Path,
        [System.IO.FileMode]::Open,
        [System.IO.FileAccess]::Read,
        [System.IO.FileShare]::Read
    )
    $reader = [System.IO.BinaryReader]::new($stream)
    try {
        if ($stream.Length -lt 256 -or $reader.ReadUInt16() -ne 0x5A4D) {
            throw "PE_DOS_SIGNATURE_INVALID: $Path"
        }
        $stream.Position = 0x3C
        $peOffset = $reader.ReadInt32()
        if ($peOffset -lt 64 -or $peOffset -gt ($stream.Length - 6)) {
            throw "PE_HEADER_OFFSET_INVALID: $Path"
        }
        $stream.Position = $peOffset
        if ($reader.ReadUInt32() -ne 0x00004550) {
            throw "PE_SIGNATURE_INVALID: $Path"
        }
        $machine = $reader.ReadUInt16()
        switch ($machine) {
            0x014C { return "x86" }
            0x8664 { return "x64" }
            0xAA64 { return "arm64" }
            default {
                throw ("PE_MACHINE_UNSUPPORTED: {0} machine=0x{1:X4}" -f $Path, $machine)
            }
        }
    } finally {
        $reader.Dispose()
        $stream.Dispose()
    }
}

function Invoke-BoundedNativeProcess {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][int]$TimeoutSeconds,
        [Parameter(Mandatory = $true)][string]$LogPath,
        [hashtable]$Environment = @{},
        [string]$Label = "native process"
    )

    $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $FilePath
    $startInfo.WorkingDirectory = Split-Path -Parent $FilePath
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    foreach ($argument in $Arguments) {
        $startInfo.ArgumentList.Add([string]$argument)
    }
    foreach ($entry in $Environment.GetEnumerator()) {
        $startInfo.Environment[[string]$entry.Key] = [string]$entry.Value
    }

    $logStartedUtc = [DateTime]::UtcNow
    $logLabel = ([string]$Label -replace '[\r\n\t]+', ' ').Trim()
    $logHeader = @(
        "RDT_NATIVE_PROCESS_LOG_V1"
        "label=$logLabel"
        "executable=$([System.IO.Path]::GetFileName($FilePath))"
        "argument_count=$(@($Arguments).Count)"
        "timeout_seconds=$TimeoutSeconds"
        "started_utc=$($logStartedUtc.ToString('o'))"
        "output_follows="
    )
        [System.IO.File]::WriteAllText(
        $LogPath,
        ($logHeader -join [Environment]::NewLine) + [Environment]::NewLine,
        [System.Text.UTF8Encoding]::new($false)
    )
    $processStarted = $false
    $processExitCode = $null
    $processFailure = $null
    $processTimedOut = $false
    $process = [System.Diagnostics.Process]::new()
    $process.StartInfo = $startInfo
    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()

    try {
        if (-not $process.Start()) {
            throw "$($Label)_failed_to_start"
        }
        $processStarted = $true
        $stdoutTask = $process.StandardOutput.ReadLineAsync()
        $stderrTask = $process.StandardError.ReadLineAsync()

        while (
            -not $process.HasExited -or
            $null -ne $stdoutTask -or
            $null -ne $stderrTask
        ) {
            if ($null -ne $stdoutTask -and $stdoutTask.IsCompleted) {
                $line = $stdoutTask.GetAwaiter().GetResult()
                if ($null -eq $line) {
                    $stdoutTask = $null
                } else {
                    [System.IO.File]::AppendAllText(
                        $LogPath,
                        $line + [Environment]::NewLine,
                        [System.Text.UTF8Encoding]::new($false)
                    )
                    Write-Host $line
                    $stdoutTask = $process.StandardOutput.ReadLineAsync()
                }
            }

            if ($null -ne $stderrTask -and $stderrTask.IsCompleted) {
                $line = $stderrTask.GetAwaiter().GetResult()
                if ($null -eq $line) {
                    $stderrTask = $null
                } else {
                    [System.IO.File]::AppendAllText(
                        $LogPath,
                        "[stderr] " + $line + [Environment]::NewLine,
                        [System.Text.UTF8Encoding]::new($false)
                    )
                    Write-Host $line -ForegroundColor Yellow
                    $stderrTask = $process.StandardError.ReadLineAsync()
                }
            }

            if (
                -not $process.HasExited -and
                $stopwatch.Elapsed.TotalSeconds -gt $TimeoutSeconds
            ) {
        $processTimedOut = $true
                $process.Kill($true)
                $process.WaitForExit()
                throw "$($Label)_timed_out_after_${TimeoutSeconds}_seconds"
            }
            Start-Sleep -Milliseconds 40
        }

        $process.WaitForExit()
        $processExitCode = [int]$process.ExitCode
        return $processExitCode
    } catch {
        $processFailure = $_.Exception.Message
        if ($processStarted -and -not $process.HasExited) {
            try {
                $process.Kill($true)
                $process.WaitForExit()
            } catch {}
        }
        throw
    } finally {
        $stopwatch.Stop()
        try {
            $exitCodeText = if ($null -eq $processExitCode) {
                "unavailable"
            } else {
                [string]$processExitCode
            }
            $logResult = @(
                ""
                "RDT_NATIVE_PROCESS_RESULT_V1"
                "process_started=$processStarted"
                "exit_code=$exitCodeText"
                "timed_out=$processTimedOut"
                "duration_ms=$($stopwatch.ElapsedMilliseconds)"
                "completed_utc=$([DateTime]::UtcNow.ToString('o'))"
            )
            if (-not [string]::IsNullOrWhiteSpace($processFailure)) {
                $safeFailure = ([string]$processFailure -replace '[\r\n\t]+', ' ').Trim()
                if ($safeFailure.Length -gt 500) {
                $safeFailure = $safeFailure.Substring(0, 500)
                }
                $logResult += "failure=$safeFailure"
            }
                [System.IO.File]::AppendAllText(
                $LogPath,
                ($logResult -join [Environment]::NewLine) + [Environment]::NewLine,
                [System.Text.UTF8Encoding]::new($false)
            )
        } finally {
            $process.Dispose()
        }
    }
}

function Get-FreeLoopbackPort {
    $listener = [System.Net.Sockets.TcpListener]::new(
        [System.Net.IPAddress]::Loopback,
        0
    )
    try {
        $listener.Start()
        return [int]$listener.LocalEndpoint.Port
    } finally {
        $listener.Stop()
    }
}

function Get-OptionalObjectPropertyValue {
    param(
        [Parameter(Mandatory = $true)]
        [AllowNull()]
        [object]$InputObject,
        [Parameter(Mandatory = $true)]
        [ValidateNotNullOrEmpty()]
        [string]$Name
    )
    if ($null -eq $InputObject) {
        return $null
    }
    $property = $InputObject.PSObject.Properties[$Name]
    if ($null -eq $property) {
        return $null
    }
    return $property.Value
}
function Assert-ResponseSuccess {
    param(
        [Parameter(Mandatory = $true)]
        [System.Net.Http.HttpResponseMessage]$Response,
        [Parameter(Mandatory = $true)][string]$Label
    )
    if (-not $Response.IsSuccessStatusCode) {
        $body = $Response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
        throw ("{0}_http_{1}: {2}" -f $Label, [int]$Response.StatusCode, $body.Substring(0, [Math]::Min(400, $body.Length)))
    }
}

$runtimeProcessArch = Normalize-Architecture (
    [System.Runtime.InteropServices.RuntimeInformation]::ProcessArchitecture.ToString()
)
$runtimeOSArch = Normalize-Architecture (
    [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
)
$requestedArch = Normalize-Architecture $TargetArch
if (
    $runtimeProcessArch -ne $requestedArch -or
    $runtimeOSArch -ne $requestedArch
) {
    throw (
        "NATIVE_RUNNER_ARCHITECTURE_MISMATCH: " +
        "target=$requestedArch process=$runtimeProcessArch os=$runtimeOSArch"
    )
}
if ([string]::IsNullOrWhiteSpace($env:RUNNER_TEMP)) {
    throw "RUNNER_TEMP_REQUIRED"
}

$installerRoot = (Resolve-Path -LiteralPath $InstallerDirectory).Path
$evidenceRoot = [System.IO.Path]::GetFullPath($EvidenceDirectory)
$runnerTemp = [System.IO.Path]::GetFullPath($env:RUNNER_TEMP)
if (-not $evidenceRoot.StartsWith(
    $runnerTemp.TrimEnd('\') + '\',
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw "EVIDENCE_DIRECTORY_OUTSIDE_RUNNER_TEMP"
}
if (Test-Path -LiteralPath $evidenceRoot) {
    if (@(Get-ChildItem -LiteralPath $evidenceRoot -Force).Count -gt 0) {
        throw "EVIDENCE_DIRECTORY_NOT_EMPTY"
    }
} else {
    New-Item -ItemType Directory -Path $evidenceRoot -Force | Out-Null
}

$runTag = [Guid]::NewGuid().ToString("N")
$installRoot = Join-Path $runnerTemp "rdt-installed-qualification-$TargetArch-$runTag"
$modelRoot = Join-Path $runnerTemp "rdt-model-cache-$runTag"
$workRoot = Join-Path $runnerTemp "rdt-qualification-work-$runTag"
$ownedPaths = @($installRoot, $modelRoot, $workRoot)
$installerLog = Join-Path $evidenceRoot "installer.log"
$modelLog = Join-Path $evidenceRoot "model-download.log"
$backendStdout = Join-Path $evidenceRoot "backend.stdout.log"
$backendStderr = Join-Path $evidenceRoot "backend.stderr.log"
$reportPath = Join-Path $evidenceRoot "installed-qualification.json"

$report = [ordered]@{
    schema = "rdt-windows-installed-package-qualification-v1"
    outcome = "INCOMPLETE"
    source_sha = $env:GITHUB_SHA
    run_id = $env:GITHUB_RUN_ID
    run_attempt = $env:GITHUB_RUN_ATTEMPT
    target_architecture = $requestedArch
    runner_process_architecture = $runtimeProcessArch
    runner_os_architecture = $runtimeOSArch
    windows_version = [Environment]::OSVersion.Version.ToString()
    model_id = $ModelId
    installer = $null
    installation = $null
    installed_inventory = @()
    model = $null
    fixture = $null
    cpu_worker = $null
    transcription = $null
    post_inference_health = $null
    actual_install_completed = $false
    actual_inference_completed = $false
    cleanup_completed = $false
    failure = $null
}

$serverProcess = $null
$httpClient = $null
$savedEnvironment = @{}
$qualificationSucceeded = $false
$evidenceFinalized = $false

try {
    $installers = @(
        Get-ChildItem -LiteralPath $installerRoot -Filter "*-setup.exe" -File
    )
    if ($installers.Count -ne 1) {
        throw "EXPECTED_EXACTLY_ONE_NSIS_INSTALLER: found=$($installers.Count)"
    }
    $installer = $installers[0]
    $installerHash = Get-FileSha256 $installer.FullName
    $checksumPath = "$($installer.FullName).sha256"
    $signaturePath = "$($installer.FullName).sig"
    if (-not (Test-Path -LiteralPath $checksumPath -PathType Leaf)) {
        throw "INSTALLER_CHECKSUM_SIDECAR_MISSING"
    }
    if (-not (Test-Path -LiteralPath $signaturePath -PathType Leaf)) {
        throw "INSTALLER_UPDATER_SIGNATURE_MISSING"
    }
    if ((Get-Item -LiteralPath $signaturePath).Length -le 0) {
        throw "INSTALLER_UPDATER_SIGNATURE_EMPTY"
    }
    $checksumLine = (Get-Content -LiteralPath $checksumPath -Raw).Trim()
    if ($checksumLine -notmatch '^([0-9a-fA-F]{64})\s+(.+)$') {
        throw "INSTALLER_CHECKSUM_FORMAT_INVALID"
    }
    if ($Matches[1].ToLowerInvariant() -ne $installerHash) {
        throw "INSTALLER_CHECKSUM_MISMATCH"
    }
    if ($Matches[2].Trim().TrimStart("*") -ne $installer.Name) {
        throw "INSTALLER_CHECKSUM_FILENAME_MISMATCH"
    }
    $report.installer = [ordered]@{
        name = $installer.Name
        path = $installer.FullName
        size_bytes = $installer.Length
        sha256 = $installerHash
        signature_path = $signaturePath
        signature_size_bytes = (Get-Item -LiteralPath $signaturePath).Length
        format = "NSIS"
        checksum_verified = $true
    }

    foreach ($path in $ownedPaths) {
        if (Test-Path -LiteralPath $path) {
            throw "QUALIFICATION_TEMP_PATH_ALREADY_EXISTS"
        }
        New-Item -ItemType Directory -Path $path -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $path ".rdt-qualification-owned") `
            -Value $runTag -Encoding ascii
    }

    Write-Host "Installing $($installer.Name) silently into isolated runner directory."
    $installExit = Invoke-BoundedNativeProcess `
        -FilePath $installer.FullName `
        -Arguments @("/S", "/D=$installRoot") `
        -TimeoutSeconds 240 `
        -LogPath $installerLog `
        -Label "NSIS installer"
    if ($installExit -ne 0) {
        throw "NSIS_INSTALLER_EXIT_CODE_$installExit"
    }

    $backendRoot = Join-Path $installRoot "rdt_voice_backend"
    $backendExe = Join-Path $backendRoot "rdt_voice_backend.exe"
    $cpuWorker = Join-Path $backendRoot "rdt_whisper_worker.exe"
    $cudaWorker = Join-Path $backendRoot "rdt_whisper_worker_cuda.exe"
    $vulkanWorker = Join-Path $backendRoot "rdt_whisper_worker_vulkan.exe"
    $ffmpeg = Join-Path $backendRoot "ffmpeg.exe"
    $ffprobe = Join-Path $backendRoot "ffprobe.exe"
    $fixture = Join-Path $backendRoot "rdt_benchmark_fixture.wav"
    $frontend = Join-Path $installRoot "rdt_voice_web\index.html"
    $notices = Join-Path $installRoot "third_party_notices"

    $requiredFiles = @(
        $backendExe, $cpuWorker, $cudaWorker, $vulkanWorker,
        $ffmpeg, $ffprobe, $fixture
    )
    if ($requestedArch -eq "arm64") {
        $requiredFiles += Join-Path $backendRoot "rdt_whisper_worker_dotprod.exe"
    }
    if (-not (Test-Path -LiteralPath $frontend -PathType Leaf)) {
        Write-Host "INSTALLED_RESOURCE_DIAGNOSTIC_ROOT=$installRoot"

        foreach ($diagnosticDirectory in @(
            $installRoot,
            $backendRoot,
            (Join-Path $installRoot "rdt_voice_web"),
            $notices
        )) {
            if (Test-Path -LiteralPath $diagnosticDirectory -PathType Container) {
                Write-Host "INSTALLED_RESOURCE_DIAGNOSTIC_DIRECTORY=$diagnosticDirectory"
                $entryCount = 0
                foreach ($entry in Get-ChildItem -LiteralPath $diagnosticDirectory -Force) {
                    if ($entryCount -ge 40) {
                        Write-Host "INSTALLED_RESOURCE_DIRECTORY_LIST_LIMIT=40"
                        break
                    }
                    $entryKind = if ($entry.PSIsContainer) { "directory" } else { "file" }
                    $entryBytes = if ($entry.PSIsContainer) { 0 } else { $entry.Length }
                    Write-Host ("INSTALLED_RESOURCE_ENTRY type={0} bytes={1} name={2}" -f $entryKind, $entryBytes, $entry.Name)
                    $entryCount += 1
                }
            } else {
                Write-Host "INSTALLED_RESOURCE_DIRECTORY_MISSING=$diagnosticDirectory"
            }
        }

        $frontendCandidates = @()
        if (Test-Path -LiteralPath $installRoot -PathType Container) {
            try {
                $frontendCandidates = @(
                    Get-ChildItem -LiteralPath $installRoot -Filter "index.html" -File -Recurse -Force
                )
            } catch {
                Write-Warning "FRONTEND_INDEX_SEARCH_FAILED=$($_.Exception.Message)"
            }
        }

        $candidateCount = 0
        foreach ($candidate in $frontendCandidates) {
            if ($candidateCount -ge 20) {
                break
            }
            $relativeCandidate = $candidate.FullName.Substring($installRoot.Length).TrimStart('\')
            Write-Host "FRONTEND_INDEX_CANDIDATE=$relativeCandidate"
            $candidateCount += 1
        }
        Write-Host "FRONTEND_INDEX_CANDIDATE_COUNT=$($frontendCandidates.Count)"
        throw "INSTALLED_FRONTEND_ENTRY_MISSING"
    }
    if ((Get-Item -LiteralPath $frontend).Length -le 0) {
        throw "INSTALLED_FRONTEND_ENTRY_EMPTY"
    }
    foreach ($path in $requiredFiles) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
            throw "INSTALLED_RESOURCE_MISSING: $([System.IO.Path]::GetFileName($path))"
        }
        if ((Get-Item -LiteralPath $path).Length -le 0) {
            throw "INSTALLED_RESOURCE_EMPTY: $([System.IO.Path]::GetFileName($path))"
        }
    }
    if (-not (Test-Path -LiteralPath $notices -PathType Container)) {
        throw "INSTALLED_THIRD_PARTY_NOTICES_MISSING"
    }
    if (@(Get-ChildItem -LiteralPath $notices -File -Recurse).Count -eq 0) {
        throw "INSTALLED_THIRD_PARTY_NOTICES_EMPTY"
    }

    $binaryPaths = @($backendExe, $cpuWorker, $cudaWorker, $vulkanWorker, $ffmpeg, $ffprobe)
    if ($requestedArch -eq "arm64") {
        $binaryPaths += Join-Path $backendRoot "rdt_whisper_worker_dotprod.exe"
    }
    $inventory = @()
    foreach ($path in $binaryPaths) {
        $peArch = Get-PeArchitecture $path
        if ($peArch -ne $requestedArch) {
            throw "INSTALLED_BINARY_ARCHITECTURE_MISMATCH: $([System.IO.Path]::GetFileName($path)) expected=$requestedArch actual=$peArch"
        }
        $item = Get-Item -LiteralPath $path
        $inventory += [ordered]@{
            name = $item.Name
            size_bytes = $item.Length
            sha256 = Get-FileSha256 $path
            pe_architecture = $peArch
        }
    }
    $report.installed_inventory = $inventory
    $report.installation = [ordered]@{
        path = $installRoot
        backend_resource_path = $backendRoot
        notices_path = $notices
        installed_resources_present = $true
        all_native_executables_match_target_architecture = $true
    }
    $report.actual_install_completed = $true

    if ($ModelId -ne "large-v3-turbo") {
        throw "WINDOWS_INSTALLED_QUALIFICATION_MODEL_PIN_NOT_APPROVED"
    }
    $modelFile = Join-Path $modelRoot "ggml-large-v3-turbo-q5_0.bin"
    $modelSidecar = "$modelFile.rdt-verified.json"

    $serverEnvironment = @{
        RDT_AUTH = "on"
        RDT_TOKEN = -join (1..4 | ForEach-Object { [Guid]::NewGuid().ToString("N") })
        RDT_TOKEN_FILE = Join-Path $workRoot "server-token"
        RDT_AUTH_DB = Join-Path $workRoot "auth.sqlite3"
        RDT_DATA_ROOT = Join-Path $workRoot "recordings"
        RDT_VOICE_HTML = $frontend
        RDT_GGML_MODEL_DIR = $modelRoot
        RDT_WINDOWS_MODEL_DIR = $modelRoot
        RDT_WHISPER_WORKER_EXE = $cpuWorker
        RDT_WHISPER_PROVIDER = "auto"
        RDT_TAILSCALE = "0"
        WHISPER_MODEL_ID = $ModelId
        PYTHONUNBUFFERED = "1"
        FFMPEG_PATH = ""
        FFPROBE_PATH = ""
    }

    foreach ($entry in $serverEnvironment.GetEnumerator()) {
        $savedEnvironment[$entry.Key] = [Environment]::GetEnvironmentVariable(
            $entry.Key, "Process"
        )
        [Environment]::SetEnvironmentVariable(
            $entry.Key, [string]$entry.Value, "Process"
        )
    }

    Write-Host "Downloading and verifying the pinned $ModelId model using the installed backend."
    $downloadExit = Invoke-BoundedNativeProcess `
        -FilePath $backendExe `
        -Arguments @("--download-model", $ModelId) `
        -TimeoutSeconds 1800 `
        -LogPath $modelLog `
        -Environment $serverEnvironment `
        -Label "Pinned model download"
    if ($downloadExit -ne 0) {
        throw "PINNED_MODEL_DOWNLOAD_EXIT_CODE_$downloadExit"
    }
    if (-not (Test-Path -LiteralPath $modelFile -PathType Leaf)) {
        throw "PINNED_MODEL_FILE_MISSING"
    }
    if (-not (Test-Path -LiteralPath $modelSidecar -PathType Leaf)) {
        throw "PINNED_MODEL_VERIFICATION_SIDECAR_MISSING"
    }
    $modelMetadata = Get-Content -LiteralPath $modelSidecar -Raw | ConvertFrom-Json
    $modelHash = Get-FileSha256 $modelFile
    $modelSize = (Get-Item -LiteralPath $modelFile).Length
    if (
        $modelMetadata.schema_version -ne 1 -or
        $modelMetadata.model_id -ne $ModelId -or
        $modelMetadata.repo -ne $ExpectedModelRepo -or
        $modelMetadata.revision -ne $ExpectedModelRevision -or
        $modelMetadata.filename -ne "ggml-large-v3-turbo-q5_0.bin" -or
        $modelMetadata.sha256 -ne $ExpectedLargeV3TurboSha256 -or
        $modelMetadata.size_bytes -ne $modelSize -or
        $modelHash -ne $ExpectedLargeV3TurboSha256
    ) {
        throw "PINNED_MODEL_METADATA_OR_HASH_MISMATCH"
    }
    $report.model = [ordered]@{
        model_id = $ModelId
        repository = $ExpectedModelRepo
        revision = $ExpectedModelRevision
        filename = "ggml-large-v3-turbo-q5_0.bin"
        size_bytes = $modelSize
        sha256 = $modelHash
        registry_sidecar_verified = $true
        download_exit_code = $downloadExit
    }

    $fixtureHash = Get-FileSha256 $fixture
    if ($fixtureHash -ne $ExpectedFixtureSha256) {
        throw "INSTALLED_BENCHMARK_FIXTURE_SHA256_MISMATCH"
    }
    $report.fixture = [ordered]@{
        name = "rdt_benchmark_fixture.wav"
        size_bytes = (Get-Item -LiteralPath $fixture).Length
        sha256 = $fixtureHash
        pinned_hash_verified = $true
    }
    $report.cpu_worker = [ordered]@{
        path = $cpuWorker
        sha256 = Get-FileSha256 $cpuWorker
        pe_architecture = Get-PeArchitecture $cpuWorker
        explicit_cpu_worker_override = $true
        provider_preference = "auto"
    }

    $port = Get-FreeLoopbackPort
    $base = "http://127.0.0.1:$port"
    $token = [string]$serverEnvironment.RDT_TOKEN
    $serverArgs = @("--host", "127.0.0.1", "--port", [string]$port)
    Write-Host "Starting the installed backend on loopback port $port with the packaged CPU worker."
    $serverProcess = Start-Process `
        -FilePath $backendExe `
        -ArgumentList $serverArgs `
        -WorkingDirectory $backendRoot `
        -RedirectStandardOutput $backendStdout `
        -RedirectStandardError $backendStderr `
        -PassThru `
        -WindowStyle Hidden
    $report.backend_pid = $serverProcess.Id

    $handler = [System.Net.Http.HttpClientHandler]::new()
    $httpClient = [System.Net.Http.HttpClient]::new($handler)
    $httpClient.Timeout = [TimeSpan]::FromMinutes(30)
    $httpClient.DefaultRequestHeaders.Authorization = (
        [System.Net.Http.Headers.AuthenticationHeaderValue]::new("Bearer", $token)
    )
    $httpClient.DefaultRequestHeaders.Host = "127.0.0.1:$port"

    $health = $null
    $healthDeadline = [DateTime]::UtcNow.AddSeconds(180)
    while ([DateTime]::UtcNow -lt $healthDeadline) {
        if ($serverProcess.HasExited) {
            throw "INSTALLED_BACKEND_EXITED_BEFORE_HEALTH: $($serverProcess.ExitCode)"
        }
        try {
            $response = $httpClient.GetAsync("$base/health").GetAwaiter().GetResult()
            if ($response.IsSuccessStatusCode) {
                $candidate = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult() |
                    ConvertFrom-Json
                # The Windows engine initializes lazily on the first transcription.
                # HTTP health is sufficient here; readiness is proven after real inference.
                $health = $candidate
                $response.Dispose()
                break
            }
            if ($null -ne $response) { $response.Dispose() }
        } catch {
            Start-Sleep -Milliseconds 250
        }
        Start-Sleep -Milliseconds 250
    }
    if ($null -eq $health) {
        throw "INSTALLED_BACKEND_HEALTH_TIMEOUT"
    }

    $modelsResponse = $httpClient.GetAsync("$base/v1/models").GetAwaiter().GetResult()
    Assert-ResponseSuccess -Response $modelsResponse -Label "MODEL_LIST"
    $models = $modelsResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult() |
        ConvertFrom-Json
    $modelIds = @($models.data | ForEach-Object { [string]$_.id })
    $modelsResponse.Dispose()
    if ($modelIds -notcontains $ModelId) {
        throw "INSTALLED_BACKEND_MODEL_ID_MISSING"
    }

    $multipart = [System.Net.Http.MultipartFormDataContent]::new()
    $fixtureStream = [System.IO.File]::OpenRead($fixture)
    try {
        $multipart.Add(
            [System.Net.Http.StringContent]::new("whisper-1"),
            "model"
        )
        # Deliberately omit language: the pinned smoke fixture is multilingual.
        $multipart.Add(
            [System.Net.Http.StringContent]::new("rdt-installed-$runTag"),
            "job_id"
        )
        $audioContent = [System.Net.Http.StreamContent]::new($fixtureStream)
        $audioContent.Headers.ContentType = (
            [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse("audio/wav")
        )
        $multipart.Add($audioContent, "file", "rdt_benchmark_fixture.wav")

        Write-Host "Submitting the bundled WAV fixture for real installed-package CPU inference."
        $inferenceStart = [System.Diagnostics.Stopwatch]::StartNew()
        $transcriptionResponse = $httpClient.PostAsync(
            "$base/v1/audio/transcriptions",
            $multipart
        ).GetAwaiter().GetResult()
        $inferenceStart.Stop()
        $transcriptionStatusCode = [int]$transcriptionResponse.StatusCode
        Assert-ResponseSuccess -Response $transcriptionResponse -Label "TRANSCRIPTION"
        $transcription = $transcriptionResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult() |
            ConvertFrom-Json
        $transcriptionResponse.Dispose()
    } finally {
        $fixtureStream.Dispose()
        $multipart.Dispose()
    }

    $transcriptText = [string]$transcription.text
    $segments = @($transcription.segments)
    $transcriptNonempty = -not [string]::IsNullOrWhiteSpace($transcriptText)
    $transcriptCharacterCount = $transcriptText.Length
    $transcriptWordCount = [regex]::Matches($transcriptText, '\S+').Count
    $transcriptContentCharacterCount = [regex]::Matches(
        $transcriptText, '[\p{L}\p{N}]'
    ).Count
    $minimumTranscriptContentCharacters = 12
    $transcriptContentQualityVerified = (
        $transcriptContentCharacterCount -ge $minimumTranscriptContentCharacters
    )
    function Get-OptionalJsonFieldValue {
        param(
            [AllowNull()]
            [object]$InputObject,

            [Parameter(Mandatory = $true)]
            [ValidateNotNullOrEmpty()]
            [string]$Name
        )

        if ($null -eq $InputObject) {
            return $null
        }

        $property = $InputObject.PSObject.Properties[$Name]
        if ($null -eq $property) {
            return $null
        }

        return $property.Value
    }

    $detectedLanguage = Get-OptionalJsonFieldValue `
        -InputObject $transcription -Name "language"
    $audioDurationSeconds = Get-OptionalJsonFieldValue `
        -InputObject $transcription -Name "duration_original"
    if ($null -eq $audioDurationSeconds) {
        $audioDurationSeconds = Get-OptionalJsonFieldValue `
            -InputObject $transcription -Name "duration"
    }
    $report.transcription = [ordered]@{
        http_status = $transcriptionStatusCode
        elapsed_ms = [Math]::Round($inferenceStart.Elapsed.TotalMilliseconds, 1)
        transcript_nonempty = $transcriptNonempty
        transcript_character_count = $transcriptCharacterCount
        transcript_word_count = $transcriptWordCount
        detected_language = $detectedLanguage
        content_profile = "multilingual_smoke"
        transcript_content_character_count = $transcriptContentCharacterCount
        minimum_transcript_content_characters = $minimumTranscriptContentCharacters
        transcript_content_quality_verified = $transcriptContentQualityVerified
        segment_count = $segments.Count
        segment_timestamps_checked = $false
        segment_timestamps_valid = $false
        audio_duration_seconds = $audioDurationSeconds
        transcript_text_recorded = $false
    }
    if (-not $transcriptNonempty -or -not $transcriptContentQualityVerified) {
        throw "INSTALLED_CPU_TRANSCRIPT_QUALITY_MINIMUM_CONTENT_NOT_MET"
    }

    $segments = @($transcription.segments)
    if ($segments.Count -eq 0) {
        throw "INSTALLED_CPU_TRANSCRIPTION_SEGMENTS_MISSING"
    }
    $report.transcription["segment_timestamps_checked"] = $true
    foreach ($segment in $segments) {
        $startValue = 0.0
        $endValue = 0.0
        if (
            -not [double]::TryParse([string]$segment.start, [ref]$startValue) -or
            -not [double]::TryParse([string]$segment.end, [ref]$endValue) -or
            $startValue -lt 0 -or $endValue -lt $startValue
        ) {
            throw "INSTALLED_CPU_TRANSCRIPTION_TIMESTAMP_INVALID"
        }
    }

    $report.transcription["segment_timestamps_valid"] = $true
    $finalResponse = $httpClient.GetAsync("$base/health").GetAwaiter().GetResult()
    Assert-ResponseSuccess -Response $finalResponse -Label "POST_INFERENCE_HEALTH"
    $finalHealth = $finalResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult() |
        ConvertFrom-Json
    $finalResponse.Dispose()
    $engine = $finalHealth.engine
    $identity = $engine.worker_identity

    if ($finalHealth.engine_ready -ne $true -or $engine.inference_verified -ne $true) {
        throw "INSTALLED_CPU_POST_INFERENCE_HEALTH_NOT_VERIFIED"
    }
    if ([string]$engine.provider -ne "cpu") {
        throw "INSTALLED_INFERENCE_PROVIDER_NOT_CPU: $($engine.provider)"
    }
    if ([string]$engine.worker_variant -ne "cpu") {
        throw "INSTALLED_INFERENCE_WORKER_VARIANT_NOT_PORTABLE_CPU: $($engine.worker_variant)"
    }
    if ($null -eq $identity) {
        throw "INSTALLED_CPU_WORKER_IDENTITY_MISSING"
    }
    if (
        [string]$identity.provider -ne "cpu" -or
        [string]$identity.worker_variant -ne "cpu"
    ) {
        throw "INSTALLED_CPU_WORKER_IDENTITY_MISMATCH"
    }
    if ((Normalize-Architecture ([string]$identity.architecture)) -ne $requestedArch) {
        throw "INSTALLED_CPU_WORKER_REPORTED_ARCHITECTURE_MISMATCH"
    }
    $reportedWorkerPath = [System.IO.Path]::GetFullPath([string]$identity.worker_path)
    $expectedWorkerPath = [System.IO.Path]::GetFullPath($cpuWorker)
    if (-not $reportedWorkerPath.Equals(
        $expectedWorkerPath,
        [System.StringComparison]::OrdinalIgnoreCase
    )) {
        throw "INSTALLED_CPU_WORKER_PATH_MISMATCH"
    }

    $report.post_inference_health = [ordered]@{
        engine_ready = [bool]$finalHealth.engine_ready
        inference_verified = [bool]$engine.inference_verified
        provider = [string]$engine.provider
        worker_variant = [string]$engine.worker_variant
        worker_identity = $identity
    }
    $report.actual_inference_completed = $true
    $report.outcome = "PASS_REAL_INSTALLED_CPU_INFERENCE"
    $qualificationSucceeded = $true
    Write-Host "PASS: installed $requestedArch package completed real CPU inference."
} catch {
    $report.outcome = "FAIL"
    $report.failure = "{0}: {1}" -f $_.Exception.GetType().Name, $_.Exception.Message
    Write-Host "QUALIFICATION_FAILED: $($report.failure)" -ForegroundColor Red
    throw
} finally {
    if ($null -ne $httpClient) {
        $httpClient.Dispose()
    }

    $serverStopped = $true
    if ($null -ne $serverProcess) {
        try {
            if (-not $serverProcess.HasExited) {
                $serverProcess.Kill($true)
                $serverProcess.WaitForExit(10000) | Out-Null
            }
            $serverStopped = [bool]$serverProcess.HasExited
        } catch {
            $serverStopped = $false
            $report.cleanup_backend_stop_error = $_.Exception.Message
        }
        try {
            $serverProcess.Dispose()
        } catch {}
    }
    $report.server_stopped = $serverStopped
    $report.installer_log = $installerLog
    $report.model_download_log = $modelLog
    $report.backend_stdout_log = $backendStdout
    $report.backend_stderr_log = $backendStderr
    $report.completed_utc = [DateTime]::UtcNow.ToString("o")

    # Do not expose a successful outcome until uninstall and cleanup have completed.
    if ($qualificationSucceeded) {
        $report.outcome = "INCOMPLETE_CLEANUP"
    }

    # Persist diagnostic evidence before removing the isolated installation/cache.
    $persistReport = {
        $json = $report | ConvertTo-Json -Depth 20
        $temporaryReport = "$reportPath.tmp"
        [System.IO.File]::WriteAllText(
            $temporaryReport,
            $json + [Environment]::NewLine,
            [System.Text.UTF8Encoding]::new($false)
        )
        Move-Item -LiteralPath $temporaryReport -Destination $reportPath -Force
    }
    try {
        & $persistReport
        $report.evidence_json = $reportPath
    } catch {
        Write-Host "WARNING: initial qualification evidence could not be finalized: $($_.Exception.Message)" -ForegroundColor Red
    }

    $cleanupCompleted = $true
    foreach ($path in $ownedPaths) {
        if (-not (Test-Path -LiteralPath $path)) {
            continue
        }
        $marker = Join-Path $path ".rdt-qualification-owned"
        $markerValue = if (Test-Path -LiteralPath $marker -PathType Leaf) {
            (Get-Content -LiteralPath $marker -Raw).Trim()
        } else {
            ""
        }
        if ($markerValue -ne $runTag) {
            $cleanupCompleted = $false
            $report.cleanup_error = "OWNERSHIP_MARKER_MISMATCH"
            continue
        }

        try {
            if ($path.Equals(
                $installRoot,
                [System.StringComparison]::OrdinalIgnoreCase
            )) {
                $uninstaller = Join-Path $installRoot "uninstall.exe"
                $uninstallLog = Join-Path $evidenceRoot "uninstaller.log"
                if (-not (Test-Path -LiteralPath $uninstaller -PathType Leaf)) {
                    throw "NSIS_UNINSTALLER_MISSING"
                }
                $uninstallerArch = Get-PeArchitecture $uninstaller
                # NSIS may use its x86 launcher on x64 or ARM64 Windows.
                # Otherwise require the uninstaller to match the selected target.
                if ($uninstallerArch -notin @("x86", $requestedArch)) {
                    throw "NSIS_UNINSTALLER_ARCHITECTURE_MISMATCH"
                }
                $uninstallExit = Invoke-BoundedNativeProcess `
                    -FilePath $uninstaller `
                    -Arguments @("/S") `
                    -TimeoutSeconds 180 `
                    -LogPath $uninstallLog `
                    -Label "NSIS uninstall"
                $report.uninstaller = [ordered]@{
                    path = $uninstaller
                    pe_architecture = $uninstallerArch
                    exit_code = $uninstallExit
                    log = $uninstallLog
                }
                if ($uninstallExit -ne 0) {
                    throw "NSIS_UNINSTALLER_EXIT_CODE_$uninstallExit"
                }
                if (Test-Path -LiteralPath $marker -PathType Leaf) {
                    $postUninstallMarker = (Get-Content -LiteralPath $marker -Raw).Trim()
                    if ($postUninstallMarker -ne $runTag) {
                        throw "NSIS_UNINSTALL_OWNERSHIP_MARKER_CHANGED"
                    }
                    Remove-Item -LiteralPath $marker -Force
                }
            }
            $pathRemoved = $false
            for ($cleanupAttempt = 1; $cleanupAttempt -le 5; $cleanupAttempt++) {
                if (-not (Test-Path -LiteralPath $path)) {
                    $pathRemoved = $true
                    break
                }
                try {
                    Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
                } catch {
                    if (-not (Test-Path -LiteralPath $path)) {
                        $pathRemoved = $true
                        break
                    }
                    if ($cleanupAttempt -eq 5) {
                        throw "QUALIFICATION_TEMP_PATH_CLEANUP_FAILED after $cleanupAttempt attempts: $($_.Exception.Message)"
                    }
                    Write-Warning "Owned cleanup retry $cleanupAttempt/5 for '$path': $($_.Exception.Message)"
                    Start-Sleep -Milliseconds (250 * $cleanupAttempt)
                    continue
                }
                if (-not (Test-Path -LiteralPath $path)) {
                    $pathRemoved = $true
                    break
                }
                if ($cleanupAttempt -lt 5) {
                    Write-Warning "Owned directory still exists after cleanup attempt $cleanupAttempt/5: $path"
                    Start-Sleep -Milliseconds (250 * $cleanupAttempt)
                }
            }
            if (-not $pathRemoved -and (Test-Path -LiteralPath $path)) {
                throw "QUALIFICATION_TEMP_PATH_REMAINS_AFTER_CLEANUP: $path"
            }
        } catch {
            $cleanupCompleted = $false
            $report.cleanup_error = $_.Exception.Message
        }
    }

    foreach ($key in @($savedEnvironment.Keys)) {
        [Environment]::SetEnvironmentVariable(
            $key, $savedEnvironment[$key], "Process"
        )
    }
    $report.cleanup_completed = $cleanupCompleted
    $report.cleanup_completed_utc = [DateTime]::UtcNow.ToString("o")
    if (-not $serverStopped -or -not $cleanupCompleted) {
        $qualificationSucceeded = $false
        $report.outcome = "FAIL_CLEANUP"
        if (-not $report.failure) {
            $report.failure = "Installed backend process stop or NSIS cleanup did not complete."
        }
    } elseif ($qualificationSucceeded) {
        $report.outcome = "PASS_REAL_INSTALLED_CPU_INFERENCE"
    }

    # A qualification cannot pass unless its final cleanup and process state is persisted.
    try {
        & $persistReport
        $evidenceFinalized = $true
    } catch {
        $evidenceFinalized = $false
        $qualificationSucceeded = $false
        $report.outcome = "FAIL_EVIDENCE_PERSIST"
        $report.failure = "Final qualification evidence persistence failed: $($_.Exception.Message)"
        Write-Host "FAIL: final qualification evidence update failed: $($_.Exception.Message)" -ForegroundColor Red
    }
}

if (-not $qualificationSucceeded -or -not $evidenceFinalized) {
    throw "WINDOWS_INSTALLED_PACKAGE_QUALIFICATION_FAILED"
}
Write-Host "Evidence: $reportPath"
