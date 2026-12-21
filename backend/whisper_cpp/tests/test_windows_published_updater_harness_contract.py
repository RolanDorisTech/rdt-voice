from __future__ import annotations

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rdt_connect/scripts/qualify-windows-published-updater.ps1"
SOURCE = SCRIPT.read_text(encoding="utf-8")


class WindowsPublishedUpdaterHarnessContractTests(unittest.TestCase):
    def test_webview2_profile_isolated_and_restored(self):
        self.assertIn(
            '$script:WebViewUserDataFolder = Join-Path $runnerTemp '
            '"rdt-published-update-webview2-$TargetArch-$runTag"',
            SOURCE,
        )
        self.assertIn('"WEBVIEW2_USER_DATA_FOLDER"', SOURCE)
        self.assertIn('$script:OldWebViewUserDataFolder', SOURCE)
        self.assertIn('$report.webview2.isolated_user_data_folder = $true', SOURCE)
        self.assertIn(
            "foreach ($ownedPath in @($installRoot, $downloadRoot, $script:WebViewUserDataFolder))",
            SOURCE,
        )

    def test_cdp_checks_every_page_for_the_expected_build_marker(self):
        start = SOURCE.index("function Wait-CdpTarget")
        end = SOURCE.index("function Connect-Cdp", start)
        function = SOURCE[start:end]
        self.assertIn("foreach ($target in $pages)", function)
        self.assertIn("$ExpectedMarker", function)
        self.assertIn("hasBuildIdElement", function)
        self.assertIn("expected_marker_visible", function)
        self.assertIn("OrdinalIgnoreCase", function)
        self.assertIn("originIsTauri", function)
        self.assertIn("titleMatchesApp", function)
        self.assertNotIn("Select-Object -First 1", function)
        self.assertNotIn("if ([bool]$probe.originIsTauri", function)
        self.assertIn("WEBVIEW2_EXPECTED_RDT_CONNECT_BUILD_TARGET_NOT_FOUND", function)

    def test_baseline_and_relaunch_target_selection_use_their_own_markers(self):
        self.assertIn(
            "Connect-Cdp -ExpectedMarker $config.BaselineMarker",
            SOURCE,
        )
        self.assertIn(
            "Connect-Cdp -ExpectedMarker $config.TargetMarker",
            SOURCE,
        )
        start = SOURCE.index("function Connect-Cdp")
        end = SOURCE.index("function Invoke-CdpCommand", start)
        function = SOURCE[start:end]
        self.assertIn("[string]$ExpectedMarker", function)
        self.assertIn("Wait-CdpTarget -ExpectedMarker $ExpectedMarker", function)

    def test_target_evidence_omits_full_urls_and_titles(self):
        start = SOURCE.index("function Get-SafeCdpTargetSummary")
        end = SOURCE.index("function Wait-CdpTarget", start)
        function = SOURCE[start:end]
        self.assertIn("DnsSafeHost", function)
        self.assertIn("title_matches_app", function)
        self.assertNotIn("url = [string]$Target.url", function)
        self.assertNotIn("title = [string]$Target.title", function)

    def test_cdp_read_has_a_timeout(self):
        self.assertIn("WEBVIEW2_CDP_RESPONSE_TIMEOUT", SOURCE)
        self.assertIn("$receiveTask.Wait([TimeSpan]::FromSeconds(15))", SOURCE)

    def test_ui_timeout_retains_exception_and_process_snapshot(self):
        start = SOURCE.index("function Wait-AppUiState")
        end = SOURCE.index("function Find-AppProcesses", start)
        function = SOURCE[start:end]
        self.assertIn("$lastError =", function)
        self.assertIn("$report.webview2.last_ui_error = $lastError", function)
        self.assertIn("selected_target=", function)
        self.assertIn("processes=", function)

    def test_process_tree_snapshot_omits_command_lines_and_paths(self):
        start = SOURCE.index("function Get-AppProcessSnapshot")
        end = SOURCE.index("function Start-AppIfNotRunning", start)
        function = SOURCE[start:end]
        self.assertIn("ParentProcessId", function)
        self.assertIn("parent_pid", function)
        self.assertNotIn(".CommandLine", function)
        self.assertNotIn("ExecutablePath", function)

    def test_app_process_is_restarted_with_debug_environment(self):
        start = SOURCE.index("function Start-AppIfNotRunning")
        end = SOURCE.index("\ntry {\n    New-Item -ItemType Directory -Path $downloadRoot", start)
        function = SOURCE[start:end]
        self.assertIn("Find-AppProcesses", function)
        self.assertIn("Stop-AppProcessTree -RootProcesses $existing", function)
        self.assertIn("Start-Process -FilePath $script:AppExe", function)
        self.assertIn("RDT_CONNECT_PROCESS_STARTUP_FAILED", function)

    def test_cdp_optional_response_fields_are_safe_under_strict_mode(self):
        helper_start = SOURCE.index("function Get-OptionalObjectProperty")
        helper_end = SOURCE.index("function Invoke-CdpCommand", helper_start)
        self.assertIn("$InputObject.PSObject.Properties[$Name]", SOURCE[helper_start:helper_end])

        cdp_start = SOURCE.index("function Invoke-CdpCommand")
        cdp_end = SOURCE.index("function Invoke-AppJavaScript", cdp_start)
        cdp = SOURCE[cdp_start:cdp_end]
        self.assertIn(
            'Get-OptionalObjectProperty -InputObject $message -Name "error"',
            cdp,
        )
        self.assertNotIn("$message.error", cdp)

        js_start = SOURCE.index("function Invoke-AppJavaScript")
        js_end = SOURCE.index("function Get-AppUiState", js_start)
        js = SOURCE[js_start:js_end]
        self.assertIn(
            'Get-OptionalObjectProperty -InputObject $reply -Name "exceptionDetails"',
            js,
        )
        self.assertNotIn("$reply.exceptionDetails", js)
        self.assertNotIn("$reply.result.value", js)

    def test_webview2_debug_argument_evidence_does_not_store_command_lines(self):
        start = SOURCE.index("function Get-WebView2DebugArgumentEvidence")
        end = SOURCE.index("function Get-AppProcessSnapshot", start)
        helper = SOURCE[start:end]
        self.assertIn("$_.CommandLine", helper)
        self.assertIn("remote_debugging_argument_present", helper)
        self.assertNotIn("command_line =", helper.lower())
        self.assertIn("debug_argument_evidence = @()", SOURCE)
        self.assertIn("webview2_arguments=$debugArgumentJson", SOURCE)

    def test_debug_launch_stops_only_the_owned_app_process_tree(self):
        start = SOURCE.index("function Stop-AppProcessTree")
        end = SOURCE.index("function Start-AppIfNotRunning", start)
        helper = SOURCE[start:end]
        self.assertIn("Get-CimInstance Win32_Process", helper)
        self.assertIn("ParentProcessId", helper)
        self.assertIn("$depthById", helper)
        self.assertIn("RDT_CONNECT_OWNED_PROCESS_TREE_DID_NOT_EXIT", helper)

    def test_cdp_runtime_evaluate_accepts_nested_and_direct_remote_objects(self):
        start = SOURCE.index("function Invoke-AppJavaScript")
        end = SOURCE.index("function Get-AppUiState", start)
        function = SOURCE[start:end]
        self.assertIn(
            'Get-OptionalObjectProperty -InputObject $reply -Name "result"',
            function,
        )
        self.assertIn(
            'Get-OptionalObjectProperty -InputObject $reply -Name "type"',
            function,
        )
        self.assertIn("$remoteObject = $reply", function)
        self.assertIn('$remoteObject.PSObject.Properties["value"]', function)
        self.assertIn("WEBVIEW2_CDP_EVALUATE_RESULT_MISSING", function)
        self.assertIn("WEBVIEW2_CDP_REMOTE_OBJECT_VALUE_MISSING", function)

    def test_webview2_debug_policy_is_machine_scoped_and_restored(self):
        set_start = SOURCE.index("function Set-WebViewDebugRegistryPolicy")
        set_end = SOURCE.index("function Restore-WebViewDebugRegistryPolicy", set_start)
        setter = SOURCE[set_start:set_end]

        self.assertIn("[Microsoft.Win32.Registry]::LocalMachine", setter)
        self.assertIn('$script:WebViewPolicyValueName = "*"', setter)
        self.assertIn("$script:WebViewPolicyOriginalValue", setter)
        self.assertIn("$script:WebViewPolicyOriginalKind", setter)
        self.assertIn("$script:WebViewPolicyValueChanged = $true", setter)
        self.assertNotIn("[Microsoft.Win32.Registry]::CurrentUser", setter)

        restore_start = SOURCE.index("function Restore-WebViewDebugRegistryPolicy")
        restore_end = SOURCE.index("function Get-WebView2DebugArgumentEvidence", restore_start)
        restore = SOURCE[restore_start:restore_end]

        self.assertIn("[Microsoft.Win32.Registry]::LocalMachine", restore)
        self.assertNotIn("[Microsoft.Win32.Registry]::CurrentUser", restore)
        self.assertIn("$key.SetValue(", restore)
        self.assertIn("$key.DeleteValue(", restore)
        self.assertIn("$registryRoot.DeleteSubKey(", restore)

        self.assertIn('$report.webview2.registry_policy_hive = "HKLM"', SOURCE)
        self.assertIn('$report.webview2.registry_policy_app_id = "*"', SOURCE)
        self.assertIn("Set-WebViewDebugRegistryPolicy -Arguments $debugArguments", SOURCE)
        self.assertIn("Restore-WebViewDebugRegistryPolicy", SOURCE)
        self.assertIn("--remote-allow-origins=http://localhost", SOURCE)
        self.assertNotIn("--remote-allow-origins=*", SOURCE)

    def test_cdp_array_values_are_preserved_and_normalized_explicitly(self):
        helper_start = SOURCE.index("function Get-OptionalObjectProperty")
        cdp_start = SOURCE.index("function Invoke-CdpCommand", helper_start)
        helper = SOURCE[helper_start:cdp_start]
        self.assertIn("return ,$value", helper)

        js_start = SOURCE.index("function Invoke-AppJavaScript")
        cdp = SOURCE[cdp_start:js_start]
        self.assertIn("return ,$result", cdp)

        ui_start = SOURCE.index("function Get-AppUiState", js_start)
        js = SOURCE[js_start:ui_start]
        self.assertIn("if ($reply -is [System.Array])", js)
        self.assertIn("WEBVIEW2_CDP_BYTE_ARRAY_UNEXPECTED", js)
        self.assertIn("WEBVIEW2_CDP_EVALUATE_RESPONSE_ARRAY", js)
        self.assertIn("WEBVIEW2_CDP_REMOTE_OBJECT_ARRAY_UNEXPECTED", js)
        self.assertIn("return ,$remoteValue", js)

    def test_websocket_async_completion_results_do_not_pollute_cdp_pipeline(self):
        wait_start = SOURCE.index("function Wait-CdpTarget")
        connect_start = SOURCE.index("function Connect-Cdp", wait_start)
        wait_function = SOURCE[wait_start:connect_start]
        self.assertIn(
            "$null = $connectTask.GetAwaiter().GetResult()",
            wait_function,
        )
        self.assertIn("$connectTask = $socket.ConnectAsync(", wait_function)
        self.assertNotIn(
            ").GetAwaiter().GetResult()\n\n                $script:CdpSocket",
            wait_function,
        )

        cdp_start = SOURCE.index("function Invoke-CdpCommand")
        js_start = SOURCE.index("function Invoke-AppJavaScript", cdp_start)
        cdp_function = SOURCE[cdp_start:js_start]

        self.assertIn(
            "$sendTask = $script:CdpSocket.SendAsync(",
            cdp_function,
        )
        self.assertIn(
            "$null = $sendTask.GetAwaiter().GetResult()",
            cdp_function,
        )
        self.assertIn("return ,$result", cdp_function)
        self.assertNotIn(
            ").GetAwaiter().GetResult()\n    while ($true)",
            cdp_function,
        )

    def test_baseline_version_and_architecture_marker_are_validated_separately(self):
        start = SOURCE.index(
            "    Connect-Cdp -ExpectedMarker $config.BaselineMarker"
        )
        end = SOURCE.index(
            '    Write-Host "Triggering the real in-app update check."',
            start,
        )
        block = SOURCE[start:end]

        self.assertIn(
            r"$baselineVersionCore = [string]$config.BaselineVersion -replace '\.[^.]+$', ''",
            block,
        )
        self.assertIn(
            "$observedBaselineVersion = [string]$baselineUi.version",
            block,
        )
        self.assertIn(
            "$observedBaselineMarker = [string]$baselineUi.buildId",
            block,
        )
        self.assertIn(
            "$report.baseline.installed_version = $observedBaselineVersion",
            block,
        )
        self.assertIn(
            "$report.baseline.installed_marker = $observedBaselineMarker",
            block,
        )
        self.assertIn(
            "[System.StringComparison]::OrdinalIgnoreCase",
            block,
        )
        self.assertIn("expected_version_core=$baselineVersionCore", block)
        self.assertIn("expected_marker=$($config.BaselineMarker)", block)
        self.assertIn(
            "BASELINE_APP_VERSION_OR_MARKER_MISMATCH",
            block,
        )

        # Never accept a marker without validating the stable version,
        # or a version without validating the architecture-specific marker.
        self.assertIn("if (-not $baselineVersionMatches -or -not $baselineMarkerMatches)", block)

    def test_updater_acceptance_gates_remain_mandatory(self):
        required = (
            "Wait-AppUiState -ExpectedMarker $config.BaselineMarker",
            "$report.update.discovered = $true",
            "$report.update.install_button_activated = $true",
            "$report.update.baseline_process_exited = $true",
            "$report.update.installed_executable_changed = $true",
            "Wait-AppUiState -ExpectedMarker $config.TargetMarker",
            '$report.update.tauri_signature_verification = "PASS:',
            '$report.outcome = "PASS_PUBLISHED_DEV11_TO_DEV12_UPDATE"',
        )
        for gate in required:
            with self.subTest(gate=gate):
                self.assertIn(gate, SOURCE)


if __name__ == "__main__":
    unittest.main()
