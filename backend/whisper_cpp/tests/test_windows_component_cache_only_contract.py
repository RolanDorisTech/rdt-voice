from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[3]

def workflow(name):
    return yaml.load(
        (ROOT / ".github/workflows" / name).read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )

def step(doc, name):
    matches = [s for s in doc["jobs"]["package"]["steps"] if s.get("name") == name]
    assert len(matches) == 1, name
    return matches[0]

def test_x64_cache_only_input_exists_for_both_triggers():
    doc = workflow("windows-x64-installer.yml")
    for event in ("workflow_call", "workflow_dispatch"):
        assert doc["on"][event]["inputs"]["require_worker_component_cache_hits"]["default"] == "false"

def test_x64_worker_builds_and_toolchain_installs_are_cache_only_gated():
    doc = workflow("windows-x64-installer.yml")
    names = (
        "Build Windows x64 cpu worker only when cache is unavailable",
        "Build Windows x64 cuda worker only when cache is unavailable",
        "Build Windows x64 vulkan worker only when cache is unavailable",
        "Install pinned Windows x64 Vulkan SDK",
        "Install CUDA 13.5 toolkit (no NVIDIA driver)",
    )
    for name in names:
        assert "inputs.require_worker_component_cache_hits != true" in step(doc, name)["if"]

def test_x64_readiness_requires_exact_hits_and_keeps_independent_verification():
    doc = workflow("windows-x64-installer.yml")
    gate = step(doc, "Require complete, independently verified Windows X64 worker set")["run"]
    assert "$requireComponentCacheHits" in gate
    assert "$check.CacheHit -ne 'true'" in gate
    for component in ("cpu", "cuda", "vulkan"):
        assert f"steps.worker_x64_{component}_cache_restore.outputs.cache-hit" in gate
        assert f"steps.worker_x64_{component}_cache_verify.outcome" in gate

def test_arm64_cache_only_setup_guard_and_cuda_build_opt_out_remain():
    doc = workflow("windows-arm64-installer.yml")
    for event in ("workflow_call", "workflow_dispatch"):
        inputs = doc["on"][event]["inputs"]
        assert inputs["require_worker_component_cache_hits"]["default"] == "false"
        assert inputs["allow_arm64_cuda_worker_build"]["default"] == "false"
    sdk = step(doc, "Install pinned Windows ARM64 Vulkan SDK")
    assert "inputs.require_worker_component_cache_hits != true" in sdk["if"]
    gate = step(doc, "Require complete, independently verified Windows ARM64 worker set")["run"]
    assert "$requireComponentCacheHits" in gate
    assert "$check.CacheHit -ne 'true'" in gate
