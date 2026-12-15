from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[3]


def step_by_id(text: str, wanted_id: str) -> str:
    lines = text.splitlines()
    positions = [i for i, line in enumerate(lines) if line.strip() == f"id: {wanted_id}"]
    assert len(positions) == 1, wanted_id
    index = positions[0]
    start = next(i for i in range(index, -1, -1) if lines[i].startswith("      - name:"))
    end = next(
        (i for i in range(index + 1, len(lines)) if lines[i].startswith("      - name:")),
        len(lines),
    )
    return "\n".join(lines[start:end])


def step_by_name(text: str, name: str) -> str:
    marker = f"      - name: {name}\n"
    assert text.count(marker) == 1, name
    start = text.index(marker)
    end = text.find("\n      - name:", start + len(marker))
    return text[start:] if end < 0 else text[start:end]


def step_id(block: str) -> str:
    match = re.search(r"^\s+id:\s*([A-Za-z0-9_-]+)\s*$", block, re.MULTILINE)
    assert match, block[:300]
    return match.group(1)


def test_windows_key_helper_emits_enabled_and_canonical_outputs():
    source = (ROOT / "rdt_connect/scripts/windows_native_worker_component_artifact.py").read_text()
    assert '"enabled": "true"' in source
    assert '"worker_key": prefix,' in source
    assert '"worker_restore_prefix": prefix + "-",' in source


def test_windows_component_fallback_gates_have_matching_enabled_output():
    for filename, architecture, components in (
        ("windows-x64-installer.yml", "x64", ("cpu", "cuda", "vulkan")),
        ("windows-arm64-installer.yml", "arm64", ("cpu", "dotprod", "vulkan")),
    ):
        workflow = (ROOT / ".github/workflows" / filename).read_text()
        for component in components:
            assert f"steps.worker_{architecture}_{component}_inputs.outputs.enabled == 'true'" in workflow


def test_windows_completed_component_restore_and_save_use_same_key():
    for filename, architecture, components in (
        ("windows-x64-installer.yml", "x64", ("cpu", "cuda", "vulkan")),
        ("windows-arm64-installer.yml", "arm64", ("cpu", "dotprod", "vulkan")),
    ):
        workflow = (ROOT / ".github/workflows" / filename).read_text()
        for component in components:
            prefix = f"worker_{architecture}_{component}"
            restore = step_by_id(workflow, f"{prefix}_cache_restore")
            save = step_by_id(workflow, f"{prefix}_cache_save")
            expected = f"steps.{prefix}_inputs.outputs.worker_key }}"
            assert expected in restore
            assert expected in save
            assert "-verified" not in save


def test_windows_component_save_skips_exact_cache_hits():
    for filename, architecture, components in (
        ("windows-x64-installer.yml", "x64", ("cpu", "cuda", "vulkan")),
        ("windows-arm64-installer.yml", "arm64", ("cpu", "dotprod", "vulkan")),
    ):
        workflow = (ROOT / ".github/workflows" / filename).read_text()
        for component in components:
            prefix = f"worker_{architecture}_{component}"
            save = step_by_id(workflow, f"{prefix}_cache_save")
            assert f"steps.{prefix}_cache_restore.outputs.cache-hit != 'true'" in save


def test_linux_component_keys_are_stable_and_legacy_prefix_is_retained():
    source = (ROOT / "rdt_connect/scripts/native_backend_component_cache.py").read_text()
    assert '"save_key": key_prefix,' in source
    assert '"restore_prefix": key_prefix + "-",' in source


def test_linux_component_save_skips_exact_cache_hits():
    workflow = (ROOT / ".github/workflows/linux-native-qualification.yml").read_text()
    components = (
        ("cpu", "Restore verified portable CPU worker cache", "Save reusable portable CPU worker component"),
        ("cuda", "Restore verified CUDA worker cache", "Save reusable CUDA worker component"),
        ("vulkan", "Restore verified Vulkan worker cache", "Save reusable Vulkan worker component"),
        ("dotprod", "Restore verified ARM64 dot-product worker cache", "Save reusable ARM64 dot-product worker component"),
    )
    for component, restore_name, save_name in components:
        restore = step_by_name(workflow, restore_name)
        save = step_by_name(workflow, save_name)
        assert f"steps.{step_id(restore)}.outputs.cache-hit != 'true'" in save
        assert f"steps.cache-linux-{component}-ready.outcome == 'success'" in save


def test_windows_recovery_cache_keys_are_unique_per_run():
    for filename, architecture, components in (
        ("windows-x64-installer.yml", "x64", ("cpu", "cuda", "vulkan")),
        ("windows-arm64-installer.yml", "arm64", ("cpu", "dotprod", "vulkan")),
    ):
        workflow = (ROOT / ".github/workflows" / filename).read_text()
        for component in components:
            prefix = f"worker_{architecture}_{component}"
            recovery = step_by_id(workflow, f"{prefix}_cache_save_recovery")
            expected = (
                "steps." + prefix + "_inputs.outputs.worker_key "
                "}}-recovery-${{ github.run_id }}-${{ github.run_attempt }}"
            )
            assert expected in recovery
