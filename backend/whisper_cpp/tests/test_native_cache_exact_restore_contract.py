from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = {
    "windows-arm64": ROOT / ".github/workflows/windows-arm64-installer.yml",
    "windows-x64": ROOT / ".github/workflows/windows-x64-installer.yml",
    "linux": ROOT / ".github/workflows/linux-native-qualification.yml",
}


def read_workflow(path):
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def all_steps(workflow):
    return [
        step
        for job in workflow.get("jobs", {}).values()
        for step in (job.get("steps", []) or [])
    ]


def steps_by_id(workflow):
    result = {}
    for step in all_steps(workflow):
        step_id = step.get("id")
        if step_id:
            if step_id in result:
                raise AssertionError(f"Duplicate workflow step id: {step_id}")
            result[step_id] = step
    return result


def step_by_id(workflow, step_id):
    matches = [step for step in all_steps(workflow) if step.get("id") == step_id]
    if len(matches) != 1:
        raise AssertionError(
            f"Expected one step id {step_id!r}; found {len(matches)}"
        )
    return matches[0]


class NativeCacheExactRestoreContractTests(unittest.TestCase):
    def test_worker_recovery_prefixes_are_bound_to_the_same_exact_fingerprint(self):
        for platform, path in WORKFLOWS.items():
            with self.subTest(platform=platform):
                workflow = read_workflow(path)
                ids = steps_by_id(workflow)
                restores = [
                    step
                    for step in all_steps(workflow)
                    if str(step.get("uses", "")).startswith("actions/cache/restore@")
                ]
                self.assertTrue(restores, "Expected native cache restore steps")
                worker_count = 0

                for step in restores:
                    options = step.get("with") or {}
                    cache_path = str(options.get("path", ""))
                    is_worker = (
                        "rdt-windows-worker-cache" in cache_path
                        or "rdt-linux-worker-cache" in cache_path
                    )

                    if not is_worker:
                        self.assertNotIn("restore-keys", options, step.get("name"))
                        continue

                    worker_count += 1
                    key = options.get("key")
                    restore_prefix = options.get("restore-keys")
                    self.assertTrue(key, step.get("name"))
                    self.assertTrue(restore_prefix, step.get("name"))

                    if "rdt-windows-worker-cache" in cache_path:
                        step_id = step.get("id")
                        self.assertTrue(
                            step_id
                            and step_id.startswith("worker_")
                            and step_id.endswith("_cache_restore"),
                            step.get("name"),
                        )
                        input_id = step_id[:-len("_cache_restore")] + "_inputs"
                        self.assertIn(input_id, ids)
                        self.assertEqual(
                            key,
                            f"${{{{ steps.{input_id}.outputs.worker_key }}}}",
                        )
                        self.assertEqual(
                            restore_prefix,
                            f"${{{{ steps.{input_id}.outputs.worker_restore_prefix }}}}",
                        )
                    else:
                        if platform == "linux":
                            self.assertEqual(key.count("_key }}"), 1)
                            expected_restore_prefix = key.replace(
                                "_key }}", "_restore_prefix }}", 1
                            )
                        else:
                            expected_restore_prefix = f"{key}-"
                        self.assertEqual(restore_prefix, expected_restore_prefix)
                self.assertGreater(worker_count, 0)

    def test_windows_reuse_only_defaults_and_component_build_gates_remain_fail_closed(self):
        arm64 = read_workflow(WORKFLOWS["windows-arm64"])
        x64 = read_workflow(WORKFLOWS["windows-x64"])

        for workflow in (arm64, x64):
            for event in ("workflow_call", "workflow_dispatch"):
                inputs = workflow["on"][event]["inputs"]
                self.assertEqual(inputs["reuse_only"]["default"], "true")

        arm64_inputs = arm64["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(
            arm64_inputs["allow_arm64_cuda_worker_build"]["default"], "false"
        )

        for component in ("cpu", "dotprod", "vulkan"):
            verify = step_by_id(
                arm64, f"worker_arm64_{component}_cache_verify"
            )
            build = step_by_id(
                arm64, f"worker_arm64_{component}_build"
            )
            self.assertIn("outputs.cache-hit == 'true'", verify["if"])
            self.assertIn("inputs.reuse_only != true", build["if"])
            self.assertIn(
                "inputs.require_worker_component_cache_hits != true", build["if"]
            )

        for component in ("cpu", "cuda", "vulkan"):
            verify = step_by_id(
                x64, f"worker_x64_{component}_cache_verify"
            )
            build = step_by_id(
                x64, f"worker_x64_{component}_build"
            )
            self.assertIn("outputs.cache-hit == 'true'", verify["if"])
            self.assertIn("inputs.reuse_only != true", build["if"])
            self.assertIn(
                "inputs.require_worker_component_cache_hits != true", build["if"]
            )

        for event in ("workflow_call", "workflow_dispatch"):
            self.assertEqual(
                x64["on"][event]["inputs"][
                    "require_worker_component_cache_hits"
                ]["default"],
                "true",
            )

        cuda_opt_in = next(
            step for step in all_steps(arm64)
            if step.get("name")
            == "Require explicit opt-in before rebuilding the ARM64 CUDA worker"
        )
        self.assertIn(
            "inputs.allow_arm64_cuda_worker_build != true", cuda_opt_in["if"]
        )

    def test_linux_reuse_only_stops_before_component_compilation_on_cache_miss(self):
        linux = read_workflow(WORKFLOWS["linux"])
        for event in ("workflow_call", "workflow_dispatch"):
            self.assertEqual(
                linux["on"][event]["inputs"]["reuse_only"]["default"], "true"
            )

        readiness = step_by_id(linux, "reuse-only-component-cache-readiness")
        self.assertIn("inputs.reuse_only == true", readiness["if"])

        for component in ("cpu", "cuda", "vulkan", "dotprod"):
            step = step_by_id(linux, f"cache-linux-{component}-ready")
            self.assertEqual(
                step["env"]["RDT_LINUX_REUSE_ONLY"],
                "${{ inputs.reuse_only || inputs.require_worker_component_cache_hits }}",
            )

        helper = (
            ROOT / ".github/scripts/prepare-linux-worker-component.sh"
        ).read_text(encoding="utf-8")
        reuse_guard = 'if [[ "${RDT_LINUX_REUSE_ONLY:-false}" == "true" ]]'
        self.assertIn(reuse_guard, helper)
        guard_at = helper.index(reuse_guard)
        self.assertLess(
            guard_at,
            helper.index(
                'bash "$REPO_ROOT/backend/whisper_cpp/scripts/build-linux-worker.sh"'
            ),
        )
        self.assertLess(
            guard_at,
            helper.index(
                'bash "$REPO_ROOT/rdt_connect/scripts/prepare-linux-worker.sh"'
            ),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

def test_windows_arm64_installer_defaults_to_verified_reuse_and_fast_fails_missing_workers() -> None:
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    workflow_path = root / ".github" / "workflows" / "windows-arm64-installer.yml"
    source = workflow_path.read_text(encoding="utf-8")

    def event_section(event: str) -> str:
        header = re.compile(
            rf"(?m)^  {re.escape(event)}:[ \\t]*$"
        )
        matches = list(header.finditer(source))
        assert len(matches) == 1, event

        start = matches[0].start()
        next_event = re.search(
            r"(?m)^  [A-Za-z0-9_-]+:[ \\t]*$",
            source[matches[0].end():],
        )
        end = (
            matches[0].end() + next_event.start()
            if next_event
            else len(source)
        )
        return source[start:end]

    def input_blocks(section: str) -> dict[str, str]:
        inputs_match = re.search(r"(?m)^    inputs:[ \\t]*$", section)
        assert inputs_match is not None

        body_start = inputs_match.end()
        body = section[body_start:]
        headers = list(
            re.finditer(r"(?m)^      ([A-Za-z0-9_-]+):[ \\t]*$", body)
        )
        assert headers

        result = {}
        for index, match in enumerate(headers):
            end = headers[index + 1].start() if index + 1 < len(headers) else len(body)
            result[match.group(1)] = body[match.end():end]
        return result

    for event in ("workflow_call", "workflow_dispatch"):
        inputs = input_blocks(event_section(event))

        worker_cache = inputs["require_worker_component_cache_hits"]
        assert re.search(r"(?m)^        default: true[ \\t]*$", worker_cache)

        cuda_build = inputs["allow_arm64_cuda_worker_build"]
        assert re.search(r"(?m)^        default: false[ \\t]*$", cuda_build)

        reusable_backend = [
            block
            for block in inputs.values()
            if "Require a verified reusable Windows ARM64 backend bundle" in block
        ]
        assert len(reusable_backend) == 1
        assert re.search(
            r"(?m)^        default: true[ \\t]*$",
            reusable_backend[0],
        )

    build_gate = "inputs.require_worker_component_cache_hits != true"
    assert source.count(build_gate) >= 3

    for component in ("cpu", "dotprod", "vulkan"):
        restore_id = f"worker_arm64_{component}_cache_restore"
        verify_id = f"worker_arm64_{component}_cache_verify"
        assert f"steps.{restore_id}.outputs.cache-hit == 'true'" in source
        assert f"id: {verify_id}" in source

    assert (
        "if ($requireComponentCacheHits -and $check.CacheHit -ne 'true')"
        in source
    )
    assert (
        "Required exact reusable Windows ARM64 worker cache hit missing:"
        in source
    )
