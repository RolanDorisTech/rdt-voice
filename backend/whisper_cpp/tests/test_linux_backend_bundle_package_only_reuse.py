import copy
import hashlib
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "rdt_connect" / "scripts"))
import native_backend_bundle_artifact as bundle


BRANCH = "refs/heads/codex/r99-lf-linux-component-cache-20261211"
COMMIT = "ffd1843662d96ec10bb5182dc53f9979b2a68b0c"
RUN_ID = "49441698224"
IGNORED = set(bundle.LEGACY_LINUX_PACKAGE_ONLY_IGNORED_PATHS)


def _set_inventory_row(inventory, path, exact_row):
    matches = [row for row in inventory if row[0] == path]
    assert len(matches) == 1, f"expected exactly one inventory row for {path}"
    matches[0][:] = exact_row


def _input_doc(architecture):
    source_paths = bundle.source_paths_for_target("linux", architecture)
    inventory = []
    for path in source_paths:
        payload = ("producer:" + path).encode("utf-8")
        inventory.append([
            path,
            "100644",
            "file",
            hashlib.sha256(payload).hexdigest(),
            len(payload),
        ])

    _actions_lock_path = ".github/workflows/actions.lock"
    _actions_lock_identity = bundle.LEGACY_LINUX_PACKAGE_ONLY_CURRENT_SOURCE_ROWS[
        _actions_lock_path
    ]
    _set_inventory_row(inventory, _actions_lock_path, [
        _actions_lock_path,
        "100644",
        "file",
        _actions_lock_identity["sha256"],
        _actions_lock_identity["size_bytes"],
    ])

    workflow_path = ".github/workflows/linux-native-qualification.yml"
    _set_inventory_row(inventory, workflow_path, [
        workflow_path,
        "100644",
        "file",
        bundle.LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SHA256,
        bundle.LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SIZE,
    ])

    helper_path = "rdt_connect/scripts/native_backend_bundle_artifact.py"
    helper_source = Path(bundle.__file__).read_bytes()
    assert (
        bundle._legacy_helper_source_sha256(helper_source)
        == bundle.LEGACY_LINUX_PACKAGE_ONLY_HELPER_SHA256
    )
    _set_inventory_row(inventory, helper_path, [
        helper_path,
        "100644",
        "file",
        hashlib.sha256(helper_source).hexdigest(),
        len(helper_source),
    ])

    return {
        "inputs": {
            "platform": "linux",
            "architecture": architecture,
            "environment": {
                "runner": {"image": "ubuntu", "version": "pinned"},
                "toolchain": {
                    "cc": "gcc pinned",
                    "cxx": "g++ pinned",
                    "nvcc": "CUDA 13.5 pinned",
                    "glslc": "pinned",
                },
                "configuration": {
                    "cuda_architectures": "native-policy",
                    "vulkan_required": True,
                    "cuda_required": True,
                },
            },
            "source_paths": source_paths,
            "source_inventory": inventory,
        }
    }

def _kwargs(artifact_id):
    return {
        "artifact_id": artifact_id,
        "expected_run_id": RUN_ID,
        "expected_attempt": "1",
        "expected_ref": BRANCH,
        "expected_commit_sha": COMMIT,
    }


def _producer_inputs(current):
    candidate = copy.deepcopy(current["inputs"])
    for path in IGNORED:
        producer_identity = bundle.LEGACY_LINUX_PACKAGE_ONLY_PRODUCER_SOURCE_ROWS[path]
        _set_inventory_row(candidate["source_inventory"], path, [
            path,
            "100644",
            "file",
            producer_identity["sha256"],
            producer_identity["size_bytes"],
        ])
    return candidate


def test_pinned_linux_x64_bundle_allows_only_the_package_workflow_migration():
    current = _input_doc("x64")
    candidate = _producer_inputs(current)
    assert bundle._approved_legacy_linux_package_only_inputs_match(
        current, candidate, **_kwargs("16840158652")
    )


def test_pinned_linux_arm64_bundle_allows_only_the_package_workflow_migration():
    current = _input_doc("ARM64")
    candidate = _producer_inputs(current)
    assert bundle._approved_legacy_linux_package_only_inputs_match(
        current, candidate, **_kwargs("16843062600")
    )


def test_legacy_bridge_rejects_pre_selector_bundle_missing_patch_input():
    current = _input_doc("x64")
    candidate = _producer_inputs(current)
    selector_path = bundle.VULKAN_SELECTOR_PATCH_PATH

    candidate["source_paths"] = [
        path for path in candidate["source_paths"]
        if path != selector_path
    ]
    candidate["source_inventory"] = [
        row for row in candidate["source_inventory"]
        if row[0] != selector_path
    ]

    stale_input_doc = {
        "schema": bundle.SCHEMA + "-inputs",
        "schema_version": bundle.SCHEMA_VERSION,
        "artifact_name": bundle.TARGETS[("linux", "x64")],
        "input_fingerprint_sha256": bundle._sha256_bytes(
            bundle._canonical_json(candidate)
        ),
        "inputs": candidate,
    }

    try:
        bundle._validate_inputs(stale_input_doc)
    except bundle.BundleArtifactError:
        pass
    else:
        raise AssertionError(
            "pre-selector legacy candidate unexpectedly passed input validation"
        )

    assert not bundle._approved_legacy_linux_package_only_inputs_match(
        current,
        candidate,
        **_kwargs("16840158652"),
    )


def test_current_workflow_and_helper_rows_require_exact_pinned_contents():
    for path in IGNORED:
        current = _input_doc("x64")
        candidate = _producer_inputs(current)
        row = next(
            row for row in current["inputs"]["source_inventory"]
            if row[0] == path
        )
        row[3] = "0" * 64
        assert not bundle._approved_legacy_linux_package_only_inputs_match(
            current, candidate, **_kwargs("16840158652")
        )


def test_candidate_workflow_and_helper_rows_require_exact_producer_hashes():
    for path in IGNORED:
        current = _input_doc("x64")
        candidate = _producer_inputs(current)
        row = next(
            row for row in candidate["source_inventory"]
            if row[0] == path
        )
        row[3] = "f" * 64
        assert not bundle._approved_legacy_linux_package_only_inputs_match(
            current, candidate, **_kwargs("16840158652")
        )


def test_helper_self_digest_rejects_any_other_helper_content():
    helper_source = Path(bundle.__file__).read_bytes()
    assert (
        bundle._legacy_helper_source_sha256(helper_source)
        == bundle.LEGACY_LINUX_PACKAGE_ONLY_HELPER_SHA256
    )
    changed_source = helper_source.replace(
        b"One-time, narrowly pinned migration",
        b"Changed, narrowly pinned migration",
        1,
    )
    assert changed_source != helper_source
    assert (
        bundle._legacy_helper_source_sha256(changed_source)
        != bundle.LEGACY_LINUX_PACKAGE_ONLY_HELPER_SHA256
    )


def test_linux_worker_source_change_still_rejects_reuse():
    current = _input_doc("x64")
    candidate = _producer_inputs(current)
    worker_row = next(
        row for row in candidate["source_inventory"]
        if row[0] == "backend/whisper_cpp/worker" or row[0].startswith("backend/whisper_cpp/worker/")
    )
    worker_row[3] = "0" * 64
    assert not bundle._approved_legacy_linux_package_only_inputs_match(
        current, candidate, **_kwargs("16840158652")
    )


def test_cuda_vulkan_or_runner_environment_change_still_rejects_reuse():
    current = _input_doc("x64")
    candidate = _producer_inputs(current)
    candidate["environment"]["toolchain"]["nvcc"] = "different CUDA compiler"
    assert not bundle._approved_legacy_linux_package_only_inputs_match(
        current, candidate, **_kwargs("16840158652")
    )


def test_wrong_architecture_cannot_reuse_another_linux_bundle():
    current = _input_doc("ARM64")
    candidate = _producer_inputs(current)
    assert not bundle._approved_legacy_linux_package_only_inputs_match(
        current, candidate, **_kwargs("16840158652")
    )


def test_unlisted_artifact_id_cannot_use_the_legacy_compatibility_bridge():
    current = _input_doc("x64")
    candidate = _producer_inputs(current)
    assert not bundle._approved_legacy_linux_package_only_inputs_match(
        current, candidate, **_kwargs("16840158652-duplicate")
    )


def test_wrong_producer_run_commit_attempt_or_branch_rejects_reuse():
    current = _input_doc("x64")
    candidate = _producer_inputs(current)
    for field, value in (
        ("expected_run_id", "49441698225"),
        ("expected_attempt", "2"),
        ("expected_commit_sha", "0" * 40),
        ("expected_ref", "refs/heads/another-branch"),
    ):
        args = _kwargs("16840158652")
        args[field] = value
        assert not bundle._approved_legacy_linux_package_only_inputs_match(
            current, candidate, **args
        )


def test_migration_is_explicitly_resealed_with_current_input_fingerprint():
    source = (
        ROOT / "rdt_connect/scripts/native_backend_bundle_artifact.py"
    ).read_text(encoding="utf-8")
    assert 'manifest["inputs"] = input_doc["inputs"]' in source
    assert (
        'manifest["input_fingerprint_sha256"] = '
        'input_doc["input_fingerprint_sha256"]'
    ) in source
    assert '"input_fingerprint_migration"' in source
    assert "previous_fingerprint_sha256" in source
    assert "current_fingerprint_sha256" in source


def test_candidate_manifest_still_self_validates_before_compatibility_check():
    source = (
        ROOT / "rdt_connect/scripts/native_backend_bundle_artifact.py"
    ).read_text(encoding="utf-8")
    verify_start = source.index("def verify_manifest(")
    verify_end = source.index("\ndef stage_candidate(", verify_start)
    verify_source = source[verify_start:verify_end]
    assert "_validate_inputs(candidate_input_doc)" in verify_source
    assert "_approved_legacy_linux_package_only_inputs_match(" in verify_source


def test_linux_dispatch_exposes_fail_closed_reuse_only_mode():
    source = (
        ROOT / ".github/workflows/linux-native-qualification.yml"
    ).read_text(encoding="utf-8")
    assert "reuse_only:" in source
    assert "Enforce Linux package-only reuse before component compilation" in source
    guard = source.index(
        "Enforce Linux package-only reuse before component compilation"
    )
    component_build = source.index("Derive exact Linux worker component cache keys")
    assert guard < component_build
    assert "inputs.reuse_only == true" in source
    assert "steps.backend-bundle-stage.outcome != 'success'" in source

def test_legacy_bridge_rejects_helper_modified_after_input_capture(tmp_path, monkeypatch):
    current = _input_doc("x64")
    candidate = _producer_inputs(current)
    original_helper = Path(bundle.__file__).read_bytes()
    changed_helper = original_helper.replace(
        b"One-time, narrowly pinned migration",
        b"Modified, narrowly pinned migration",
        1,
    )
    assert changed_helper != original_helper
    changed_path = tmp_path / "native_backend_bundle_artifact.py"
    changed_path.write_bytes(changed_helper)
    monkeypatch.setattr(bundle, "__file__", str(changed_path))
    assert not bundle._approved_legacy_linux_package_only_inputs_match(
        current, candidate, **_kwargs("16840158652")
    )


def test_package_only_preparer_checks_live_runner_and_provider_policy():
    source = Path(bundle.__file__).read_text(encoding="utf-8")
    start = source.index("def prepare_package_only_inputs(")
    end = source.index("\ndef _validate_inputs(", start)
    implementation = source[start:end]
    assert "_validate_environment(" in implementation
    assert "current_environment != producer_environment" in implementation
    assert "_source_inventory(" in implementation
    assert "_approved_legacy_linux_package_only_inputs_match(" in implementation
    assert 'configuration.get("cuda_toolkit") != "13.5"' in implementation
    assert 'configuration.get("cuda_required") is not True' in implementation
    assert 'configuration.get("vulkan_required") is not True' in implementation
    assert 'configuration.get("cpu_fallback") is not True' in implementation
    assert 'toolchain.get("whisper_cpp_commit") != expected_whisper_commit' in implementation
    assert 'commands.add_parser("prepare-package-only")' in source


def test_package_only_stages_before_worker_toolchain_setup():
    workflow = (
        ROOT / ".github/workflows/linux-native-qualification.yml"
    ).read_text(encoding="utf-8")

    def step(name):
        marker = f"      - name: {name}\n"
        start = workflow.index(marker)
        end = workflow.find("\n      - name:", start + len(marker))
        return workflow[start:] if end < 0 else workflow[start:end]

    order = (
        "Find reusable Linux backend bundle from a prior qualification run",
        "Download reusable Linux backend bundle",
        "Prepare exact Linux package-only reuse inputs",
        "Verify and stage reusable Linux backend bundle",
        "Enforce Linux package-only reuse before component compilation",
        "Fetch and validate pinned whisper.cpp source",
        "Install CUDA 13.5 toolkit (no NVIDIA driver)",
        "Install Linux Vulkan build dependencies",
        "Capture Linux backend bundle build inputs",
        "Derive exact Linux worker component cache keys",
    )
    positions = [workflow.index(f"      - name: {name}\n") for name in order]
    assert positions == sorted(positions)

    for name in order[5:9]:
        conditions = [
            line.strip()
            for line in step(name).splitlines()
            if line.strip().startswith("if:")
        ]
        assert len(conditions) == 1, (name, conditions)
        assert "steps.backend-bundle-stage.outcome != 'success'" in conditions[0], (
            name, conditions
        )

    fetch_conditions = [
        line.strip()
        for line in step(order[5]).splitlines()
        if line.strip().startswith("if:")
    ]
    assert len(fetch_conditions) == 1, fetch_conditions
    assert "inputs.reuse_only != true" in fetch_conditions[0]

    assert "prepare-package-only" in step("Prepare exact Linux package-only reuse inputs")
    assert '--inputs "$RUNNER_TEMP/rdt-backend-bundle/reuse-inputs.json"' in step(
        "Verify and stage reusable Linux backend bundle"
    )

    assert workflow.index("Install native Linux build and audio dependencies") < positions[3]
    assert workflow.index("Generate deterministic English speech fixture") < positions[3]
    assert workflow.index("Install locked frontend dependencies") > positions[3]
    assert workflow.index("Build Linux Debian and signed AppImage artifacts (no publish)") > positions[3]
    assert workflow.index("Install Debian package in a clean native container and run real inference") > positions[3]


def test_package_only_miss_fails_before_any_worker_toolchain_setup():
    workflow = (
        ROOT / ".github/workflows/linux-native-qualification.yml"
    ).read_text(encoding="utf-8")
    guard = workflow.index("Enforce Linux package-only reuse before component compilation")
    for name in (
        "Fetch and validate pinned whisper.cpp source",
        "Install CUDA 13.5 toolkit (no NVIDIA driver)",
        "Install Linux Vulkan build dependencies",
        "Capture Linux backend bundle build inputs",
        "Derive exact Linux worker component cache keys",
    ):
        position = workflow.index(f"      - name: {name}\n")
        assert guard < position
    guard_block = workflow[guard:workflow.index(
        "\n      - name:", guard + len("Enforce Linux package-only reuse before component compilation")
    )]
    assert "inputs.reuse_only == true" in guard_block
    assert "steps.backend-bundle-stage.outcome != 'success'" in guard_block


def test_rejected_package_only_candidate_falls_back_only_for_normal_build():
    workflow = (
        ROOT / ".github/workflows/linux-native-qualification.yml"
    ).read_text(encoding="utf-8")

    def step_block(name):
        marker = "      - name: " + name
        start = workflow.index(marker)
        end = workflow.find("      - name:", start + len(marker))
        assert end >= 0, f"next workflow step not found after {name}"
        return workflow[start:end]

    prep = step_block("Prepare exact Linux package-only reuse inputs")
    assert "continue-on-error: true" in prep

    stage = step_block("Verify and stage reusable Linux backend bundle")
    assert "steps.backend-bundle-reuse-inputs.outcome == 'success'" in stage

    fetch = step_block("Fetch and validate pinned whisper.cpp source")
    assert "steps.backend-bundle-stage.outcome != 'success'" in fetch

    cuda = step_block("Install CUDA 13.5 toolkit (no NVIDIA driver)")
    assert "steps.backend-bundle-stage.outcome != 'success'" in cuda

    vulkan = step_block("Install Linux Vulkan build dependencies")
    assert "steps.backend-bundle-stage.outcome != 'success'" in vulkan

    capture = step_block("Capture Linux backend bundle build inputs")
    assert "steps.backend-bundle-stage.outcome != 'success'" in capture

    guard = step_block("Enforce Linux package-only reuse before component compilation")
    assert "inputs.reuse_only == true" in guard
    assert "steps.backend-bundle-stage.outcome != 'success'" in guard
