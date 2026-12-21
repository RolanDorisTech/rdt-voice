from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN = (ROOT / "rdt_connect/src/main.ts").read_text(encoding="utf-8")
RUST_POLICY = (
    ROOT / "rdt_connect/src-tauri/src/updater_version_policy.rs"
).read_text(encoding="utf-8")
TAURI_MAIN = (
    ROOT / "rdt_connect/src-tauri/src/main.rs"
).read_text(encoding="utf-8")
LINUX_WORKFLOW = (
    ROOT / ".github/workflows/linux-native-qualification.yml"
).read_text(encoding="utf-8")
WINDOWS_ARM64 = (
    ROOT / ".github/workflows/windows-arm64-installer.yml"
).read_text(encoding="utf-8")
WINDOWS_X64 = (
    ROOT / ".github/workflows/windows-x64-installer.yml"
).read_text(encoding="utf-8")


def section(source, start, end):
    first = source.index(start)
    last = source.index(end, first + len(start))
    return source[first:last]


def test_linux_updater_fails_closed_for_non_appimage_bundle_types():
    guard = section(
        MAIN,
        "function checkForApplicationUpdates(manual = false)",
        "function checkForApplicationUpdatesWithSupportedBundle",
    )
    assert 'if (!isTauri() || !isLinuxRuntime())' in guard
    assert 'bundleType === "appimage"' in guard
    assert "getBundleType()" in guard
    assert "Automatic updates are not supported for this Linux package." in guard
    assert "Could not identify the Linux bundle type; blocking updater fallback for safety." in guard
    assert "bundleType" in guard and ".catch(" in guard


def test_update_download_install_and_success_state_are_ordered():
    install = section(
        MAIN,
        "async function installAvailableApplicationUpdate(): Promise<void>",
        "function setApplicationUpdatePanelOpen",
    )
    operations = [
        "await update.download(",
        "await update.install({ restartAfterInstall: false })",
        "recordSuccessfulUpdateInstall(update.version)",
        "pendingTauriUpdate = null;",
        "updateInstalledAwaitingRelaunch = true;",
        'setApplicationUpdateStatus("restart-required")',
    ]
    positions = []
    cursor = 0
    for operation in operations:
        position = install.find(operation, cursor)
        assert position >= 0, (
            f"Missing or incorrectly ordered updater operation: {operation}"
        )
        positions.append(position)
        cursor = position + len(operation)

    assert positions == sorted(positions), (
        "Download, install, success recording, pending-state clearing, and "
        "restart-required state must occur in order."
    )
    assert "update.close()" in install
    assert 'setApplicationUpdateStatus("error")' in install
    assert 'setApplicationUpdateMessage("updater.installFailed"' in install


def test_successful_install_waits_for_explicit_relaunch():
    install = section(
        MAIN,
        "async function installAvailableApplicationUpdate(): Promise<void>",
        "function setApplicationUpdatePanelOpen",
    )
    assert "await update.install({ restartAfterInstall: false })" in install
    assert "if (updateInstalledAwaitingRelaunch)" in install
    assert "await relaunch()" in install

    relaunch_handler = section(
        MAIN,
        'listenNative("rdt-connect-update-relaunch-request"',
        'listenNative("rdt-connect-app-restart-request"',
    )
    assert "if (updateInstalledAwaitingRelaunch)" in relaunch_handler
    assert "installAvailableApplicationUpdate()" in relaunch_handler


def test_automatic_app_restart_installs_only_when_user_enabled_it():
    restart_handler = section(
        MAIN,
        'listenNative("rdt-connect-app-restart-request"',
        'const AUTO_CHECK_UPDATES_KEY',
    )
    assert "autoInstallUpdatesToggle.checked" in restart_handler
    assert "pendingTauriUpdate" in restart_handler
    assert "await installAvailableApplicationUpdate()" in restart_handler
    assert "await relaunch()" in restart_handler
    assert "if (!updateInstalledAwaitingRelaunch) return;" in restart_handler


def test_native_version_policy_rejects_downgrades_and_cross_platform_updates():
    assert "if candidate <= current" in RUST_POLICY
    assert "current_version.ends_with(&format!(\".{current_build_id}\"))" in RUST_POLICY
    assert "current_family == candidate_family" in RUST_POLICY
    assert "candidate_is_acceptable(" in TAURI_MAIN
    call_marker = "updater_version_policy::candidate_is_acceptable("
    call_start = TAURI_MAIN.find(call_marker)
    assert call_start >= 0, (
        "Tauri must register the native platform-isolation version comparator."
    )

    updater_call = TAURI_MAIN[call_start:call_start + 500]
    cursor = 0
    for argument in (
        "&current.to_string()",
        "BUILD_ID,",
        "&remote.version.to_string()",
    ):
        position = updater_call.find(argument, cursor)
        assert position >= 0, (
            "Tauri comparator arguments must pass current version, installed "
            f"BUILD_ID, and remote version in order; missing: {argument}"
        )
        cursor = position + len(argument)



def test_windows_arm64_and_x64_keep_native_installed_package_qualification():
    for architecture, workflow in (
        ("ARM64", WINDOWS_ARM64),
        ("X64", WINDOWS_X64),
    ):
        assert "qualify-windows-installed-package.ps1" in workflow
        assert f"-TargetArch {architecture}" in workflow
        assert "Verify signed Windows updater artifacts" in workflow
        assert "normalize_updater_checksum_sidecars.py" in workflow
        assert "rdt-windows-" + architecture.lower() + "-installed-qualification" in workflow


def test_linux_qualification_covers_appimage_signature_and_debian_install():
    assert "normalize_updater_asset_names.py" in LINUX_WORKFLOW
    assert "minisign -V -m \"$APPIMAGE\"" in LINUX_WORKFLOW
    assert "Launch signed Linux AppImage under Xvfb" in LINUX_WORKFLOW
    assert "Install Debian package in a clean native container" in LINUX_WORKFLOW
    assert "normalize_updater_checksum_sidecars.py" in LINUX_WORKFLOW
