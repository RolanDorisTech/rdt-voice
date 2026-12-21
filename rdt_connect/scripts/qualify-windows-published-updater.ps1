[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("X64", "ARM64")]
    [string]$TargetArch,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$EvidenceDirectory
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Repository = "RolanDorisTech/rdt-voice"
$Targets = @{
    ARM64 = @{
        BaselineTag = "connect-v0.2.0-dev.11-2a07"
        BaselineAsset = "RDT.Connect_0.2.0-dev.11.2A07_arm64-setup.exe"
        BaselineVersion = "0.2.0-dev.11.2A07"
        BaselineMarker = "2A07"
        TargetTag = "rdt-connect-v0.2.0-dev.12-2a08"
        TargetAsset = "RDT.Connect_0.2.0-dev.12.2A08_arm64-setup.exe"
        TargetVersion = "0.2.0-dev.12.2A08"
        TargetMarker = "2A08"
        FeedArchitecture = "aarch64"
        FeedPlatform = "windows-aarch64"
    }
    X64 = @{
        BaselineTag = "connect-v0.2.0-dev.11-3a03"
        BaselineAsset = "RDT.Connect_0.2.0-dev.11.3A03_x64-setup.exe"
        BaselineVersion = "0.2.0-dev.11.3A03"
        BaselineMarker = "3A03"
        TargetTag = "rdt-connect-v0.2.0-dev.12-3a04"
        TargetAsset = "RDT.Connect_0.2.0-dev.12.3A04_x64-setup.exe"
        TargetVersion = "0.2.0-dev.12.3A04"
        TargetMarker = "3A04"
        FeedArchitecture = "x86_64"
        FeedPlatform = "windows-x86_64"
    }
}

$config = $Targets[$TargetArch]
$runnerTemp = [System.IO.Path]::GetFullPath($env:RUNNER_TEMP)
$runTag = [Guid]::NewGuid().ToString("N")
$downloadRoot = Join-Path $runnerTemp "rdt-published-update-download-$TargetArch-$runTag"
$installRoot = Join-Path $runnerTemp "rdt-published-update-install-$TargetArch-$runTag"
$evidenceRoot = [System.IO.Path]::GetFullPath($EvidenceDirectory)
$evidencePath = Join-Path $evidenceRoot "published-updater-qualification.json"
$ownershipPath = Join-Path $installRoot ".rdt-published-update-owner"

if (-not $evidenceRoot.StartsWith(
    $runnerTemp.TrimEnd('\') + '\',
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw "EVIDENCE_DIRECTORY_OUTSIDE_RUNNER_TEMP"
}
if (Test-Path -LiteralPath $downloadRoot) {
    throw "DOWNLOAD_DIRECTORY_ALREADY_EXISTS"
}
if (Test-Path -LiteralPath $installRoot) {
    throw "INSTALL_DIRECTORY_ALREADY_EXISTS"
}
if (Test-Path -LiteralPath $evidenceRoot) {
    if (@(Get-ChildItem -LiteralPath $evidenceRoot -Force).Count -gt 0) {
        throw "EVIDENCE_DIRECTORY_NOT_EMPTY"
    }
} else {
    New-Item -ItemType Directory -Path $evidenceRoot -Force | Out-Null
}

$report = [ordered]@{
    schema = "rdt-windows-published-updater-qualification-v1"
    outcome = "INCOMPLETE"
    target_architecture = $TargetArch
    baseline = [ordered]@{
        tag = $config.BaselineTag
        version = $config.BaselineVersion
        marker = $config.BaselineMarker
        asset = $config.BaselineAsset
        sha256 = $null
        installed_version = $null
        installed_marker = $null
    }
    feed = [ordered]@{
        url = "https://raw.githubusercontent.com/$Repository/main/rdt_connect/updates/dev/windows/$($config.FeedArchitecture)/latest.json"
        platform = $config.FeedPlatform
        version = $null
        asset_url = $null
        signature_present = $false
        signature_asset_sha256 = $null
        signature_asset_sha256_verified = $false
        signature_matches_release_sidecar = $false
    }
    update = [ordered]@{
        discovered = $false
        discovered_version = $null
        install_button_activated = $false
        baseline_process_exited = $false
        installed_executable_changed = $false
        tauri_signature_verification = "NOT_PROVEN"
    }
    relaunch = [ordered]@{
        launched = $false
        version = $null
        marker = $null
    }
    cleanup_completed = $false
    failure = $null
    started_utc = [DateTime]::UtcNow.ToString("o")
}
$failure = $null
$script:CdpSocket = $null
$script:CdpSequence = 0
$script:AppProcess = $null
$script:AppExe = $null
$script:DebugPort = 0
$script:OldWebViewArgs = [Environment]::GetEnvironmentVariable(
    "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
    "Process"
)
$script:OldWebViewUserDataFolder = [Environment]::GetEnvironmentVariable(
    "WEBVIEW2_USER_DATA_FOLDER",
    "Process"
)

function Save-Evidence {
    $report.completed_utc = [DateTime]::UtcNow.ToString("o")
    $json = $report | ConvertTo-Json -Depth 24
    $tempPath = "$evidencePath.tmp"
    [System.IO.File]::WriteAllText(
        $tempPath,
        $json + [Environment]::NewLine,
        [System.Text.UTF8Encoding]::new($false)
    )
    Move-Item -LiteralPath $tempPath -Destination $evidencePath -Force
}

function Get-GitHubHeaders {
    $headers = @{
        Accept = "application/vnd.github+json"
        "X-GitHub-Api-Version" = "2022-11-28"
        "User-Agent" = "RDT-Connect-Published-Updater-Qualification"
    }
    if (-not [string]::IsNullOrWhiteSpace($env:GITHUB_TOKEN)) {
        $headers.Authorization = "Bearer $env:GITHUB_TOKEN"
    }
    return $headers
}

function Get-Release {
    param([Parameter(Mandatory = $true)][string]$Tag)
    $uri = "https://api.github.com/repos/$Repository/releases/tags/$Tag"
    return Invoke-RestMethod -Uri $uri -Headers (Get-GitHubHeaders) -TimeoutSec 45
}

function Get-ReleaseAsset {
    param(
        [Parameter(Mandatory = $true)][object]$Release,
        [Parameter(Mandatory = $true)][string]$Name
    )
    $matches = @($Release.assets | Where-Object { $_.name -ceq $Name })
    if ($matches.Count -ne 1) {
        throw "EXPECTED_ONE_RELEASE_ASSET: tag=$($Release.tag_name) name=$Name found=$($matches.Count)"
    }
    return $matches[0]
}

function Download-ReleaseAsset {
    param(
        [Parameter(Mandatory = $true)][object]$Asset,
        [Parameter(Mandatory = $true)][string]$Destination
    )
    Invoke-WebRequest -Uri $Asset.browser_download_url `
        -Headers (Get-GitHubHeaders) `
        -OutFile $Destination `
        -TimeoutSec 900
    if (-not (Test-Path -LiteralPath $Destination -PathType Leaf)) {
        throw "RELEASE_ASSET_DOWNLOAD_MISSING: $($Asset.name)"
    }
    if ((Get-Item -LiteralPath $Destination).Length -le 0) {
        throw "RELEASE_ASSET_DOWNLOAD_EMPTY: $($Asset.name)"
    }
}

function Get-VerifiedReleaseAssetHash {
    param(
        [Parameter(Mandatory = $true)][object]$Release,
        [Parameter(Mandatory = $true)][object]$Asset,
        [Parameter(Mandatory = $true)][string]$LocalPath
    )
    $actual = (Get-FileHash -LiteralPath $LocalPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $digest = [string]$Asset.digest
    if ($digest -match '^sha256:([0-9a-fA-F]{64})$') {
        if ($actual -ne $Matches[1].ToLowerInvariant()) {
            throw "GITHUB_RELEASE_ASSET_DIGEST_MISMATCH: $($Asset.name)"
        }
        return $actual
    }

    $sidecarName = "$($Asset.name).sha256"
    $sidecars = @($Release.assets | Where-Object { $_.name -ceq $sidecarName })
    if ($sidecars.Count -ne 1) {
        throw "NO_GITHUB_DIGEST_OR_SHA256_SIDECAR: $($Asset.name)"
    }
    $sidecarPath = Join-Path $downloadRoot $sidecarName
    Download-ReleaseAsset -Asset $sidecars[0] -Destination $sidecarPath
    $line = (Get-Content -LiteralPath $sidecarPath -Raw).Trim()
    if ($line -notmatch '^([0-9a-fA-F]{64})\s+(.+)$') {
        throw "BASELINE_SHA256_SIDECAR_MALFORMED"
    }
    if ($Matches[1].ToLowerInvariant() -ne $actual) {
        throw "BASELINE_SHA256_MISMATCH"
    }
    $declaredName = $Matches[2].Trim().TrimStart("*")
    $originalTauriName = [string]$Asset.name -replace '^RDT\.Connect_', 'RDT Connect_'
    $allowedDeclaredNames = @(
        [string]$Asset.name,
        $originalTauriName
    )
    if (-not ($allowedDeclaredNames -ccontains $declaredName)) {
        throw "RELEASE_SHA256_FILENAME_MISMATCH: expected one of [$($allowedDeclaredNames -join '; ')], actual=[$declaredName]"
    }
    return $actual
}

function Get-AppExecutable {
    param([Parameter(Mandatory = $true)][string]$Root)
    $allExecutables = @(
        Get-ChildItem -LiteralPath $Root -Filter "*.exe" -File -Recurse |
        Where-Object { $_.Name -notmatch '^(?i:uninstall)\.exe$' }
    )
    $byProduct = @(
        $allExecutables | Where-Object {
            $_.VersionInfo.ProductName -match 'RDT\s*Connect' -or
            $_.VersionInfo.FileDescription -match 'RDT\s*Connect'
        }
    )
    if ($byProduct.Count -eq 1) {
        return $byProduct[0].FullName
    }
    $byName = @(
        $allExecutables | Where-Object {
            $_.Name -match '^(?i:RDT[ ._-]?Connect)\.exe$'
        }
    )
    if ($byName.Count -eq 1) {
        return $byName[0].FullName
    }
    throw "COULD_NOT_IDENTIFY_EXACTLY_ONE_RDT_CONNECT_EXECUTABLE: product_matches=$($byProduct.Count) name_matches=$($byName.Count)"
}

function Wait-CdpTarget {
    param([int]$TimeoutSeconds = 90)
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $endpoint = "http://127.0.0.1:$script:DebugPort/json/list"
    $lastEndpointError = $null
    $lastSelectionError = $null
    $lastTargetSummary = "(no targets returned)"

    while ([DateTime]::UtcNow -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri $endpoint -TimeoutSec 3
            $targets = @($response.Content | ConvertFrom-Json -Depth 20)
            $summary = @(
                $targets | ForEach-Object {
                    [ordered]@{
                        type = [string]$_.type
                        title = [string]$_.title
                        url = [string]$_.url
                        id = [string]$_.id
                    }
                }
            )
            $lastTargetSummary = ConvertTo-Json -InputObject $summary -Compress -Depth 8
            if ($lastTargetSummary.Length -gt 1800) {
                $lastTargetSummary = $lastTargetSummary.Substring(0, 1800) + "..."
            }

            $pages = @(
                $targets | Where-Object {
                    $_.type -eq "page" -and
                    -not [string]::IsNullOrWhiteSpace([string]$_.webSocketDebuggerUrl)
                }
            )
            $usable = @(
                $pages | Where-Object {
                    $url = [string]$_.url
                    -not [string]::IsNullOrWhiteSpace($url) -and
                    $url -notmatch '^(?i:about:blank|devtools://|chrome-extension://|edge://|chrome://)'
                }
            )
            $preferred = @(
                $usable | Where-Object {
                    ([string]$_.url -match '(?i)tauri\.localhost|rdt[\.\-]?connect') -or
                    ([string]$_.title -match '(?i)RDT\s*Connect')
                }
            )

            if ($preferred.Count -eq 1) {
                return $preferred[0]
            }
            if ($preferred.Count -gt 1) {
                $tauriPages = @(
                    $preferred | Where-Object {
                        [string]$_.url -match '(?i)tauri\.localhost'
                    }
                )
                if ($tauriPages.Count -eq 1) {
                    return $tauriPages[0]
                }
                $lastSelectionError = "MULTIPLE_RDT_CONNECT_PAGE_TARGETS: count=$($preferred.Count)"
            } elseif ($usable.Count -eq 1) {
                return $usable[0]
            } elseif ($usable.Count -gt 1) {
                $lastSelectionError = "MULTIPLE_UNCLASSIFIED_PAGE_TARGETS: count=$($usable.Count)"
            } else {
                $lastSelectionError = "NO_NONBLANK_PAGE_TARGET"
            }
        } catch {
            $lastEndpointError = $_.Exception.Message
        }

        Start-Sleep -Milliseconds 750
    }

    throw (
        "WEBVIEW2_REMOTE_DEBUGGING_TARGET_NOT_FOUND: " +
        "port=$script:DebugPort; endpoint_error=$lastEndpointError; " +
        "selection=$lastSelectionError; targets=$lastTargetSummary"
    )
}

function Connect-Cdp {
    if ($null -ne $script:CdpSocket) {
        try { $script:CdpSocket.Dispose() } catch {}
        $script:CdpSocket = $null
    }
    $target = Wait-CdpTarget
    $socket = [System.Net.WebSockets.ClientWebSocket]::new()
    $socket.Options.SetRequestHeader("Origin", "http://localhost")
    $socket.ConnectAsync(
        [Uri]$target.webSocketDebuggerUrl,
        [Threading.CancellationToken]::None
    ).GetAwaiter().GetResult()
    $script:CdpSocket = $socket
}

function Invoke-CdpCommand {
    param(
        [Parameter(Mandatory = $true)][string]$Method,
        [hashtable]$Parameters = @{}
    )
    if ($null -eq $script:CdpSocket -or
        $script:CdpSocket.State -ne [System.Net.WebSockets.WebSocketState]::Open) {
        throw "WEBVIEW2_CDP_SOCKET_NOT_CONNECTED"
    }

    $script:CdpSequence += 1
    $id = $script:CdpSequence
    $payload = [ordered]@{
        id = $id
        method = $Method
        params = $Parameters
    } | ConvertTo-Json -Compress -Depth 20
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($payload)
    $segment = [System.ArraySegment[byte]]::new($bytes)
    $script:CdpSocket.SendAsync(
        $segment,
        [System.Net.WebSockets.WebSocketMessageType]::Text,
        $true,
        [Threading.CancellationToken]::None
    ).GetAwaiter().GetResult()

    while ($true) {
        $buffer = [byte[]]::new(65536)
        $receiveSegment = [System.ArraySegment[byte]]::new($buffer)
        $stream = [System.IO.MemoryStream]::new()
        do {
            $received = $script:CdpSocket.ReceiveAsync(
                $receiveSegment,
                [Threading.CancellationToken]::None
            ).GetAwaiter().GetResult()
            if ($received.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) {
                throw "WEBVIEW2_CDP_SOCKET_CLOSED"
            }
            $stream.Write($buffer, 0, $received.Count)
        } while (-not $received.EndOfMessage)

        $messageText = [System.Text.Encoding]::UTF8.GetString($stream.ToArray())
        $stream.Dispose()
        $message = $messageText | ConvertFrom-Json
        if ($null -ne $message.id -and [int]$message.id -eq $id) {
            if ($null -ne $message.error) {
                throw "WEBVIEW2_CDP_ERROR: $($message.error.message)"
            }
            return $message.result
        }
    }
}

function Invoke-AppJavaScript {
    param([Parameter(Mandatory = $true)][string]$Expression)
    $reply = Invoke-CdpCommand -Method "Runtime.evaluate" -Parameters @{
        expression = $Expression
        returnByValue = $true
        awaitPromise = $true
    }
    if ($null -ne $reply.exceptionDetails) {
        throw "APP_JAVASCRIPT_EXCEPTION: $($reply.exceptionDetails.text)"
    }
    return $reply.result.value
}

function Get-AppUiState {
    $expression = @'
(() => {
  const get = (id) => document.getElementById(id)?.textContent?.trim() || "";
  const action = document.getElementById("application-update-action-button");
  return JSON.stringify({
    url: String(location.href || ""),
    title: String(document.title || ""),
    readyState: String(document.readyState || ""),
    version: get("header-version-label") + " " + get("about-version-label"),
    buildId: get("header-build-id"),
    message: get("application-update-message"),
    hasHeaderVersion: !!document.getElementById("header-version-label"),
    hasAboutVersion: !!document.getElementById("about-version-label"),
    hasBuildId: !!document.getElementById("header-build-id"),
    hasUpdateMessage: !!document.getElementById("application-update-message"),
    actionHidden: !action || action.hidden,
    actionDisabled: !action || action.disabled,
    actionText: action?.textContent?.trim() || ""
  });
})()
'@
    $raw = Invoke-AppJavaScript -Expression $expression
    if ([string]::IsNullOrWhiteSpace([string]$raw)) {
        throw "APP_UI_STATE_EMPTY"
    }
    return ($raw | ConvertFrom-Json -Depth 12)
}

function Wait-AppUiState {
    param(
        [Parameter(Mandatory = $true)][string]$ExpectedMarker,
        [int]$TimeoutSeconds = 90
    )
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $lastState = $null
    $lastError = $null

    while ([DateTime]::UtcNow -lt $deadline) {
        try {
            $lastState = Get-AppUiState
            $combined = "$($lastState.version) $($lastState.buildId)"
            if ($combined -match [regex]::Escape($ExpectedMarker)) {
                return $lastState
            }
        } catch {
            $lastError = $_.Exception.Message
        }
        Start-Sleep -Seconds 2
    }

    $lastText = if ($null -eq $lastState) {
        "no UI state"
    } else {
        "url=$($lastState.url); title=$($lastState.title); " +
        "readyState=$($lastState.readyState); version=$($lastState.version); " +
        "build=$($lastState.buildId); message=$($lastState.message); " +
        "hasBuildId=$($lastState.hasBuildId)"
    }
    $errorText = if ([string]::IsNullOrWhiteSpace([string]$lastError)) {
        "(none)"
    } else {
        $lastError
    }
    throw (
        "EXPECTED_BUILD_MARKER_NOT_VISIBLE: expected=$ExpectedMarker; " +
        "last=$lastText; last_error=$errorText"
    )
}

function Find-AppProcesses {
    $exePath = [System.IO.Path]::GetFullPath($script:AppExe)
    return @(
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            -not [string]::IsNullOrWhiteSpace($_.ExecutablePath) -and
            [System.IO.Path]::GetFullPath($_.ExecutablePath).Equals(
                $exePath,
                [System.StringComparison]::OrdinalIgnoreCase
            )
        }
    )
}

function Stop-AppProcessesForFreshWebView2Session {
    # The NSIS baseline installer may have launched the app before the
    # WebView2 debugging environment was configured. Stop only the exact
    # executable installed into this run's isolated directory.
    foreach ($process in @(Find-AppProcesses)) {
        Stop-Process -Id ([int]$process.ProcessId) -Force -ErrorAction Stop
    }

    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    do {
        $remaining = @(Find-AppProcesses)
        if ($remaining.Count -eq 0) {
            return
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)

    $pids = (@(Find-AppProcesses) | ForEach-Object { [string]$_.ProcessId }) -join ","
    throw "BASELINE_APP_PROCESSES_DID_NOT_EXIT_BEFORE_DEBUG_LAUNCH: pids=$pids"
}

function Start-AppIfNotRunning {
    $existing = @(Find-AppProcesses)
    if ($existing.Count -eq 0) {
        $script:AppProcess = Start-Process -FilePath $script:AppExe `
            -WorkingDirectory (Split-Path -Parent $script:AppExe) `
            -PassThru
    } else {
        $script:AppProcess = Get-Process -Id ([int]$existing[0].ProcessId) -ErrorAction Stop
    }
}

try {
    New-Item -ItemType Directory -Path $downloadRoot -Force | Out-Null
    New-Item -ItemType Directory -Path $installRoot -Force | Out-Null
    Set-Content -LiteralPath $ownershipPath -Value $runTag -Encoding ascii

    Write-Host "Checking public Dev.12 feed for $TargetArch."
    $feedUri = [string]$report.feed.url
    $feed = Invoke-RestMethod -Uri $feedUri -Headers @{
        "Cache-Control" = "no-cache, no-store, max-age=0"
        Pragma = "no-cache"
    } -TimeoutSec 45
    if ($feed.version -cne $config.TargetVersion) {
        throw "LIVE_FEED_VERSION_MISMATCH: expected=$($config.TargetVersion) actual=$($feed.version)"
    }
    $platformProperty = $feed.platforms.PSObject.Properties[$config.FeedPlatform]
    if ($null -eq $platformProperty) {
        throw "LIVE_FEED_PLATFORM_KEY_MISSING: $($config.FeedPlatform)"
    }
    $feedEntry = $platformProperty.Value
    if ([string]::IsNullOrWhiteSpace([string]$feedEntry.signature)) {
        throw "LIVE_FEED_UPDATER_SIGNATURE_MISSING"
    }
    if (-not ([string]$feedEntry.url).EndsWith(
        "/$($config.TargetAsset)",
        [System.StringComparison]::Ordinal
    )) {
        throw "LIVE_FEED_ASSET_NAME_MISMATCH: $($feedEntry.url)"
    }
    $signatureBytes = [Convert]::FromBase64String([string]$feedEntry.signature)
    if ($signatureBytes.Length -lt 64) {
        throw "LIVE_FEED_UPDATER_SIGNATURE_TOO_SHORT"
    }
    $report.feed.version = [string]$feed.version
    $report.feed.asset_url = [string]$feedEntry.url
    $report.feed.signature_present = $true
    $report.feed.signature_bytes = $signatureBytes.Length

    Write-Host "Resolving published Dev.11 baseline release $($config.BaselineTag)."
    $baselineRelease = Get-Release -Tag $config.BaselineTag
    $baselineAsset = Get-ReleaseAsset -Release $baselineRelease -Name $config.BaselineAsset
    $baselineInstaller = Join-Path $downloadRoot $config.BaselineAsset
    Download-ReleaseAsset -Asset $baselineAsset -Destination $baselineInstaller
    $baselineHash = Get-VerifiedReleaseAssetHash `
        -Release $baselineRelease `
        -Asset $baselineAsset `
        -LocalPath $baselineInstaller
    $report.baseline.sha256 = $baselineHash

    Write-Host "Matching Dev.12 feed signature to its published release sidecar."
    $targetRelease = Get-Release -Tag $config.TargetTag
    $targetAsset = Get-ReleaseAsset -Release $targetRelease -Name $config.TargetAsset
    if ([string]$targetAsset.browser_download_url -cne [string]$feedEntry.url) {
        throw "LIVE_FEED_URL_DOES_NOT_MATCH_PUBLISHED_RELEASE_ASSET"
    }
    $signatureAsset = Get-ReleaseAsset `
        -Release $targetRelease `
        -Name "$($config.TargetAsset).sig"
    $signatureFile = Join-Path $downloadRoot "$($config.TargetAsset).sig"
    Download-ReleaseAsset -Asset $signatureAsset -Destination $signatureFile

    # Verify the SHA-256 of the raw published .sig asset before decoding it.
    $signatureHash = Get-VerifiedReleaseAssetHash `
        -Release $targetRelease `
        -Asset $signatureAsset `
        -LocalPath $signatureFile
    $report.feed.signature_asset_sha256 = $signatureHash
    $report.feed.signature_asset_sha256_verified = $true

    # The public .sig release asset is itself base64 text. The live Tauri
    # feed's signature field is also base64, but decodes directly to the
    # Minisign document. Decode the asset once before comparing the documents.
    $signatureAssetText = [System.Text.Encoding]::ASCII.GetString(
        [System.IO.File]::ReadAllBytes($signatureFile)
    ).Trim()
    $signatureAssetText = [regex]::Replace($signatureAssetText, '\s', '')
    if ([string]::IsNullOrWhiteSpace($signatureAssetText)) {
        throw "PUBLISHED_SIGNATURE_SIDECAR_EMPTY"
    }

    try {
        $publishedSignatureBytes = [Convert]::FromBase64String($signatureAssetText)
    } catch {
        throw "PUBLISHED_SIGNATURE_SIDECAR_BASE64_INVALID: $($_.Exception.Message)"
    }

    if (
        [Convert]::ToBase64String($publishedSignatureBytes) -cne
        [Convert]::ToBase64String($signatureBytes)
    ) {
        throw "LIVE_FEED_SIGNATURE_DOCUMENT_MISMATCH"
    }
    $report.feed.signature_matches_release_sidecar = $true

    Write-Host "Installing existing public Dev.11 $TargetArch baseline into an isolated runner directory."
    $installExit = Start-Process -FilePath $baselineInstaller `
        -ArgumentList @("/S", "/D=$installRoot") `
        -Wait -PassThru -NoNewWindow
    if ($installExit.ExitCode -ne 0) {
        throw "BASELINE_NSIS_INSTALL_EXIT_CODE_$($installExit.ExitCode)"
    }
    if (-not (Test-Path -LiteralPath $ownershipPath -PathType Leaf)) {
        throw "BASELINE_INSTALL_REMOVED_QUALIFICATION_OWNERSHIP_FILE"
    }
    $script:AppExe = Get-AppExecutable -Root $installRoot
    $baselineExeHash = (Get-FileHash -LiteralPath $script:AppExe -Algorithm SHA256).Hash
    $report.baseline.installed_executable = $script:AppExe

    Stop-AppProcessesForFreshWebView2Session

    $listener = [System.Net.Sockets.TcpListener]::new(
        [System.Net.IPAddress]::Loopback,
        0
    )
    $listener.Start()
    $script:DebugPort = ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    $listener.Stop()

    # Isolate the WebView2 profile and force a fresh environment. This avoids
    # attaching to a browser process created by the NSIS installer's optional
    # post-install launch, before the remote-debugging arguments were set.
    $webViewUserData = Join-Path $installRoot ".rdt-webview2-user-data"
    New-Item -ItemType Directory -Path $webViewUserData -Force | Out-Null
    [Environment]::SetEnvironmentVariable(
        "WEBVIEW2_USER_DATA_FOLDER",
        $webViewUserData,
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
        "--remote-debugging-port=$script:DebugPort --remote-allow-origins=*",
        "Process"
    )

    Write-Host "Launching fresh installed Dev.11 process with isolated WebView2 debugging."
    Write-Host "WebView2 debug endpoint: http://127.0.0.1:$script:DebugPort/json/list"
    Start-AppIfNotRunning
    Connect-Cdp
    $baselineUi = Wait-AppUiState -ExpectedMarker $config.BaselineMarker
    if ($baselineUi.version -notmatch [regex]::Escape($config.BaselineVersion) -or
        $baselineUi.buildId -notmatch [regex]::Escape($config.BaselineMarker)) {
        throw "BASELINE_APP_VERSION_OR_MARKER_MISMATCH"
    }
    $report.baseline.installed_version = $baselineUi.version
    $report.baseline.installed_marker = $baselineUi.buildId

    Write-Host "Triggering the real in-app update check."
    $clickCheck = Invoke-AppJavaScript -Expression @'
(() => {
  const button = document.querySelector("#header-check-updates-button") ||
                 document.querySelector("#about-check-updates-button");
  if (!button) return "UPDATE_CHECK_BUTTON_MISSING";
  button.click();
  return "UPDATE_CHECK_CLICKED";
})()
'@
    if ($clickCheck -cne "UPDATE_CHECK_CLICKED") {
        throw "IN_APP_UPDATE_CHECK_COULD_NOT_BE_TRIGGERED: $clickCheck"
    }

    $checkDeadline = [DateTime]::UtcNow.AddSeconds(120)
    $availableState = $null
    while ([DateTime]::UtcNow -lt $checkDeadline) {
        $state = Get-AppUiState
        if (-not $state.actionHidden -and -not $state.actionDisabled) {
            $availableState = $state
            break
        }
        if ($state.message -match '(?i)failed|unsupported|could not|offline|error') {
            throw "IN_APP_UPDATE_CHECK_FAILED: $($state.message)"
        }
        Start-Sleep -Seconds 2
    }
    if ($null -eq $availableState) {
        $lastMessage = if ($null -ne $state) { $state.message } else { "(no status)" }
        throw "DEV12_UPDATE_NOT_DISCOVERED_WITHIN_TIMEOUT: $lastMessage"
    }
    if ($availableState.message -notmatch [regex]::Escape($config.TargetMarker)) {
        throw "DISCOVERED_UPDATE_MARKER_MISMATCH: $($availableState.message)"
    }
    $report.update.discovered = $true
    $report.update.discovered_version = $availableState.message

    Write-Host "Clicking the application's actual Download and Install action."
    $clickInstall = Invoke-AppJavaScript -Expression @'
(() => {
  const button = document.querySelector("#application-update-action-button");
  if (!button || button.hidden || button.disabled) return "UPDATE_INSTALL_BUTTON_NOT_READY";
  button.click();
  return "UPDATE_INSTALL_CLICKED";
})()
'@
    if ($clickInstall -cne "UPDATE_INSTALL_CLICKED") {
        throw "IN_APP_UPDATE_INSTALL_COULD_NOT_BE_TRIGGERED: $clickInstall"
    }
    $report.update.install_button_activated = $true

    Write-Host "Waiting for Tauri's Windows updater to close the baseline app."
    $oldPid = [int]$script:AppProcess.Id
    $appExitDeadline = [DateTime]::UtcNow.AddMinutes(4)
    while ([DateTime]::UtcNow -lt $appExitDeadline) {
        if ($null -eq (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) {
            $report.update.baseline_process_exited = $true
            break
        }
        Start-Sleep -Seconds 2
    }
    if (-not $report.update.baseline_process_exited) {
        throw "BASELINE_APP_DID_NOT_EXIT_AFTER_WINDOWS_UPDATER_INSTALL_REQUEST"
    }

    if ($null -ne $script:CdpSocket) {
        try { $script:CdpSocket.Dispose() } catch {}
        $script:CdpSocket = $null
    }

    Write-Host "Waiting for the updater installer to replace the installed executable."
    $updatedHash = $null
    $updateDeadline = [DateTime]::UtcNow.AddMinutes(8)
    while ([DateTime]::UtcNow -lt $updateDeadline) {
        try {
            if (Test-Path -LiteralPath $script:AppExe -PathType Leaf) {
                $candidateHash = (Get-FileHash -LiteralPath $script:AppExe -Algorithm SHA256).Hash
                if ($candidateHash -ne $baselineExeHash) {
                    $updatedHash = $candidateHash
                    break
                }
            }
        } catch {
            # The NSIS updater may temporarily replace or lock the executable.
        }
        Start-Sleep -Seconds 3
    }
    if ([string]::IsNullOrWhiteSpace([string]$updatedHash)) {
        throw "INSTALLED_EXECUTABLE_WAS_NOT_REPLACED_BY_UPDATER"
    }
    $report.update.installed_executable_changed = $true
    $report.update.installed_executable_sha256 = $updatedHash

    Write-Host "Relaunching the installed app and verifying the public Dev.12 marker."
    Start-AppIfNotRunning
    Connect-Cdp
    $finalUi = Wait-AppUiState -ExpectedMarker $config.TargetMarker
    if ($finalUi.version -notmatch [regex]::Escape($config.TargetVersion) -or
        $finalUi.buildId -notmatch [regex]::Escape($config.TargetMarker)) {
        throw "FINAL_INSTALLED_VERSION_OR_MARKER_MISMATCH"
    }
    $report.relaunch.launched = $true
    $report.relaunch.version = $finalUi.version
    $report.relaunch.marker = $finalUi.buildId
    $report.update.tauri_signature_verification = "PASS: Tauri updater accepted the feed signature and installed the matching signed release asset."
    $report.outcome = "PASS_PUBLISHED_DEV11_TO_DEV12_UPDATE"
    Write-Host "PASS: public $($config.BaselineVersion) updated in-app to $($config.TargetVersion)."
} catch {
    $failure = $_
    $report.outcome = "FAIL"
    $report.failure = "{0}: {1}" -f $_.Exception.GetType().Name, $_.Exception.Message
    Write-Host "PUBLISHED_UPDATER_QUALIFICATION_FAILED: $($report.failure)" -ForegroundColor Red
} finally {
    if ($null -ne $script:CdpSocket) {
        try { $script:CdpSocket.Dispose() } catch {}
        $script:CdpSocket = $null
    }

    [Environment]::SetEnvironmentVariable(
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
        $script:OldWebViewArgs,
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "WEBVIEW2_USER_DATA_FOLDER",
        $script:OldWebViewUserDataFolder,
        "Process"
    )

    $cleanupErrors = @()
    if (-not [string]::IsNullOrWhiteSpace([string]$script:AppExe)) {
        foreach ($process in @(Find-AppProcesses)) {
            try {
                Stop-Process -Id ([int]$process.ProcessId) -Force -ErrorAction Stop
            } catch {
                $cleanupErrors += "APP_PROCESS_STOP_FAILED: $($_.Exception.Message)"
            }
        }
    }

    if (Test-Path -LiteralPath $installRoot) {
        $uninstaller = Join-Path $installRoot "uninstall.exe"
        if (Test-Path -LiteralPath $uninstaller -PathType Leaf) {
            try {
                $uninstall = Start-Process -FilePath $uninstaller `
                    -ArgumentList @("/S") `
                    -Wait -PassThru -NoNewWindow
                if ($uninstall.ExitCode -ne 0) {
                    $cleanupErrors += "NSIS_UNINSTALL_EXIT_CODE_$($uninstall.ExitCode)"
                }
            } catch {
                $cleanupErrors += "NSIS_UNINSTALL_FAILED: $($_.Exception.Message)"
            }
        } else {
            $cleanupErrors += "NSIS_UNINSTALLER_MISSING"
        }
    }

    foreach ($ownedPath in @($installRoot, $downloadRoot)) {
        if (-not (Test-Path -LiteralPath $ownedPath)) {
            continue
        }
        $fullPath = [System.IO.Path]::GetFullPath($ownedPath)
        $runnerPrefix = $runnerTemp.TrimEnd('\') + '\'
        if (-not $fullPath.StartsWith(
            $runnerPrefix,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -or $fullPath -notmatch [regex]::Escape($runTag)) {
            $cleanupErrors += "OWNED_TEMP_PATH_VALIDATION_FAILED: $fullPath"
            continue
        }
        try {
            Remove-Item -LiteralPath $fullPath -Recurse -Force -ErrorAction Stop
        } catch {
            $cleanupErrors += "OWNED_TEMP_PATH_CLEANUP_FAILED: $($_.Exception.Message)"
        }
    }

    $report.cleanup_completed = ($cleanupErrors.Count -eq 0)
    if ($cleanupErrors.Count -gt 0) {
        $report.cleanup_errors = $cleanupErrors
        if ($report.outcome -like "PASS_*") {
            $report.outcome = "FAIL_CLEANUP"
        }
    }

    try {
        Save-Evidence
        Write-Host "Qualification evidence: $evidencePath"
    } catch {
        Write-Host "FAIL: could not persist qualification evidence: $($_.Exception.Message)" -ForegroundColor Red
        $report.outcome = "FAIL_EVIDENCE_PERSIST"
        if ($null -eq $failure) {
            $failure = $_
        }
    }
}

if ($null -ne $failure -or $report.outcome -notlike "PASS_*" -or -not $report.cleanup_completed) {
    throw "PUBLISHED_WINDOWS_UPDATER_QUALIFICATION_FAILED: $($report.outcome)"
}
