from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import dev13_rebuild_scope as scope  # noqa: E402


class Dev13RebuildScopeTests(unittest.TestCase):
    def test_linux_hush_backend_change_rebuilds_both_linux_backend_bundles_only(self):
        plan = scope.classify_paths({"backend/linux/server.py"})
        self.assertEqual(
            plan["backend_bundle_targets"],
            ["linux-arm64", "linux-x64"],
        )
        self.assertEqual(plan["native_worker_component_targets"], [])
        self.assertEqual(plan["embedded_voice_resource_targets"], [])
        self.assertFalse(plan["requires_native_worker_recompile"])

    def test_windows_hush_backend_change_rebuilds_both_windows_backend_bundles_only(self):
        plan = scope.classify_paths({"backend/windows/server.py"})
        self.assertEqual(
            plan["backend_bundle_targets"],
            ["windows-arm64", "windows-x64"],
        )
        self.assertEqual(plan["native_worker_component_targets"], [])
        self.assertEqual(plan["embedded_voice_resource_targets"], [])
        self.assertFalse(plan["requires_native_worker_recompile"])

    def test_embedded_voice_change_requires_all_four_resource_packages_not_worker_rebuilds(self):
        plan = scope.classify_paths({
            "rdt_connect/vendor/rdt-voice-r82-alpha/worker.js",
            "rdt_connect/src-tauri/resources/rdt_voice_web_manifest.json",
            "rdt_connect/scripts/generate-embedded-rdt-voice.py",
        })
        self.assertEqual(plan["embedded_voice_resource_targets"], list(scope.ALL_TARGETS))
        self.assertEqual(plan["installer_repackage_targets"], list(scope.ALL_TARGETS))
        self.assertEqual(plan["backend_bundle_targets"], [])
        self.assertEqual(plan["native_worker_component_targets"], [])
        self.assertEqual(plan["tauri_native_compile_targets"], [])
        self.assertTrue(plan["requires_embedded_voice_regeneration"])
        self.assertFalse(plan["requires_native_worker_recompile"])
        self.assertFalse(plan["requires_tauri_native_compile"])

    def test_combined_hush_and_embedded_voice_changes_do_not_rebuild_cuda_workers(self):
        plan = scope.classify_paths({
            "backend/linux/server.py",
            "backend/windows/server.py",
            "rdt_connect/vendor/rdt-voice-r82-alpha/index.html",
        })
        self.assertEqual(plan["backend_bundle_targets"], list(scope.ALL_TARGETS))
        self.assertEqual(plan["embedded_voice_resource_targets"], list(scope.ALL_TARGETS))
        self.assertEqual(plan["installer_repackage_targets"], list(scope.ALL_TARGETS))
        self.assertEqual(plan["native_worker_component_targets"], [])
        self.assertFalse(plan["requires_native_worker_recompile"])

    def test_native_worker_source_change_marks_all_four_worker_targets(self):
        plan = scope.classify_paths({
            "backend/whisper_cpp/worker/CMakeLists.txt",
        })
        self.assertEqual(
            plan["native_worker_component_targets"],
            list(scope.ALL_TARGETS),
        )
        self.assertTrue(plan["requires_native_worker_recompile"])

    def test_linux_worker_build_script_requires_both_linux_worker_rebuilds(self):
        plan = scope.classify_paths({
            "backend/whisper_cpp/scripts/build-linux-worker.sh",
        })
        self.assertEqual(
            plan["native_worker_component_targets"],
            ["linux-arm64", "linux-x64"],
        )
        self.assertEqual(
            plan["backend_bundle_targets"],
            ["linux-arm64", "linux-x64"],
        )
        self.assertTrue(plan["requires_native_worker_recompile"])

    def test_windows_arm64_worker_recipe_is_target_specific(self):
        plan = scope.classify_paths({
            ".github/scripts/build-windows-arm64-cuda-worker.ps1",
            ".github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1",
        })
        self.assertEqual(
            plan["native_worker_component_targets"],
            ["windows-arm64"],
        )
        self.assertEqual(
            plan["backend_bundle_targets"],
            ["windows-arm64"],
        )

    def test_bundle_helper_change_requires_new_bundle_manifests_not_worker_compile(self):
        plan = scope.classify_paths({
            "rdt_connect/scripts/native_backend_bundle_artifact.py",
        })
        self.assertEqual(
            plan["backend_bundle_targets"],
            list(scope.ALL_TARGETS),
        )
        self.assertEqual(plan["native_worker_component_targets"], [])
        self.assertFalse(plan["requires_native_worker_recompile"])

    def test_linux_requirements_change_refreshes_only_linux_backend_bundles(self):
        plan = scope.classify_paths({"backend/linux/requirements-linux.txt"})
        self.assertEqual(
            plan["backend_bundle_targets"],
            ["linux-arm64", "linux-x64"],
        )
        self.assertEqual(plan["native_worker_component_targets"], [])

    def test_tauri_rust_change_is_distinct_from_resource_only_change(self):
        plan = scope.classify_paths({
            "rdt_connect/src-tauri/src/main.rs",
        })
        self.assertEqual(plan["tauri_native_compile_targets"], list(scope.ALL_TARGETS))
        self.assertFalse(plan["requires_embedded_voice_regeneration"])
        self.assertFalse(plan["requires_native_worker_recompile"])

    def test_unrelated_contract_test_change_does_not_trigger_a_build(self):
        plan = scope.classify_paths({
            "rdt_connect/scripts/test_dev13_rebuild_scope.py",
        })
        self.assertEqual(plan["installer_repackage_targets"], [])
        self.assertEqual(plan["backend_bundle_targets"], [])
        self.assertEqual(plan["native_worker_component_targets"], [])



def test_actual_embedded_voice_vendor_directory_is_detected():
    import ast
    from pathlib import Path

    planner_path = Path(__file__).with_name("dev13_rebuild_scope.py")
    tree = ast.parse(planner_path.read_text(encoding="utf-8"))
    prefixes = None

    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(
                isinstance(target, ast.Name) and target.id == "VOICE_PREFIXES"
                for target in node.targets
            ):
                prefixes = ast.literal_eval(node.value)
                break
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "VOICE_PREFIXES":
                prefixes = ast.literal_eval(node.value)
                break

    assert prefixes, "VOICE_PREFIXES must be a non-empty literal collection"
    candidate = (
        "rdt_connect/vendor/rdt-voice-embedded-source/index.html"
    )
    assert any(
        candidate.startswith(str(prefix)) for prefix in prefixes
    ), f"Actual embedded Voice path is not covered: {candidate}"

if __name__ == "__main__":
    unittest.main(verbosity=2)

def test_artifact_provenance_recovers_missing_producer_head_sha():
    import runpy
    from pathlib import Path

    planner = Path(__file__).with_name("dev13_rebuild_scope.py")
    resolve = runpy.run_path(str(planner))["resolve_producer_sha"]
    expected = "189c72c0cf225197db3538935df041017607d031"

    assert resolve(
        {},
        [
            {"id": "17237791032", "workflow_run_head_sha": expected},
            {"id": "17236294080", "workflow_run_head_sha": expected},
        ],
    ) == expected

def test_artifact_provenance_rejects_conflicting_producer_shas():
    import runpy
    from pathlib import Path

    planner = Path(__file__).with_name("dev13_rebuild_scope.py")
    resolve = runpy.run_path(str(planner))["resolve_producer_sha"]

    assert resolve(
        {},
        [
            {
                "workflow_run_head_sha":
                    "189c72c0cf225197db3538935df041017607d031"
            },
            {
                "workflow_run_head_sha":
                    "b4ec36d848afb30fb3628a0cf3dbe3be2b4c59ea"
            },
        ],
    ) is None

    assert resolve(
        {"head_sha": "189c72c0cf225197db3538935df041017607d031"},
        [
            {
                "workflow_run_head_sha":
                    "b4ec36d848afb30fb3628a0cf3dbe3be2b4c59ea"
            }
        ],
    ) is None


def test_actions_lock_change_rebuilds_only_windows_arm64_worker():
    import dev13_rebuild_scope as scope

    result = scope.classify_paths({".github/workflows/actions.lock"})

    assert set(result["native_worker_component_targets"]) == {"windows-arm64"}
    assert result["matched_paths"]["native_worker_build_recipe"] == [
        ".github/workflows/actions.lock"
    ]
    # Worker recompilation and installer/bundle repackaging are separate scopes.
    assert set(result["installer_repackage_targets"]) == set(scope.ALL_TARGETS)
