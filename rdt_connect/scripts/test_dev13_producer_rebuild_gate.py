from dev13_producer_rebuild_gate import ALL_TARGETS, classify_paths


def test_rust_source_and_cargo_inputs_require_all_four_tauri_compiles():
    result = classify_paths(
        [
            "rdt_connect/src-tauri/src/main.rs",
            "rdt_connect/src-tauri/Cargo.toml",
            "rdt_connect/src-tauri/Cargo.lock",
        ]
    )
    assert result["tauri_native_compile_targets"] == sorted(ALL_TARGETS)


def test_embedded_voice_refreshes_all_four_packages_without_worker_rebuilds():
    result = classify_paths(
        [
            "rdt_connect/vendor/rdt-voice-embedded-source/index.html",
            "rdt_connect/vendor/rdt-voice-embedded-source/worker.js",
        ]
    )
    assert result["embedded_voice_resource_targets"] == sorted(ALL_TARGETS)
    assert result["native_worker_rebuild_targets"] == []
    assert result["tauri_native_compile_targets"] == []
    assert result["installer_package_refresh_targets"] == sorted(ALL_TARGETS)


def test_linux_hush_backend_change_is_limited_to_linux_backend_bundles():
    result = classify_paths(["backend/linux/server.py"])
    assert result["backend_bundle_targets"] == ["linux-arm64", "linux-x64"]
    assert result["installer_package_refresh_targets"] == [
        "linux-arm64",
        "linux-x64",
    ]


def test_windows_hush_backend_change_is_limited_to_windows_backend_bundles():
    result = classify_paths(["backend/windows/server.py"])
    assert result["backend_bundle_targets"] == [
        "windows-arm64",
        "windows-x64",
    ]


def test_frontend_lockfile_refresh_does_not_force_rust_recompile():
    result = classify_paths(["rdt_connect/package-lock.json"])
    assert result["frontend_build_targets"] == sorted(ALL_TARGETS)
    assert result["tauri_native_compile_targets"] == []
    assert result["installer_package_refresh_targets"] == sorted(ALL_TARGETS)


def test_updater_policy_rust_change_requires_target_native_compile():
    result = classify_paths(
        ["rdt_connect/src-tauri/src/updater_version_policy.rs"]
    )
    assert result["tauri_native_compile_targets"] == sorted(ALL_TARGETS)


def test_native_worker_source_change_is_separate_from_tauri_source():
    result = classify_paths(
        ["backend/whisper_cpp/worker/src/worker.cpp"]
    )
    assert result["native_worker_rebuild_targets"] == sorted(ALL_TARGETS)
    assert result["tauri_native_compile_targets"] == []


def test_linux_worker_build_script_requires_both_linux_worker_rebuilds():
    result = classify_paths([
        "backend/whisper_cpp/scripts/build-linux-worker.sh",
    ])
    assert result["native_worker_rebuild_targets"] == ["linux-arm64", "linux-x64"]
    assert result["backend_bundle_targets"] == ["linux-arm64", "linux-x64"]


def test_windows_arm64_worker_build_recipe_is_target_specific():
    result = classify_paths([
        ".github/scripts/build-windows-arm64-cuda-worker.ps1",
        ".github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1",
    ])
    assert result["native_worker_rebuild_targets"] == ["windows-arm64"]


def test_backend_bundle_metadata_helper_refreshes_bundles_without_worker_recompile():
    result = classify_paths([
        "rdt_connect/scripts/native_backend_bundle_artifact.py",
    ])
    assert result["backend_bundle_targets"] == sorted(ALL_TARGETS)
    assert result["native_worker_rebuild_targets"] == []


def test_unrelated_audit_test_does_not_trigger_any_target_build():
    result = classify_paths(
        [
            "rdt_connect/scripts/test_dev13_rebuild_scope.py",
            "rdt_connect/scripts/audit_native_bundle.py",
        ]
    )
    assert all(not targets for targets in result.values())


def test_combined_hush_voice_and_rust_changes_separate_all_component_scopes():
    result = classify_paths(
        [
            "backend/windows/server.py",
            "backend/linux/server.py",
            "rdt_connect/vendor/rdt-voice-embedded-source/index.html",
            "rdt_connect/src-tauri/src/main.rs",
        ]
    )
    assert result["backend_bundle_targets"] == sorted(ALL_TARGETS)
    assert result["embedded_voice_resource_targets"] == sorted(ALL_TARGETS)
    assert result["native_worker_rebuild_targets"] == []
    assert result["tauri_native_compile_targets"] == sorted(ALL_TARGETS)
    assert result["installer_package_refresh_targets"] == sorted(ALL_TARGETS)


def test_actions_lock_uses_shared_dev13_recipe_scope():
    from dev13_rebuild_scope import classify_paths as classify_scope

    paths = [".github/workflows/actions.lock"]
    gate_result = classify_paths(paths)
    scope_result = classify_scope(paths)

    assert gate_result["native_worker_rebuild_targets"] == ["windows-arm64"]
    assert gate_result["native_worker_rebuild_targets"] == (
        scope_result["native_worker_component_targets"]
    )
    assert set(gate_result["installer_package_refresh_targets"]) == set(ALL_TARGETS)
    assert set(gate_result["installer_package_refresh_targets"]) == set(
        scope_result["installer_repackage_targets"]
    )
