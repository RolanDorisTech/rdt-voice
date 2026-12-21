from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = (
    ROOT / "rdt_connect/scripts/qualify-windows-published-updater.ps1"
).read_text(encoding="utf-8")
WORKFLOW = (
    ROOT / ".github/workflows/qualify-published-windows-updates.yml"
).read_text(encoding="utf-8")


def test_manual_workflow_qualifies_public_installers_without_building_or_publishing():
    trigger = WORKFLOW.split("permissions:", 1)[0]
    assert "workflow_dispatch:" in trigger
    assert "push:" not in trigger
    assert "pull_request:" in trigger
    assert "windows-11-arm" in WORKFLOW
    assert "windows-2022" in WORKFLOW
    assert "actions/upload-artifact@" in WORKFLOW
    assert "npm ci" not in WORKFLOW
    assert "tauri build" not in WORKFLOW
    assert "cargo build" not in WORKFLOW
    assert "softprops/action-gh-release" not in WORKFLOW
    assert "gh release create" not in WORKFLOW


def test_architecture_mapping_uses_the_existing_public_dev11_and_dev12_assets():
    for value in (
        "connect-v0.2.0-dev.11-2a07",
        "RDT.Connect_0.2.0-dev.11.2A07_arm64-setup.exe",
        "0.2.0-dev.11.2A07",
        "2A07",
        "rdt-connect-v0.2.0-dev.12-2a08",
        "RDT.Connect_0.2.0-dev.12.2A08_arm64-setup.exe",
        "0.2.0-dev.12.2A08",
        "2A08",
        "connect-v0.2.0-dev.11-3a03",
        "RDT.Connect_0.2.0-dev.11.3A03_x64-setup.exe",
        "0.2.0-dev.11.3A03",
        "3A03",
        "rdt-connect-v0.2.0-dev.12-3a04",
        "RDT.Connect_0.2.0-dev.12.3A04_x64-setup.exe",
        "0.2.0-dev.12.3A04",
        "3A04",
    ):
        assert value in SCRIPT


def test_qualification_checks_live_feed_platform_asset_and_signature_sidecar():
    assert "raw.githubusercontent.com/$Repository/main/rdt_connect/updates/dev/windows/" in SCRIPT
    assert "windows-aarch64" in SCRIPT
    assert "windows-x86_64" in SCRIPT
    assert "feed.version" in SCRIPT
    assert "feed.platforms.PSObject.Properties" in SCRIPT
    assert "FromBase64String" in SCRIPT
    assert "signature_matches_release_sidecar" in SCRIPT
    assert "signature_asset_sha256_verified" in SCRIPT
    assert "Get-VerifiedReleaseAssetHash" in SCRIPT
    assert "LIVE_FEED_SIGNATURE_DOCUMENT_MISMATCH" in SCRIPT


def test_windows_verifies_raw_signature_asset_hash_before_decoding_and_comparing():
    hash_check = SCRIPT.index("$signatureHash = Get-VerifiedReleaseAssetHash")
    asset_decode = SCRIPT.index(
        "$publishedSignatureBytes = [Convert]::FromBase64String($signatureAssetText)"
    )
    document_compare = SCRIPT.index(
        "[Convert]::ToBase64String($publishedSignatureBytes)"
    )
    assert hash_check < asset_decode < document_compare
    assert "[Convert]::ToBase64String($sidecarBytes)" not in SCRIPT
    assert "PUBLISHED_SIGNATURE_SIDECAR_BASE64_INVALID" in SCRIPT
    assert "PUBLISHED_SIGNATURE_SIDECAR_EMPTY" in SCRIPT


def test_qualification_uses_the_real_installed_apps_update_controls():
    assert "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS" in SCRIPT
    assert "--remote-debugging-port=" in SCRIPT
    assert "#header-check-updates-button" in SCRIPT
    assert "#application-update-action-button" in SCRIPT
    assert "UPDATE_CHECK_CLICKED" in SCRIPT
    assert "UPDATE_INSTALL_CLICKED" in SCRIPT
    assert "Wait-AppUiState -ExpectedMarker $config.BaselineMarker" in SCRIPT
    assert "Wait-AppUiState -ExpectedMarker $config.TargetMarker" in SCRIPT


def test_qualification_waits_for_windows_updater_exit_then_relaunches_and_cleans_up():
    assert "baseline_process_exited" in SCRIPT
    assert "BASELINE_APP_DID_NOT_EXIT_AFTER_WINDOWS_UPDATER_INSTALL_REQUEST" in SCRIPT
    assert "INSTALLED_EXECUTABLE_WAS_NOT_REPLACED_BY_UPDATER" in SCRIPT
    assert "Start-AppIfNotRunning" in SCRIPT
    assert "PASS_PUBLISHED_DEV11_TO_DEV12_UPDATE" in SCRIPT
    assert "uninstall.exe" in SCRIPT
    assert "Remove-Item -LiteralPath $fullPath -Recurse -Force" in SCRIPT
    assert "cleanup_completed" in SCRIPT
    assert "Save-Evidence" in SCRIPT


def test_windows_baseline_and_final_versions_require_both_version_and_marker():
    assert "$baselineUi.version -notmatch [regex]::Escape($config.BaselineVersion) -or" in SCRIPT
    assert "$baselineUi.buildId -notmatch [regex]::Escape($config.BaselineMarker)" in SCRIPT
    assert "$finalUi.version -notmatch [regex]::Escape($config.TargetVersion) -or" in SCRIPT
    assert "$finalUi.buildId -notmatch [regex]::Escape($config.TargetMarker)" in SCRIPT


def test_windows_checksum_sidecar_accepts_only_known_pre_normalization_name():
    assert "$originalTauriName = [string]$Asset.name -replace '^RDT\\.Connect_', 'RDT Connect_'" in SCRIPT
    assert "$allowedDeclaredNames -ccontains $declaredName" in SCRIPT
    assert "RELEASE_SHA256_FILENAME_MISMATCH" in SCRIPT

# R99 WebView2 qualification hardening assertions
assert '$script:OldWebViewUserDataFolder' in SCRIPT
assert '"WEBVIEW2_USER_DATA_FOLDER"' in SCRIPT
assert 'Stop-AppProcessesForFreshWebView2Session' in SCRIPT
assert 'MULTIPLE_RDT_CONNECT_PAGE_TARGETS' in SCRIPT
assert 'NO_NONBLANK_PAGE_TARGET' in SCRIPT
assert 'WEBVIEW2_REMOTE_DEBUGGING_TARGET_NOT_FOUND:' in SCRIPT
assert 'last_error=$errorText' in SCRIPT
assert 'hasBuildId' in SCRIPT
assert 'https://learn.microsoft.com/en-us/microsoft-edge/webview2/' not in SCRIPT

# R99 WebView2 launch-order regression assertions
_launch = SCRIPT.index('Write-Host "Launching fresh installed Dev.11 process')
_steps = [
    SCRIPT.index("Stop-AppProcessesForFreshWebView2Session\n\n    $listener"),
    SCRIPT.index('$webViewUserData = Join-Path $installRoot', _launch - 2500),
    SCRIPT.index('"WEBVIEW2_USER_DATA_FOLDER",\n        $webViewUserData', _launch - 2500),
    SCRIPT.index('"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",', _launch - 2500),
    _launch,
    SCRIPT.index("    Start-AppIfNotRunning\n    Connect-Cdp", _launch),
    SCRIPT.index("Wait-AppUiState -ExpectedMarker $config.BaselineMarker", _launch),
]
assert _steps == sorted(_steps), "WebView2 debugging must be configured before the fresh baseline launch"
assert 'WEBVIEW2_USER_DATA_FOLDER' in SCRIPT
assert '$script:OldWebViewUserDataFolder' in SCRIPT
assert 'last_error=$errorText' in SCRIPT
assert 'targets=$lastTargetSummary' in SCRIPT
assert 'tauri\\.localhost' in SCRIPT
assert 'MULTIPLE_RDT_CONNECT_PAGE_TARGETS' in SCRIPT

# Preserve real qualification gates; diagnostics must not turn a failed
# baseline into an accepted update.
for required in (
    'Wait-AppUiState -ExpectedMarker $config.BaselineMarker',
    'Wait-AppUiState -ExpectedMarker $config.TargetMarker',
    'UPDATE_CHECK_CLICKED',
    'UPDATE_INSTALL_CLICKED',
    'INSTALLED_EXECUTABLE_WAS_NOT_REPLACED_BY_UPDATER',
    'BASELINE_APP_DID_NOT_EXIT_AFTER_WINDOWS_UPDATER_INSTALL_REQUEST',
    'FINAL_INSTALLED_VERSION_OR_MARKER_MISMATCH',
):
    assert required in SCRIPT, f"mandatory updater gate was removed: {required}"
