from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[3]


class WindowsWorkerComponentWorkflowCacheContractTests(unittest.TestCase):
    def load_workflow(self, filename):
        path = ROOT / ".github" / "workflows" / filename
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        return document["jobs"]["package"]["steps"]

    def test_package_job_step_ids_are_unique(self):
        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            steps = self.load_workflow(filename)
            ids = [step.get("id") for step in steps if step.get("id")]
            duplicates = sorted({step_id for step_id in ids if ids.count(step_id) > 1})
            self.assertEqual(
                [],
                duplicates,
                f"{filename} contains duplicate package step IDs: {duplicates}",
            )

    def test_x64_workers_have_independent_verified_cache_lifecycles(self):
        steps = self.load_workflow("windows-x64-installer.yml")
        by_id = {step.get("id"): step for step in steps if step.get("id")}
        for component, worker in (
            ("cpu", "rdt_whisper_worker.exe"),
            ("cuda", "rdt_whisper_worker_cuda.exe"),
            ("vulkan", "rdt_whisper_worker_vulkan.exe"),
        ):
            prefix = f"worker_x64_{component}"
            for suffix in (
                "inputs", "cache_restore", "cache_verify", "build",
                "create", "publish_verify", "promote", "cache_save", "stage",
            ):
                self.assertIn(f"{prefix}_{suffix}", by_id)
            self.assertEqual(
                by_id[f"{prefix}_cache_restore"]["uses"],
                "actions/cache/restore@v6.1.0",
            )
            self.assertEqual(
                by_id[f"{prefix}_cache_save"]["uses"],
                "actions/cache/save@v6.1.0",
            )
            self.assertIn(component, by_id[f"{prefix}_cache_restore"]["with"]["path"])
            self.assertIn("worker_key", by_id[f"{prefix}_cache_restore"]["with"]["key"])
            self.assertIn("worker_restore_prefix", by_id[f"{prefix}_cache_restore"]["with"]["restore-keys"])
            self.assertIn("--component " + component, by_id[f"{prefix}_inputs"]["run"])
            self.assertIn("-WorkerOnly", by_id[f"{prefix}_build"]["run"])
            self.assertIn("-WorkerVariant '" + component + "'", by_id[f"{prefix}_build"]["run"])
            self.assertIn(worker, by_id[f"{prefix}_build"]["run"])
            self.assertIn("!cancelled()", by_id[f"{prefix}_build"]["if"])

    def test_arm64_workers_have_independent_verified_cache_lifecycles(self):
        steps = self.load_workflow("windows-arm64-installer.yml")
        by_id = {step.get("id"): step for step in steps if step.get("id")}
        for component, worker in (
            ("cpu", "rdt_whisper_worker.exe"),
            ("dotprod", "rdt_whisper_worker_dotprod.exe"),
            ("vulkan", "rdt_whisper_worker_vulkan.exe"),
        ):
            prefix = f"worker_arm64_{component}"
            for suffix in (
                "inputs", "cache_restore", "cache_verify", "build",
                "create", "publish_verify", "promote", "cache_save", "stage",
            ):
                self.assertIn(f"{prefix}_{suffix}", by_id)
            self.assertEqual(
                by_id[f"{prefix}_cache_restore"]["uses"],
                "actions/cache/restore@v6.1.0",
            )
            self.assertEqual(
                by_id[f"{prefix}_cache_save"]["uses"],
                "actions/cache/save@v6.1.0",
            )
            self.assertIn("-WorkerOnly", by_id[f"{prefix}_build"]["run"])
            self.assertIn("-WorkerVariant '" + component + "'", by_id[f"{prefix}_build"]["run"])
            self.assertIn(worker, by_id[f"{prefix}_build"]["run"])

    def test_final_packaging_uses_only_verified_staged_worker_components(self):
        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            steps = self.load_workflow(filename)
            by_id = {step.get("id"): step for step in steps if step.get("id")}
            self.assertIn("worker_readiness", by_id)
            self.assertIn("PrebuiltWorkerComponentsDirectory", by_id["backend-bundle-build"]["run"])
            self.assertIn("rdt-prebuilt-worker-components", by_id["backend-bundle-build"]["run"])
            readiness_index = next(i for i, s in enumerate(steps) if s.get("id") == "worker_readiness")
            build_index = next(i for i, s in enumerate(steps) if s.get("id") == "backend-bundle-build")
            self.assertLess(readiness_index, build_index)

    def test_independent_component_builds_are_checkpointed_after_attempts(self):
        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            steps = self.load_workflow(filename)
            by_id = {step.get("id"): step for step in steps if step.get("id")}
            stamp = by_id["native_build_checkpoint_stamp"]
            save = by_id["native_build_checkpoint_save"]
            self.assertIn("always()", stamp["if"])
            self.assertIn("outcome != 'skipped'", stamp["if"])
            self.assertEqual(save["uses"], "actions/cache/save@v6.1.0")
            self.assertIn("native_build_checkpoint_stamp.outputs.saved", save["if"])
            self.assertTrue(stamp.get("continue-on-error", False))
            self.assertTrue(save.get("continue-on-error", False))

    def test_arm64_cuda_remains_a_separately_verified_cross_build(self):
        steps = self.load_workflow("windows-arm64-installer.yml")
        names = [step.get("name", "") for step in steps]
        self.assertIn("Download verified ARM64 CUDA worker artifact", names)
        by_id = {step.get("id"): step for step in steps if step.get("id")}
        final_build = by_id["backend-bundle-build"]["run"]
        self.assertIn("-PrebuiltCudaWorker $env:RDT_PREBUILT_CUDA_WORKER", final_build)
        self.assertIn("-PrebuiltCudaWorkerManifest $env:RDT_PREBUILT_CUDA_WORKER_MANIFEST", final_build)

    def test_failed_component_builds_do_not_prevent_other_component_attempts(self):
        for filename, components in (
            ("windows-x64-installer.yml", ("cpu", "cuda", "vulkan")),
            ("windows-arm64-installer.yml", ("cpu", "dotprod", "vulkan")),
        ):
            steps = self.load_workflow(filename)
            by_id = {step.get("id"): step for step in steps if step.get("id")}
            for component in components:
                step = by_id[f"worker_{filename.split('-')[1]}_{component}_build"]
                self.assertTrue(step.get("continue-on-error", False))
                self.assertIn("!cancelled()", step["if"])

    def test_no_invalid_step_level_timeout_minutes_was_added(self):
        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            for step in self.load_workflow(filename):
                self.assertNotIn("timeout-minutes", step)

    def test_checkpoint_stamp_github_expressions_are_closed(self):
        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            steps = self.load_workflow(filename)
            by_name = {step.get("name"): step for step in steps}
            architecture = "x64" if "x64" in filename else "ARM64"
            name = (
                f"Preserve Windows {architecture} CMake build progress "
                "after independent component attempts"
            )
            condition = by_name[name]["if"]
            self.assertTrue(condition.startswith("${{"))
            self.assertTrue(condition.endswith("}}"), f"{filename}: {condition}")
            self.assertEqual(condition.count("${{"), 1)
            self.assertNotIn("}}}", condition)

    def test_component_cache_restore_and_save_use_distinct_keys_and_same_path(self):
        for filename, architecture, components in (
            ("windows-x64-installer.yml", "x64", ("cpu", "cuda", "vulkan")),
            ("windows-arm64-installer.yml", "arm64", ("cpu", "dotprod", "vulkan")),
        ):
            by_id = {
                step.get("id"): step
                for step in self.load_workflow(filename)
                if step.get("id")
            }
            for component in components:
                prefix = f"worker_{architecture}_{component}"
                restore = by_id[f"{prefix}_cache_restore"]
                save = by_id[f"{prefix}_cache_save"]
                recovery = by_id[f"{prefix}_cache_save_recovery"]
                self.assertEqual(restore["with"]["path"], save["with"]["path"])
                self.assertEqual(restore["with"]["path"], recovery["with"]["path"])
                self.assertIn("worker_key", restore["with"]["key"])
                self.assertIn("worker_restore_prefix", restore["with"]["restore-keys"])
                self.assertEqual(restore["with"]["key"], save["with"]["key"])
                self.assertTrue(recovery["with"]["key"].endswith("-recovery-${{ github.run_id }}-${{ github.run_attempt }}"))
                self.assertNotEqual(save["with"]["key"], recovery["with"]["key"])

    def test_component_lifecycles_include_recovery_and_final_stage_verification(self):
        for filename, architecture, components in (
            ("windows-x64-installer.yml", "x64", ("cpu", "cuda", "vulkan")),
            ("windows-arm64-installer.yml", "arm64", ("cpu", "dotprod", "vulkan")),
        ):
            steps = self.load_workflow(filename)
            indexes = {step.get("id"): i for i, step in enumerate(steps) if step.get("id")}
            by_id = {step.get("id"): step for step in steps if step.get("id")}
            for component in components:
                prefix = f"worker_{architecture}_{component}"
                ordered = [
                    f"{prefix}_inputs",
                    f"{prefix}_cache_restore",
                    f"{prefix}_cache_verify",
                    f"{prefix}_build",
                    f"{prefix}_create",
                    f"{prefix}_publish_verify",
                    f"{prefix}_promote",
                    f"{prefix}_cache_save",
                    f"{prefix}_cache_save_recovery",
                    f"{prefix}_stage",
                    f"{prefix}_stage_verify",
                    f"{prefix}_artifact_fallback",
                ]
                positions = [indexes[item] for item in ordered]
                self.assertEqual(positions, sorted(positions), f"{filename}: {component}")
                self.assertIn("cache_verify.outcome != 'success'", by_id[f"{prefix}_build"]["if"])
                self.assertIn("publish_verify.outcome == 'success'", by_id[f"{prefix}_promote"]["if"])
                self.assertIn("promote.outcome == 'success'", by_id[f"{prefix}_cache_save"]["if"])
                self.assertIn("cache_save.outcome != 'success'", by_id[f"{prefix}_cache_save_recovery"]["if"])
                self.assertIn("--cache-dir $stage", by_id[f"{prefix}_stage_verify"]["run"])
                self.assertIn("--expected-repository $env:GITHUB_REPOSITORY", by_id[f"{prefix}_stage_verify"]["run"])
                self.assertIn("--expected-ref $env:GITHUB_REF", by_id[f"{prefix}_stage_verify"]["run"])
                self.assertIn("stage_verify.outcome == 'success'", by_id[f"{prefix}_artifact_fallback"]["if"])
                self.assertEqual(by_id[f"{prefix}_artifact_fallback"]["uses"], "actions/upload-artifact@v7.0.2")

    def test_every_referenced_package_step_id_exists(self):
        import re

        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            steps = self.load_workflow(filename)
            defined = {step.get("id") for step in steps if step.get("id")}
            serialized = repr(steps)
            referenced = set(re.findall(r"steps\.([A-Za-z0-9_-]+)", serialized))
            missing = sorted(referenced - defined)
            self.assertEqual([], missing, f"{filename} references undefined steps: {missing}")

    def test_worker_cache_restore_and_recovery_saves_are_component_scoped(self):
        for filename, architecture, components in (
            ("windows-x64-installer.yml", "x64", ("cpu", "cuda", "vulkan")),
            ("windows-arm64-installer.yml", "arm64", ("cpu", "dotprod", "vulkan")),
        ):
            by_id = {
                step.get("id"): step
                for step in self.load_workflow(filename)
                if step.get("id")
            }
            for component in components:
                prefix = f"worker_{architecture}_{component}"
                restore = by_id[f"{prefix}_cache_restore"]
                save = by_id[f"{prefix}_cache_save"]
                recovery = by_id[f"{prefix}_cache_save_recovery"]
                self.assertIn(f"/{architecture}/{component}", restore["with"]["path"])
                self.assertEqual(restore["with"]["path"], save["with"]["path"])
                self.assertEqual(restore["with"]["path"], recovery["with"]["path"])
                self.assertEqual("actions/cache/restore@v6.1.0", restore["uses"])
                self.assertEqual("actions/cache/save@v6.1.0", save["uses"])
                self.assertEqual("actions/cache/save@v6.1.0", recovery["uses"])

    def test_cmake_checkpoint_paths_match_actual_worker_build_directories(self):
        builder = (ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1").read_text(encoding="utf-8")
        self.assertIn(
            '$dir = Join-Path $workerBuildBase "rdt-$TargetArch-worker-$Variant"',
            builder,
        )
        targets = (
            ("windows-x64-installer.yml", "x64", "cpu,cuda,vulkan",
             ("rdt-x64-worker-cpu", "rdt-x64-worker-cuda", "rdt-x64-worker-vulkan")),
            ("windows-arm64-installer.yml", "ARM64", "cpu,arm-dotprod,vulkan",
             ("rdt-ARM64-worker-cpu", "rdt-ARM64-worker-arm-dotprod", "rdt-ARM64-worker-vulkan")),
        )
        for filename, architecture, components, expected_dirs in targets:
            steps = self.load_workflow(filename)
            by_id = {step.get("id"): step for step in steps if step.get("id")}
            restore = by_id["native_build_checkpoint_restore"]
            save = by_id["native_build_checkpoint_save"]
            paths = restore["with"]["path"].splitlines()
            normalized = tuple(item.strip().split("/")[-1] for item in paths if item.strip())
            for expected in expected_dirs:
                self.assertIn(expected, normalized, f"{filename}: missing checkpoint path {expected}")
            self.assertIn("rdt-windows-" + architecture.lower() + "-cmake-checkpoint.json", normalized)
            self.assertEqual(restore["with"]["path"], save["with"]["path"])
            for step_id in ("native_build_checkpoint_key", "native_build_checkpoint_verify",
                            "native_build_checkpoint_stamp"):
                self.assertIn(components, by_id[step_id]["run"], f"{filename}: {step_id} components mismatch")
            self.assertIn("--source", by_id["native_build_checkpoint_key"]["run"])
            self.assertIn("--source", by_id["native_build_checkpoint_verify"]["run"])
            self.assertIn("--source", by_id["native_build_checkpoint_stamp"]["run"])

    def test_final_component_staging_matches_readiness_and_package_builder_layout(self):
        package_builder = (
            ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn("$cacheDirectory = Join-Path $prebuiltRoot $component", package_builder)

        for filename, architecture, components in (
            ("windows-x64-installer.yml", "x64", ("cpu", "cuda", "vulkan")),
            ("windows-arm64-installer.yml", "arm64", ("cpu", "dotprod", "vulkan")),
        ):
            by_id = {
                step.get("id"): step
                for step in self.load_workflow(filename)
                if step.get("id")
            }
            readiness = by_id["worker_readiness"]["run"]
            self.assertIn("$componentDirectory = Join-Path $root $check.Component", readiness)

            for component in components:
                stage = by_id[f"worker_{architecture}_{component}_stage"]["run"]
                self.assertIn(f"rdt-prebuilt-worker-components/{component}", stage)
                self.assertNotIn(
                    f"rdt-prebuilt-worker-components/{architecture}/{component}",
                    stage,
                )

    def test_corrupt_cmake_checkpoint_manifests_are_quarantined_as_cache_misses(self):
        import argparse
        import importlib.util
        import json
        import tempfile
        from unittest.mock import patch

        helper_path = ROOT / "rdt_connect/scripts/native_build_checkpoint.py"
        spec = importlib.util.spec_from_file_location("rdt_native_checkpoint_test", helper_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)

        invalid_manifests = (
            "{truncated-json",
            "[]",
            json.dumps({
                "schema": "wrong-schema",
                "identity_sha256": "expected-digest",
                "components": {},
            }),
            json.dumps({
                "schema": helper.SCHEMA,
                "identity_sha256": "expected-digest",
                "components": [],
            }),
            json.dumps({
                "schema": helper.SCHEMA,
                "identity_sha256": "expected-digest",
                "components": {"cpu": []},
            }),
            json.dumps({
                "schema": helper.SCHEMA,
                "identity_sha256": "expected-digest",
                "components": {"cpu": {"cmake_cache_sha256": "not-a-valid-sha256"}},
            }),
        )

        for manifest_text in invalid_manifests:
            with self.subTest(manifest=manifest_text[:32]):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    source = root / "whisper.cpp"
                    source.mkdir()
                    build_tree = root / "rdt-x64-worker-cpu"
                    build_tree.mkdir()
                    (build_tree / "CMakeCache.txt").write_text(
                        "CMAKE_GENERATOR:INTERNAL=Visual Studio 18 2026\\n",
                        encoding="utf-8",
                    )
                    manifest = root / "rdt-windows-x64-cmake-checkpoint.json"
                    manifest.write_text(manifest_text, encoding="utf-8")
                    directories = {"cpu": build_tree}

                    with patch.object(
                        helper,
                        "_load_inputs",
                        return_value=({}, "expected-digest", source, directories, manifest),
                    ):
                        result = helper.command_verify(argparse.Namespace(output=None))

                    self.assertEqual(0, result)
                    self.assertFalse(build_tree.exists())
                    self.assertFalse(manifest.exists())
                    self.assertEqual(1, len(list(root.glob("rdt-x64-worker-cpu.rejected-*"))))
                    self.assertEqual(1, len(list(root.glob("rdt-windows-x64-cmake-checkpoint.json.rejected-*"))))

    def test_generic_cmake_checkpoint_restore_and_verify_are_recoverable(self):
        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            by_id = {
                step.get("id"): step
                for step in self.load_workflow(filename)
                if step.get("id")
            }
            for step_id in ("native_build_checkpoint_restore", "native_build_checkpoint_verify"):
                self.assertTrue(
                    by_id[step_id].get("continue-on-error", False),
                    f"{filename}/{step_id} must permit a clean build after cache failure",
                )

    def test_windows_x64_cuda_checkpoint_identity_and_long_build_window(self):
        steps = self.load_workflow("windows-x64-installer.yml")
        by_id = {step.get("id"): step for step in steps if step.get("id")}

        for step_id in (
            "native_build_checkpoint_key",
            "native_build_checkpoint_verify",
            "native_build_checkpoint_stamp",
        ):
            self.assertEqual(
                by_id[step_id].get("env", {}).get("RDT_CUDA_ARCHITECTURES"),
                "${{ vars.RDT_CUDA_ARCHITECTURES }}",
                f"{step_id} must use the same explicit CUDA architecture identity as the build.",
            )

        build = by_id["worker_x64_cuda_build"]
        self.assertNotIn("timeout-minutes", build)
        self.assertTrue(build.get("continue-on-error"))
        self.assertIn("prepare-windows-bundle-ci.ps1", build["run"])
        self.assertIn('.Replace("`r`n", "`n")', build["run"])
        self.assertIn("$sourceText.Contains($warningSource)", build["run"])
        self.assertIn("$sourceText.Replace($warningSource, $warningReplacement)", build["run"])
        self.assertIn("[ValidateRange(1, 21600)][int]$TimeoutSeconds = 17400", build["run"])
        self.assertIn("Native process exceeded its $TimeoutSeconds-second execution budget.", build["run"])
        self.assertIn("WINDOWS_CUDA_RUNNER_HELPER_SHA256", build["run"])
        self.assertIn("& $runnerScript", build["run"])

        original_builder = (
            ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn("$TimeoutSeconds = 840", original_builder)

    def test_checkpoint_identity_failure_is_fatal_before_component_builds(self):
        helper = (
            ROOT / "rdt_connect/scripts/native_build_checkpoint.py"
        ).read_text(encoding="utf-8")
        helper_lines = helper.splitlines()

        key_start = next(
            index for index, line in enumerate(helper_lines)
            if line.startswith("def command_key(")
        )
        key_end = next(
            index for index in range(key_start + 1, len(helper_lines))
            if helper_lines[index].startswith("def command_verify(")
        )
        key_lines = helper_lines[key_start:key_end]

        exception_start = next(
            index for index, line in enumerate(key_lines)
            if line.strip().startswith("except Exception as exc:")
        )
        success_start = next(
            index for index in range(exception_start + 1, len(key_lines))
            if key_lines[index].startswith("    for directory in dirs.values():")
        )
        failure_block = "\n".join(key_lines[exception_start:success_start])

        self.assertIn("CHECKPOINT_CACHE_IDENTITY_FATAL", failure_block)
        self.assertIn(
            '_write_output(args.output, {"enabled": "false"})',
            failure_block,
        )
        self.assertIn("return 2", failure_block)
        self.assertNotIn("return 0", failure_block)

        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            steps = self.load_workflow(filename)
            by_id = {step.get("id"): step for step in steps if step.get("id")}

            key_step = by_id["native_build_checkpoint_key"]
            self.assertTrue(key_step.get("continue-on-error"))

            build_steps = [
                step for step in steps
                if step.get("id", "").startswith("worker_")
                and step.get("id", "").endswith("_build")
            ]
            self.assertTrue(build_steps, f"{filename} has no component build steps")

            for step in build_steps:
                condition = step.get("if", "")
                self.assertIn(
                    "steps.native_build_checkpoint_key.outcome == 'success'",
                    condition,
                )
                self.assertIn(
                    "steps.native_build_checkpoint_key.outputs.enabled == 'true'",
                    condition,
                )
                self.assertIn(
                    "steps.native_build_checkpoint_verify.outcome == 'success'",
                    condition,
                )

    def test_power_shell_native_processes_have_bounded_process_tree_termination(self):
        source = (ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1").read_text(encoding="utf-8")
        self.assertIn("$TimeoutSeconds = 840", source)
        self.assertIn("$process.WaitForExit($timeoutMilliseconds)", source)
        self.assertIn("$process.Kill($true)", source)
        self.assertIn("CMake build directory was preserved", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)

    def test_readiness_requires_final_stage_verification_and_durable_fallback(self):
        for filename, architecture, components in (
            ("windows-x64-installer.yml", "x64", ("cpu", "cuda", "vulkan")),
            ("windows-arm64-installer.yml", "arm64", ("cpu", "dotprod", "vulkan")),
        ):
            by_id = {
                step.get("id"): step
                for step in self.load_workflow(filename)
                if step.get("id")
            }
            readiness = by_id["worker_readiness"]["run"]
            self.assertIn("StageVerify", readiness)
            self.assertIn("CacheSaveRecovery", readiness)
            self.assertIn("ArtifactFallback", readiness)
            self.assertIn("Final staged worker failed independent verification", readiness)
            self.assertIn("no durable cache or run-artifact fallback", readiness)
            for component in components:
                prefix = f"worker_{architecture}_{component}"
                self.assertIn(f"steps.{prefix}_stage_verify.outcome", readiness)
                self.assertIn(f"steps.{prefix}_artifact_fallback.outcome", readiness)

    def test_readiness_does_not_equate_cache_save_success_with_worker_verification(self):
        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            by_id = {
                step.get("id"): step
                for step in self.load_workflow(filename)
                if step.get("id")
            }
            readiness = by_id["worker_readiness"]["run"]
            self.assertIn("$check.StageVerify -ne 'success'", readiness)
            self.assertIn("$check.CacheVerify -ne 'success'", readiness)
            self.assertIn("$check.CacheSaveRecovery -ne 'success'", readiness)
            self.assertIn("$check.ArtifactFallback -ne 'success'", readiness)
            self.assertIn("Final staged worker failed independent verification", readiness)

    def test_native_checkpoint_cache_has_distinct_recovery_key(self):
        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            by_id = {
                step.get("id"): step
                for step in self.load_workflow(filename)
                if step.get("id")
            }
            primary = by_id["native_build_checkpoint_save"]
            recovery = by_id["native_build_checkpoint_save_recovery"]
            self.assertEqual(primary["with"]["path"], recovery["with"]["path"])
            self.assertEqual(recovery["uses"], "actions/cache/save@v6.1.0")
            self.assertIn("-recovery", recovery["with"]["key"])
            self.assertIn("native_build_checkpoint_save.outcome != 'success'", recovery["if"])
            self.assertIn(
                "native_build_checkpoint_save_recovery",
                by_id["worker_readiness"]["run"],
            )
