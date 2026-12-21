from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = ROOT / ".github" / "workflows"

def read_yaml(name):
    return yaml.load((WORKFLOWS / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)

def steps(doc, job):
    return doc["jobs"][job]["steps"]

def step_by_id(items, wanted):
    found = [item for item in items if item.get("id") == wanted]
    if len(found) != 1:
        raise AssertionError(f"expected one step id={wanted}; found {len(found)}")
    return found[0]

class NativeReuseOnlyCachePreflightContractTests(unittest.TestCase):
    def test_coordinator_defaults_to_reuse_and_propagates_manual_override(self):
        coordinator = read_yaml("windows-linux-native-qualification.yml")
        self.assertEqual(coordinator["on"]["workflow_dispatch"]["inputs"]["reuse_only"]["default"], "true")
        expression = "${{ github.event_name != 'workflow_dispatch' || inputs.reuse_only }}"
        for job in ("linux-native", "windows-x64", "windows-arm64"):
            self.assertEqual(coordinator["jobs"][job]["with"]["reuse_only"], expression)

    def test_platform_defaults_and_arm64_cuda_remains_opt_in(self):
        for filename in ("windows-arm64-installer.yml", "windows-x64-installer.yml", "linux-native-qualification.yml"):
            doc = read_yaml(filename)
            for event in ("workflow_call", "workflow_dispatch"):
                self.assertEqual(doc["on"][event]["inputs"]["reuse_only"]["default"], "true")
        arm64 = read_yaml("windows-arm64-installer.yml")
        self.assertEqual(arm64["on"]["workflow_call"]["inputs"]["allow_arm64_cuda_worker_build"]["default"], "false")

    def test_arm64_cache_only_retry_requires_verified_exact_component_cache_hits(self):
        arm64 = read_yaml("windows-arm64-installer.yml")
        for event in ("workflow_call", "workflow_dispatch"):
            cache_only = arm64["on"][event]["inputs"]["require_worker_component_cache_hits"]
            self.assertEqual(cache_only["default"], "false")
            self.assertEqual(cache_only["type"], "boolean")

        items = steps(arm64, "package")
        for component in ("cpu", "dotprod", "vulkan"):
            restore = step_by_id(items, f"worker_arm64_{component}_cache_restore")
            verify = step_by_id(items, f"worker_arm64_{component}_cache_verify")
            build = step_by_id(items, f"worker_arm64_{component}_build")
            self.assertIn("outputs.cache-hit == 'true'", verify["if"])
            self.assertIn("require_worker_component_cache_hits != true", build["if"])
            self.assertEqual(restore["uses"], "actions/cache/restore@v6.1.0")

        readiness = step_by_id(items, "worker_readiness")["run"]
        self.assertIn("$requireComponentCacheHits", readiness)
        self.assertIn("Required exact reusable Windows ARM64 worker cache hit missing:", readiness)
        self.assertIn("CacheRestore=", readiness)
        self.assertIn("CacheHit=", readiness)

    def test_feature_branch_pushes_do_not_duplicate_pr_contract_runs(self):
        for filename in ("platform-contracts.yml", "verify-actions-lock.yml"):
            self.assertEqual(read_yaml(filename)["on"]["push"]["branches"], ["main"])

    def test_prerequisite_workflows_share_fifo_non_cancelling_group(self):
        expected_group = "rdt-pr-prerequisite-validation-${{ github.ref }}"
        for filename in ("platform-contracts.yml", "native-ggml-cpu-smoke.yml"):
            concurrency = read_yaml(filename)["concurrency"]
            self.assertEqual(concurrency["group"], expected_group)
            self.assertEqual(concurrency["queue"], "max")
            self.assertEqual(concurrency["cancel-in-progress"], "false")

    def test_windows_cache_verification_precedes_readiness_without_component_builds(self):
        for filename, build_ids in (
            ("windows-x64-installer.yml", ("worker_x64_cpu_build", "worker_x64_cuda_build", "worker_x64_vulkan_build")),
            ("windows-arm64-installer.yml", ("worker_arm64_cpu_build", "worker_arm64_dotprod_build", "worker_arm64_vulkan_build")),
        ):
            items = steps(read_yaml(filename), "package")
            for step_id in build_ids:
                self.assertIn("inputs.reuse_only != true", step_by_id(items, step_id)["if"])
            self.assertIn("inputs.reuse_only != true", step_by_id(items, "native_build_checkpoint_key")["if"])
            verify_indices = [i for i, item in enumerate(items) if str(item.get("id", "")).endswith("_stage_verify")]
            readiness = next(i for i, item in enumerate(items) if item.get("id") == "worker_readiness")
            backend_build = next(i for i, item in enumerate(items) if item.get("id") == "backend-bundle-build")
            self.assertTrue(verify_indices)
            self.assertGreater(readiness, max(verify_indices))
            self.assertGreater(backend_build, readiness)

    def test_windows_package_toolchains_and_source_fetch_keep_cache_only_gates(self):
        cases = (
            ("windows-x64-installer.yml", (
                ("Install pinned Windows x64 Vulkan SDK", True),
                ("Install CUDA 13.5 toolkit (no NVIDIA driver)", False),
                ("Fetch exact pinned whisper.cpp for Windows x64 backend bundle (cache miss only)", True),
            )),
            ("windows-arm64-installer.yml", (
                ("Install pinned Windows ARM64 Vulkan SDK", True),
                ("Fetch exact pinned whisper.cpp for Windows ARM64 backend bundle (cache miss only)", True),
            )),
        )
        for filename, named_steps in cases:
            items = steps(read_yaml(filename), "package")
            for name, reuse_only_guard in named_steps:
                found = [item for item in items if item.get("name") == name]
                self.assertEqual(len(found), 1, name)
                condition = found[0].get("if", "")
                self.assertTrue(condition, name)
                if name == "Install CUDA 13.5 toolkit (no NVIDIA driver)":
                    self.assertIn("steps.backend-bundle-stage.outcome != 'success'", condition, name)
                if reuse_only_guard:
                    self.assertIn("inputs.reuse_only != true", condition, name)
                else:
                    self.assertNotIn("inputs.reuse_only != true", condition, name)
    def test_linux_checks_all_components_before_aggregate_failure(self):
        items = steps(read_yaml("linux-native-qualification.yml"), "linux-native-qualification")
        ready_ids = ("cache-linux-cpu-ready", "cache-linux-cuda-ready", "cache-linux-vulkan-ready", "cache-linux-dotprod-ready")
        ready_indices = []
        for step_id in ready_ids:
            item = step_by_id(items, step_id)
            self.assertEqual(item.get("continue-on-error"), "true")
            self.assertEqual(item["env"]["RDT_LINUX_REUSE_ONLY"], "${{ inputs.reuse_only }}")
            ready_indices.append(items.index(item))
        gate_index = next(i for i, item in enumerate(items) if item.get("id") == "reuse-only-component-cache-readiness")
        bundle_index = next(i for i, item in enumerate(items) if item.get("id") == "backend-bundle-create-build")
        self.assertGreater(gate_index, max(ready_indices))
        self.assertLess(gate_index, bundle_index)

    def test_linux_toolchains_are_bundle_miss_gated_and_checkpoints_skip_for_reuse(self):
        items = steps(read_yaml("linux-native-qualification.yml"), "linux-native-qualification")
        for name in ("Install CUDA 13.5 toolkit (no NVIDIA driver)", "Install Linux Vulkan build dependencies"):
            item = next(step for step in items if step.get("name") == name)
            self.assertIn("steps.backend-bundle-stage.outcome != 'success'", item["if"], name)
        for step_id in ("linux-cpu-build-tree-key", "linux-cuda-build-tree-key", "linux-vulkan-build-tree-key", "linux-dotprod-build-tree-key"):
            self.assertIn("inputs.reuse_only != true", step_by_id(items, step_id)["if"])

    def test_linux_wrapper_fails_before_checkpoint_or_cache_replacement_on_miss(self):
        helper = (ROOT / ".github" / "scripts" / "prepare-linux-worker-component.sh").read_text()
        guard = 'if [[ "${RDT_LINUX_REUSE_ONLY:-false}" == "true" ]]; then'
        self.assertEqual(helper.count(guard), 1)
        self.assertLess(helper.index(guard), helper.index("RDT_LINUX_BUILD_TREE_KEY_OUTCOME"))
        self.assertLess(helper.index(guard), helper.index('rm -rf -- "$CACHE_DIR"'))

if __name__ == "__main__":
    unittest.main()
