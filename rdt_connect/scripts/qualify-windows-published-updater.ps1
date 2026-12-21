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
    webview2 = [ordered]@{
        debug_port = $null
        isolated_user_data_folder = $false
        target_candidates = @()
        selected_target = $null
        last_probe_errors = @()
        last_endpoint_error = $null
        last_ui_error = $null
        process_snapshot = @()
        app_process_id = $null
        debug_argument_evidence = @()
        registry_policy_applied = $false
        registry_policy_hive = $null
        registry_policy_app_id = $null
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
$script:WebViewUserDataFolder = Join-Path $runnerTemp "rdt-published-update-webview2-$TargetArch-$runTag"
$script:OldWebViewArgs = [Environment]::GetEnvironmentVariable(
    "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
    "Process"
)
$script:OldWebViewUserDataFolder = [Environment]::GetEnvironmentVariable(
    "WEBVIEW2_USER_DATA_FOLDER",
    "Process"
)
$script:WebViewPolicySubKey = "Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments"
$script:WebViewPolicyValueName = $null
$script:WebViewPolicyKeyCreated = $false
$script:WebViewPolicyValueChanged = $false
$script:WebViewPolicyApplied = $false
$script:WebViewPolicyOriginalExists = $false
$script:WebViewPolicyOriginalValue = $null
$script:WebViewPolicyOriginalKind = $null
$script:SelectedCdpTarget = $null
$script:LastCdpTargetSummaries = @()
$script:LastCdpProbeErrors = @()
$script:LastCdpEndpointError = $null
$script:LastUiError = $null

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

function Get-SafeCdpTargetSummary {
    param([Parameter(Mandatory = $true)][object]$Target)

    $scheme = "unknown"
    $urlHost = "unavailable"
    try {
        $uri = [Uri]([string]$Target.url)
        $scheme = $uri.Scheme
        $urlHost = if ($uri.IsFile) { "file" } else { $uri.DnsSafeHost }
    } catch {
        # Never persist a full or malformed target URL.
    }

    return [ordered]@{
        id = [string]$Target.id
        type = [string]$Target.type
        scheme = $scheme
        host = $urlHost
        title_matches_app = ([string]$Target.title -match '(?i)RDT\s*Connect')
        has_websocket = (-not [string]::IsNullOrWhiteSpace([string]$Target.webSocketDebuggerUrl))
    }
}

function Wait-CdpTarget {
    param(
        [Parameter(Mandatory = $true)][string]$ExpectedMarker,
        [int]$TimeoutSeconds = 90
    )

    if ([string]::IsNullOrWhiteSpace($ExpectedMarker)) {
        throw "WEBVIEW2_EXPECTED_BUILD_MARKER_MISSING"
    }

    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $endpoint = "http://127.0.0.1:$script:DebugPort/json/list"
    $probeExpression = @'
(() => {
  const get = (id) => document.getElementById(id)?.textContent?.trim() || "";
  const buildElement = document.getElementById("header-build-id");
  const versionElement =
    document.getElementById("header-version-label") ||
    document.getElementById("about-version-label");
  const host = String(location.hostname || "").toLowerCase();
  const ids = [
    "header-version-label",
    "about-version-label",
    "header-build-id",
    "application-update-message",
    "application-update-action-button",
    "header-check-updates-button",
    "about-check-updates-button"
  ];
  return JSON.stringify({
    readyState: document.readyState || "",
    originIsTauri:
      location.protocol === "tauri:" ||
      host === "tauri.localhost" ||
      host.endsWith(".tauri.localhost"),
    titleMatchesApp: /RDT\s*Connect/i.test(document.title || ""),
    hasBuildIdElement: !!buildElement,
    hasVersionElement: !!versionElement,
    buildId: get("header-build-id"),
    version:
      get("header-version-label") + " " + get("about-version-label"),
    appUiMarkerCount: ids.filter((id) => !!document.getElementById(id)).length
  });
})()
'@

    while ([DateTime]::UtcNow -lt $deadline) {
        $pages = @()
        try {
            $targets = @(Invoke-RestMethod -Uri $endpoint -TimeoutSec 3)
            $pages = @(
                $targets | Where-Object {
                    $_.type -eq "page" -and
                    -not [string]::IsNullOrWhiteSpace([string]$_.webSocketDebuggerUrl)
                }
            )
            $script:LastCdpEndpointError = $null
        } catch {
            $script:LastCdpEndpointError = (
                "$($_.Exception.GetType().Name): $($_.Exception.Message)"
            )
        }

        $summaries = @(
            $pages | ForEach-Object { Get-SafeCdpTargetSummary -Target $_ }
        )
        $script:LastCdpTargetSummaries = $summaries
        $report.webview2.target_candidates = $summaries

        foreach ($target in $pages) {
            $socket = [System.Net.WebSockets.ClientWebSocket]::new()
            $accepted = $false
            $probeError = $null

            try {
                $socket.Options.SetRequestHeader("Origin", "http://localhost")
                $connectTask = $socket.ConnectAsync(
                    [Uri]$target.webSocketDebuggerUrl,
                    [Threading.CancellationToken]::None
                )
                # Await the connection but suppress the runtime's
                # VoidTaskResult from the PowerShell success pipeline.
                $null = $connectTask.GetAwaiter().GetResult()

                $script:CdpSocket = $socket
                $script:CdpSequence = 0

                $probeRaw = Invoke-AppJavaScript -Expression $probeExpression
                if ([string]::IsNullOrWhiteSpace([string]$probeRaw)) {
                    throw "WEBVIEW2_RDT_CONNECT_PROBE_EMPTY"
                }

                $probe = $probeRaw | ConvertFrom-Json
                $summary = Get-SafeCdpTargetSummary -Target $target
                $markerVisible = (
                    [bool]$probe.hasBuildIdElement -and
                    -not [string]::IsNullOrWhiteSpace([string]$probe.buildId) -and
                    ([string]$probe.buildId).Contains(
                        $ExpectedMarker,
                        [System.StringComparison]::OrdinalIgnoreCase
                    )
                )
                $summary["expected_marker_visible"] = $markerVisible

                if ($markerVisible) {
                    $accepted = $true
                    $script:SelectedCdpTarget = $summary
                    $report.webview2.selected_target = $summary

                    Write-Host (
                        "Attached to the expected RDT Connect build: " +
                        "target=$($summary.id); marker=$ExpectedMarker; " +
                        "scheme=$($summary.scheme); host=$($summary.host); " +
                        "ui_markers=$($probe.appUiMarkerCount); ready=$($probe.readyState)"
                    )
                    return $target
                }

                $observedBuildId = [string]$probe.buildId
                if ($observedBuildId.Length -gt 80) {
                    $observedBuildId = $observedBuildId.Substring(0, 80)
                }

                $probeError = (
                    "target=$($summary.id): expected_marker=$ExpectedMarker; " +
                    "observed_build_id=$observedBuildId; " +
                    "build_element=$($probe.hasBuildIdElement); " +
                    "version_element=$($probe.hasVersionElement); " +
                    "tauri_origin=$($probe.originIsTauri); " +
                    "title_match=$($probe.titleMatchesApp); " +
                    "ui_marker_count=$($probe.appUiMarkerCount)"
                )
            } catch {
                $probeError = (
                    "target=$([string]$target.id): " +
                    "$($_.Exception.GetType().Name): $($_.Exception.Message)"
                )
            } finally {
                if (-not $accepted) {
                    try { $socket.Dispose() } catch {}
                    $script:CdpSocket = $null
                }
            }

            if (-not [string]::IsNullOrWhiteSpace([string]$probeError)) {
                $script:LastCdpProbeErrors += $probeError
                if ($script:LastCdpProbeErrors.Count -gt 8) {
                    $script:LastCdpProbeErrors = @(
                        $script:LastCdpProbeErrors | Select-Object -Last 8
                    )
                }
            }
        }

        Start-Sleep -Milliseconds 750
    }

    $processSnapshot = @(Get-AppProcessSnapshot)
    $debugArgumentEvidence = @(Get-WebView2DebugArgumentEvidence)
    $report.webview2.debug_argument_evidence = $debugArgumentEvidence
    $debugArgumentJson = ConvertTo-Json -InputObject @($debugArgumentEvidence) -Compress -Depth 6
    if ($debugArgumentJson.Length -gt 1200) {
        $debugArgumentJson = $debugArgumentJson.Substring(0, 1200)
    }
    $report.webview2.last_probe_errors = @($script:LastCdpProbeErrors)
    $report.webview2.last_endpoint_error = $script:LastCdpEndpointError
    $report.webview2.process_snapshot = $processSnapshot

    $candidateJson = ConvertTo-Json -InputObject @($script:LastCdpTargetSummaries) -Compress -Depth 8
    $probeJson = ConvertTo-Json -InputObject @($script:LastCdpProbeErrors) -Compress -Depth 8
    $processJson = ConvertTo-Json -InputObject @($processSnapshot) -Compress -Depth 8
    if ($candidateJson.Length -gt 1200) { $candidateJson = $candidateJson.Substring(0, 1200) }
    if ($probeJson.Length -gt 1200) { $probeJson = $probeJson.Substring(0, 1200) }
    if ($processJson.Length -gt 1200) { $processJson = $processJson.Substring(0, 1200) }

    throw (
        "WEBVIEW2_EXPECTED_RDT_CONNECT_BUILD_TARGET_NOT_FOUND: " +
        "expected_marker=$ExpectedMarker; port=$script:DebugPort; " +
        "page_count=$($script:LastCdpTargetSummaries.Count); " +
        "targets=$candidateJson; probe_errors=$probeJson; " +
        "processes=$processJson; webview2_arguments=$debugArgumentJson; " +
        "endpoint_error=$script:LastCdpEndpointError"
    )
}

function Connect-Cdp {
    param(
        [Parameter(Mandatory = $true)][string]$ExpectedMarker
    )

    if ($null -ne $script:CdpSocket) {
        try { $script:CdpSocket.Dispose() } catch {}
        $script:CdpSocket = $null
    }

    $script:SelectedCdpTarget = $null
    $null = Wait-CdpTarget -ExpectedMarker $ExpectedMarker

    if (
        $null -eq $script:CdpSocket -or
        $script:CdpSocket.State -ne [System.Net.WebSockets.WebSocketState]::Open
    ) {
        throw "WEBVIEW2_EXPECTED_TARGET_SELECTED_WITHOUT_OPEN_SOCKET"
    }
}

function Get-OptionalObjectProperty {
    param(
        [Parameter(Mandatory = $true)]
        [AllowNull()]
        [object]$InputObject,

        [Parameter(Mandatory = $true)]
        [string]$Name
    )
    if ($null -eq $InputObject) {
        return $null
    }
    $property = $InputObject.PSObject.Properties[$Name]
    if ($null -eq $property) {
        return $null
    }
    $value = $property.Value
    return ,$value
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
    $sendTask = $script:CdpSocket.SendAsync(
        $segment,
        [System.Net.WebSockets.WebSocketMessageType]::Text,
        $true,
        [Threading.CancellationToken]::None
    )
    # SendAsync's ValueTask/Task completion can surface an internal
    # VoidTaskResult as pipeline output. Await it and explicitly discard it;
    # Invoke-CdpCommand must emit only the matching CDP response object.
    $null = $sendTask.GetAwaiter().GetResult()

    while ($true) {
        $buffer = [byte[]]::new(65536)
        $receiveSegment = [System.ArraySegment[byte]]::new($buffer)
        $stream = [System.IO.MemoryStream]::new()
        do {
            $receiveTask = $script:CdpSocket.ReceiveAsync(
                $receiveSegment,
                [Threading.CancellationToken]::None
            )
            if (-not $receiveTask.Wait([TimeSpan]::FromSeconds(15))) {
                throw "WEBVIEW2_CDP_RESPONSE_TIMEOUT"
            }
            $received = $receiveTask.GetAwaiter().GetResult()
            if ($received.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) {
                throw "WEBVIEW2_CDP_SOCKET_CLOSED"
            }
            $stream.Write($buffer, 0, $received.Count)
        } while (-not $received.EndOfMessage)

        $messageText = [System.Text.Encoding]::UTF8.GetString($stream.ToArray())
        $stream.Dispose()
        $message = $messageText | ConvertFrom-Json
        $messageId = Get-OptionalObjectProperty -InputObject $message -Name "id"
        if ($null -ne $messageId -and [int]$messageId -eq $id) {
            $cdpError = Get-OptionalObjectProperty -InputObject $message -Name "error"
            if ($null -ne $cdpError) {
                $errorMessage = Get-OptionalObjectProperty -InputObject $cdpError -Name "message"
                throw "WEBVIEW2_CDP_ERROR: $errorMessage"
            }
            $result = Get-OptionalObjectProperty -InputObject $message -Name "result"
            if ($null -eq $result) {
                throw "WEBVIEW2_CDP_RESULT_MISSING"
            }
            return ,$result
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

    if ($reply -is [System.Array]) {
        if ($reply -is [byte[]]) {
            throw "WEBVIEW2_CDP_BYTE_ARRAY_UNEXPECTED: count=$($reply.Length)"
        }
        if ($reply.Length -ne 1) {
            $elementTypes = @(
                foreach ($item in $reply) {
                    if ($null -eq $item) { "null" }
                    else { $item.GetType().FullName }
                }
            ) -join ","
            throw (
                "WEBVIEW2_CDP_EVALUATE_RESPONSE_ARRAY: " +
                "count=$($reply.Length); element_types=$elementTypes"
            )
        }
        $reply = $reply[0]
    }

    if ($null -eq $reply) {
        throw "WEBVIEW2_CDP_EVALUATE_RESULT_MISSING: null response"
    }

    $exceptionDetails = Get-OptionalObjectProperty -InputObject $reply -Name "exceptionDetails"
    if ($null -ne $exceptionDetails) {
        $exceptionText = Get-OptionalObjectProperty -InputObject $exceptionDetails -Name "text"
        throw "APP_JAVASCRIPT_EXCEPTION: $exceptionText"
    }

    $remoteObject = Get-OptionalObjectProperty -InputObject $reply -Name "result"

    if ($remoteObject -is [System.Array]) {
        if ($remoteObject -is [byte[]] -or $remoteObject.Length -ne 1) {
            throw (
                "WEBVIEW2_CDP_REMOTE_OBJECT_ARRAY_UNEXPECTED: " +
                "count=$($remoteObject.Length)"
            )
        }
        $remoteObject = $remoteObject[0]
    }

    if ($null -eq $remoteObject) {
        $remoteType = Get-OptionalObjectProperty -InputObject $reply -Name "type"
        if ([string]::IsNullOrWhiteSpace([string]$remoteType)) {
            $replyFields = @(
                $reply.PSObject.Properties | ForEach-Object { $_.Name }
            ) -join ","
            throw "WEBVIEW2_CDP_EVALUATE_RESULT_MISSING: fields=$replyFields"
        }
        # Support a direct Runtime.RemoteObject response.
        $remoteObject = $reply
    }

    $remoteValueProperty = $remoteObject.PSObject.Properties["value"]
    if ($null -eq $remoteValueProperty) {
        $remoteType = Get-OptionalObjectProperty -InputObject $remoteObject -Name "type"
        if ([string]$remoteType -eq "undefined") {
            return $null
        }
        throw "WEBVIEW2_CDP_REMOTE_OBJECT_VALUE_MISSING: type=$remoteType"
    }

    $remoteValue = $remoteValueProperty.Value
    return ,$remoteValue
}
function Get-AppUiState {
    $expression = @'
(() => {
  const get = (id) => document.getElementById(id)?.textContent?.trim() || "";
  const action = document.getElementById("application-update-action-button");
  const ids = [
    "header-version-label",
    "about-version-label",
    "header-build-id",
    "application-update-message",
    "application-update-action-button",
    "header-check-updates-button",
    "about-check-updates-button"
  ];
  const host = String(location.hostname || "").toLowerCase();
  return JSON.stringify({
    version: get("header-version-label") + " " + get("about-version-label"),
    buildId: get("header-build-id"),
    message: get("application-update-message"),
    actionHidden: !action || action.hidden,
    actionDisabled: !action || action.disabled,
    actionText: action?.textContent?.trim() || "",
    readyState: document.readyState || "",
    originIsTauri:
      location.protocol === "tauri:" ||
      host === "tauri.localhost" ||
      host.endsWith(".tauri.localhost"),
    appUiElementsPresent: ids.filter((id) => !!document.getElementById(id))
  });
})()
'@
    $raw = Invoke-AppJavaScript -Expression $expression
    if ([string]::IsNullOrWhiteSpace([string]$raw)) {
        throw "APP_UI_STATE_EMPTY"
    }
    return ($raw | ConvertFrom-Json)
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
            $lastError = "$($_.Exception.GetType().Name): $($_.Exception.Message)"
            $script:LastUiError = $lastError
        }
        Start-Sleep -Seconds 2
    }

    $lastText = if ($null -eq $lastState) {
        "no UI state"
    } else {
        "version=$($lastState.version); build=$($lastState.buildId); " +
        "message=$($lastState.message); ready=$($lastState.readyState); " +
        "tauri_origin=$($lastState.originIsTauri); " +
        "ui_elements=$(@($lastState.appUiElementsPresent) -join ',')"
    }

    $processSnapshot = @(Get-AppProcessSnapshot)
    $report.webview2.last_ui_error = $lastError
    $report.webview2.process_snapshot = $processSnapshot

    $targetJson = ConvertTo-Json -InputObject $script:SelectedCdpTarget -Compress -Depth 6
    $processJson = ConvertTo-Json -InputObject @($processSnapshot) -Compress -Depth 8
    if ($processJson.Length -gt 1200) { $processJson = $processJson.Substring(0, 1200) }

    throw (
        "EXPECTED_BUILD_MARKER_NOT_VISIBLE: expected=$ExpectedMarker; " +
        "last=$lastText; last_error=$lastError; " +
        "selected_target=$targetJson; processes=$processJson"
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

function Set-WebViewDebugRegistryPolicy {
    param([Parameter(Mandatory = $true)][string]$Arguments)

    $script:WebViewPolicyValueName = "*"
    if ([string]::IsNullOrWhiteSpace($script:WebViewPolicyValueName)) {
        throw "WEBVIEW2_DEBUG_POLICY_APP_NAME_MISSING"
    }

    # Elevated WebView2 hosts ignore environment and HKCU overrides.
    # The ephemeral CI runner uses the documented HKLM wildcard fallback
    # for AdditionalBrowserArguments and restores it in finally.
    $registryRoot = [Microsoft.Win32.Registry]::LocalMachine
    $key = $registryRoot.OpenSubKey($script:WebViewPolicySubKey, $true)
    if ($null -eq $key) {
        $key = $registryRoot.CreateSubKey($script:WebViewPolicySubKey)
        $script:WebViewPolicyKeyCreated = $true
    }
    if ($null -eq $key) {
        throw "WEBVIEW2_DEBUG_POLICY_KEY_CREATE_FAILED"
    }

    try {
        $existingNames = @($key.GetValueNames())
        if ($existingNames -contains $script:WebViewPolicyValueName) {
            $script:WebViewPolicyOriginalExists = $true
            $script:WebViewPolicyOriginalValue = $key.GetValue(
                $script:WebViewPolicyValueName,
                $null,
                [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames
            )
            $script:WebViewPolicyOriginalKind = $key.GetValueKind(
                $script:WebViewPolicyValueName
            )
        }

        $key.SetValue(
            $script:WebViewPolicyValueName,
            $Arguments,
            [Microsoft.Win32.RegistryValueKind]::String
        )
        $script:WebViewPolicyValueChanged = $true
        $script:WebViewPolicyApplied = $true
    } finally {
        $key.Dispose()
    }
}

function Restore-WebViewDebugRegistryPolicy {
    if (
        -not $script:WebViewPolicyValueChanged -and
        -not $script:WebViewPolicyKeyCreated
    ) {
        return
    }

    $registryRoot = [Microsoft.Win32.Registry]::LocalMachine
    $key = $registryRoot.OpenSubKey($script:WebViewPolicySubKey, $true)
    if ($null -eq $key) {
        $script:WebViewPolicyValueChanged = $false
        $script:WebViewPolicyApplied = $false
        $script:WebViewPolicyKeyCreated = $false
        return
    }

    $keyIsEmpty = $false
    try {
        if ($script:WebViewPolicyValueChanged) {
            if ($script:WebViewPolicyOriginalExists) {
                $key.SetValue(
                    $script:WebViewPolicyValueName,
                    $script:WebViewPolicyOriginalValue,
                    $script:WebViewPolicyOriginalKind
                )
            } else {
                $key.DeleteValue($script:WebViewPolicyValueName, $false)
            }
        }

        $keyIsEmpty = (
            @($key.GetValueNames()).Count -eq 0 -and
            @($key.GetSubKeyNames()).Count -eq 0
        )
    } finally {
        $key.Dispose()
    }

    if ($script:WebViewPolicyKeyCreated -and $keyIsEmpty) {
        $registryRoot.DeleteSubKey($script:WebViewPolicySubKey, $false)
    }

    $script:WebViewPolicyValueChanged = $false
    $script:WebViewPolicyApplied = $false
    $script:WebViewPolicyKeyCreated = $false
}

function Get-WebView2DebugArgumentEvidence {
    try {
        $snapshot = @(Get-AppProcessSnapshot)
        $browserIds = @(
            $snapshot |
            Where-Object { $_.name -match '^(?i:msedgewebview2\.exe)$' } |
            ForEach-Object { [int]$_.pid }
        )
        if ($browserIds.Count -eq 0) {
            return @()
        }

        $allProcesses = @(Get-CimInstance Win32_Process -ErrorAction Stop)
        return @(
            $allProcesses |
            Where-Object { $browserIds -contains [int]$_.ProcessId } |
            ForEach-Object {
                $commandLine = [string]$_.CommandLine
                [ordered]@{
                    name = [string]$_.Name
                    pid = [int]$_.ProcessId
                    remote_debugging_argument_present = (
                        $commandLine.IndexOf(
                            "--remote-debugging-port=$script:DebugPort",
                            [System.StringComparison]::OrdinalIgnoreCase
                        ) -ge 0
                    )
                }
            }
        )
    } catch {
        return @(
            [ordered]@{
                diagnostic_error = $_.Exception.GetType().Name
            }
        )
    }
}

function Get-AppProcessSnapshot {
    $snapshot = @()
    try {
        $roots = @(Find-AppProcesses)
        if ($roots.Count -eq 0) {
            $report.webview2.process_snapshot = @()
            return @()
        }

        $allProcesses = @(Get-CimInstance Win32_Process -ErrorAction Stop)
        $ownedIds = @{}
        foreach ($root in $roots) {
            $ownedIds[[int]$root.ProcessId] = $true
        }

        $changed = $true
        while ($changed) {
            $changed = $false
            foreach ($process in $allProcesses) {
                $processId = [int]$process.ProcessId
                $parentId = [int]$process.ParentProcessId
                if (
                    -not $ownedIds.ContainsKey($processId) -and
                    $ownedIds.ContainsKey($parentId)
                ) {
                    $ownedIds[$processId] = $true
                    $changed = $true
                }
            }
        }

        $snapshot = @(
            $allProcesses |
            Where-Object { $ownedIds.ContainsKey([int]$_.ProcessId) } |
            Sort-Object ProcessId |
            ForEach-Object {
                [ordered]@{
                    name = [string]$_.Name
                    pid = [int]$_.ProcessId
                    parent_pid = [int]$_.ParentProcessId
                }
            }
        )
    } catch {
        $snapshot = @(
            [ordered]@{
                diagnostic_error = $_.Exception.GetType().Name
            }
        )
    }

    $report.webview2.process_snapshot = $snapshot
    return $snapshot
}

function Stop-AppProcessTree {
    param([Parameter(Mandatory = $true)][object[]]$RootProcesses)

    $roots = @($RootProcesses)
    if ($roots.Count -eq 0) {
        return 0
    }

    $allProcesses = @(Get-CimInstance Win32_Process -ErrorAction Stop)
    $ownedIds = @{}
    $depthById = @{}
    foreach ($root in $roots) {
        $rootId = [int]$root.ProcessId
        $ownedIds[$rootId] = $true
        $depthById[$rootId] = 0
    }

    $descendants = @()
    $changed = $true
    while ($changed) {
        $changed = $false
        foreach ($process in $allProcesses) {
            $processId = [int]$process.ProcessId
            $parentId = [int]$process.ParentProcessId
            if (
                -not $ownedIds.ContainsKey($processId) -and
                $ownedIds.ContainsKey($parentId)
            ) {
                $ownedIds[$processId] = $true
                $depthById[$processId] = $depthById[$parentId] + 1
                $descendants += $process
                $changed = $true
            }
        }
    }

    $orderedDescendants = @(
        $descendants |
        Sort-Object { $depthById[[int]$_.ProcessId] } -Descending
    )
    foreach ($process in $orderedDescendants) {
        Stop-Process -Id ([int]$process.ProcessId) -Force -ErrorAction SilentlyContinue
    }
    foreach ($root in $roots) {
        Stop-Process -Id ([int]$root.ProcessId) -Force -ErrorAction SilentlyContinue
    }

    $ownedProcessIds = @()
    foreach ($root in $roots) {
        $ownedProcessIds += [int]$root.ProcessId
    }
    foreach ($process in $descendants) {
        $ownedProcessIds += [int]$process.ProcessId
    }
    $ownedProcessIds = @($ownedProcessIds | Sort-Object -Unique)

    $stopDeadline = [DateTime]::UtcNow.AddSeconds(20)
    $remainingProcessIds = @()
    while ([DateTime]::UtcNow -lt $stopDeadline) {
        $remainingProcessIds = @(
            $ownedProcessIds | Where-Object {
                $null -ne (Get-Process -Id ([int]$_) -ErrorAction SilentlyContinue)
            }
        )
        if ($remainingProcessIds.Count -eq 0) {
            break
        }
        Start-Sleep -Milliseconds 250
    }

    if ($remainingProcessIds.Count -gt 0) {
        throw "RDT_CONNECT_OWNED_PROCESS_TREE_DID_NOT_EXIT: remaining=$($remainingProcessIds.Count)"
    }
    return [int]$descendants.Count
}

function Start-AppIfNotRunning {
    # The NSIS baseline installer may start the app before WebView2 debug
    # arguments are configured. Stop this isolated app's full process tree,
    # including WebView2 descendants, before the debug-enabled launch.
    $existing = @(Find-AppProcesses)
    if ($existing.Count -gt 0) {
        $stoppedDescendants = Stop-AppProcessTree -RootProcesses $existing
        Write-Host (
            "Stopped $($existing.Count) installed app process(es) and " +
            "$stoppedDescendants owned descendant process(es) before debug launch."
        )

        $stopDeadline = [DateTime]::UtcNow.AddSeconds(20)
        while ([DateTime]::UtcNow -lt $stopDeadline) {
            if (@(Find-AppProcesses).Count -eq 0) { break }
            Start-Sleep -Milliseconds 250
        }
        if (@(Find-AppProcesses).Count -gt 0) {
            throw "RDT_CONNECT_OWNED_PROCESS_DID_NOT_EXIT_BEFORE_DEBUG_LAUNCH"
        }
    }

    $script:AppProcess = Start-Process -FilePath $script:AppExe `
        -WorkingDirectory (Split-Path -Parent $script:AppExe) `
        -PassThru

    $startDeadline = [DateTime]::UtcNow.AddSeconds(30)
    $startExitCode = $null
    while ([DateTime]::UtcNow -lt $startDeadline) {
        $running = @(Find-AppProcesses)
        if ($running.Count -gt 0) {
            $primary = $running | Sort-Object ProcessId | Select-Object -First 1
            $script:AppProcess = Get-Process -Id ([int]$primary.ProcessId) -ErrorAction Stop
            $report.webview2.app_process_id = [int]$primary.ProcessId
            $report.webview2.process_snapshot = @(Get-AppProcessSnapshot)
            Write-Host "RDT Connect process started: pid=$($primary.ProcessId)."
            return
        }

        if ($script:AppProcess.HasExited) {
            $startExitCode = $script:AppProcess.ExitCode
            break
        }
        Start-Sleep -Milliseconds 500
    }

    $processSnapshot = @(Get-AppProcessSnapshot)
    $report.webview2.process_snapshot = $processSnapshot
    $processJson = ConvertTo-Json -InputObject @($processSnapshot) -Compress -Depth 8
    if ($processJson.Length -gt 1200) { $processJson = $processJson.Substring(0, 1200) }

    throw (
        "RDT_CONNECT_PROCESS_STARTUP_FAILED: " +
        "start_pid=$($script:AppProcess.Id); exit_code=$startExitCode; " +
        "processes=$processJson"
    )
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

    $listener = [System.Net.Sockets.TcpListener]::new(
        [System.Net.IPAddress]::Loopback,
        0
    )
    $listener.Start()
    $script:DebugPort = ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    $listener.Stop()

    if (Test-Path -LiteralPath $script:WebViewUserDataFolder) {
        throw "WEBVIEW2_USER_DATA_DIRECTORY_ALREADY_EXISTS"
    }
    New-Item -ItemType Directory -Path $script:WebViewUserDataFolder -Force | Out-Null

    [Environment]::SetEnvironmentVariable(
        "WEBVIEW2_USER_DATA_FOLDER",
        $script:WebViewUserDataFolder,
        "Process"
    )
    $debugArguments = (
        "--remote-debugging-port=$script:DebugPort " +
        "--remote-allow-origins=http://localhost"
    )
    [Environment]::SetEnvironmentVariable(
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
        $debugArguments,
        "Process"
    )
    Set-WebViewDebugRegistryPolicy -Arguments $debugArguments
    $report.webview2.registry_policy_applied = $true
    $report.webview2.registry_policy_hive = "HKLM"
    $report.webview2.registry_policy_app_id = "*"

    $report.webview2.debug_port = [int]$script:DebugPort
    $report.webview2.isolated_user_data_folder = $true

    Write-Host (
        "Launching installed Dev.11 app with loopback-only WebView2 debugging; " +
        "port=$script:DebugPort; isolated_user_data_folder=true."
    )
    Start-AppIfNotRunning
    $report.webview2.process_snapshot = @(Get-AppProcessSnapshot)
    Connect-Cdp -ExpectedMarker $config.BaselineMarker
    $baselineUi = Wait-AppUiState -ExpectedMarker $config.BaselineMarker

    # The application UI displays the stable Dev.11 version separately
    # from its architecture-specific build marker. Validate both fields:
    # 0.2.0-dev.11 + 2A07, or 0.2.0-dev.11 + 3A03.
    $baselineVersionCore = [string]$config.BaselineVersion -replace '\.[^.]+$', ''
    $observedBaselineVersion = [string]$baselineUi.version
    $observedBaselineMarker = [string]$baselineUi.buildId

    # Record observations before validation so failed evidence is useful.
    $report.baseline.installed_version = $observedBaselineVersion
    $report.baseline.installed_marker = $observedBaselineMarker

    $baselineVersionMatches = (
        -not [string]::IsNullOrWhiteSpace($observedBaselineVersion) -and
        $observedBaselineVersion.Contains(
            $baselineVersionCore,
            [System.StringComparison]::OrdinalIgnoreCase
        )
    )
    $baselineMarkerMatches = (
        -not [string]::IsNullOrWhiteSpace($observedBaselineMarker) -and
        $observedBaselineMarker.Contains(
            [string]$config.BaselineMarker,
            [System.StringComparison]::OrdinalIgnoreCase
        )
    )

    if (-not $baselineVersionMatches -or -not $baselineMarkerMatches) {
        $safeObservedVersion = $observedBaselineVersion
        $safeObservedMarker = $observedBaselineMarker
        if ($safeObservedVersion.Length -gt 100) {
            $safeObservedVersion = $safeObservedVersion.Substring(0, 100)
        }
        if ($safeObservedMarker.Length -gt 40) {
            $safeObservedMarker = $safeObservedMarker.Substring(0, 40)
        }
        throw (
            "BASELINE_APP_VERSION_OR_MARKER_MISMATCH: " +
            "expected_version_core=$baselineVersionCore; " +
            "expected_marker=$($config.BaselineMarker); " +
            "version_matches=$baselineVersionMatches; " +
            "marker_matches=$baselineMarkerMatches; " +
            "observed_version=$safeObservedVersion; " +
            "observed_marker=$safeObservedMarker"
        )
    }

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
    Connect-Cdp -ExpectedMarker $config.TargetMarker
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

    try {
        Restore-WebViewDebugRegistryPolicy
    } catch {
        $cleanupErrors += "WEBVIEW2_DEBUG_REGISTRY_POLICY_RESTORE_FAILED: $($_.Exception.Message)"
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

    foreach ($ownedPath in @($installRoot, $downloadRoot, $script:WebViewUserDataFolder)) {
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
