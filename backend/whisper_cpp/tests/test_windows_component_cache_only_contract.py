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
        assert doc["on"][event]["inputs"]["require_worker_component_cache_hits"]["default"] == "true"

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
        assert inputs["require_worker_component_cache_hits"]["default"] == "true"
        assert inputs["allow_arm64_cuda_worker_build"]["default"] == "false"
    sdk = step(doc, "Install pinned Windows ARM64 Vulkan SDK")
    assert "inputs.require_worker_component_cache_hits != true" in sdk["if"]
    gate = step(doc, "Require complete, independently verified Windows ARM64 worker set")["run"]
    assert "$requireComponentCacheHits" in gate
    assert "$check.CacheHit -ne 'true'" in gate


def test_cache_only_guards_are_complete_github_expressions():
    cases = (
        ("windows-x64-installer.yml", "Build Windows x64 cpu worker only when cache is unavailable"),
        ("windows-x64-installer.yml", "Build Windows x64 cuda worker only when cache is unavailable"),
        ("windows-x64-installer.yml", "Build Windows x64 vulkan worker only when cache is unavailable"),
        ("windows-x64-installer.yml", "Install pinned Windows x64 Vulkan SDK"),
        ("windows-x64-installer.yml", "Install CUDA 13.5 toolkit (no NVIDIA driver)"),
        ("windows-arm64-installer.yml", "Install pinned Windows ARM64 Vulkan SDK"),
    )
    for filename, name in cases:
        condition = step(workflow(filename), name)["if"].strip()
        assert condition.startswith("${{"), (filename, name, condition)
        assert condition.endswith("}}"), (filename, name, condition)
        assert "inputs.require_worker_component_cache_hits != true" in condition


def test_windows_installer_defaults_require_verified_cache_reuse():
    from pathlib import Path
    import re

    root = Path(__file__).resolve().parents[3]

    def blocks(text, key):
        lines = text.splitlines()
        found = []
        for i, line in enumerate(lines):
            match = re.match(r"^( *)" + re.escape(key) + r":\s*$", line)
            if not match:
                continue
            indent = len(match.group(1))
            end = i + 1
            while end < len(lines):
                candidate = lines[end]
                if candidate.strip() and not candidate.lstrip().startswith("#"):
                    candidate_indent = len(candidate) - len(candidate.lstrip(" "))
                    if candidate_indent <= indent:
                        break
                end += 1
            found.append("\n".join(lines[i:end]))
        return found

    for filename in (
        "windows-x64-installer.yml",
        "windows-arm64-installer.yml",
    ):
        workflow = (root / ".github/workflows" / filename).read_text(
            encoding="utf-8"
        )
        for key in ("reuse_only", "require_worker_component_cache_hits"):
            declarations = blocks(workflow, key)
            assert len(declarations) == 2, (filename, key, len(declarations))
            assert all(
                re.search(r"(?m)^ *default:\s*true\s*$", block)
                for block in declarations
            ), (filename, key, "must default to true")

    arm64 = (
        root / ".github/workflows/windows-arm64-installer.yml"
    ).read_text(encoding="utf-8")
    cuda_build_flags = blocks(arm64, "allow_arm64_cuda_worker_build")
    assert len(cuda_build_flags) == 2
    assert all(
        re.search(r"(?m)^ *default:\s*false\s*$", block)
        for block in cuda_build_flags
    )
