from __future__ import annotations

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = ROOT / ".github/workflows/linux-native-qualification.yml"
ARTIFACT_HELPER_PATH = ROOT / "rdt_connect/scripts/native_backend_bundle_artifact.py"


class LinuxAppImageCudaRuntimeWorkflowTests(unittest.TestCase):
    def test_cuda_runtime_setup_is_after_bundle_stage_and_before_appimage_build(self):
        workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
        stage = "- name: Verify and stage reusable Linux backend bundle"
        runtime = "- name: Ensure CUDA 13.5 runtime is available for AppImage bundling"
        package = "- name: Build Linux Debian and signed AppImage artifacts (no publish)"
        self.assertIn(stage, workflow)
        self.assertIn(runtime, workflow)
        self.assertIn(package, workflow)
        self.assertLess(workflow.index(stage), workflow.index(runtime))
        self.assertLess(workflow.index(runtime), workflow.index(package))

    def test_runtime_step_installs_only_cuda_runtime_and_handles_both_linux_arches(self):
        workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
        start = workflow.index("- name: Ensure CUDA 13.5 runtime is available for AppImage bundling")
        end = workflow.index("- name: Build Linux Debian and signed AppImage artifacts (no publish)", start)
        step = workflow[start:end]
        self.assertIn("ubuntu2404/${NVIDIA_REPO_ARCH}/cuda-keyring_1.1-1_all.deb", step)
        self.assertIn('NVIDIA_REPO_ARCH="x86_64"', step)
        self.assertIn('NVIDIA_REPO_ARCH="sbsa"', step)
        self.assertIn('CUDA_TARGET_ARCH="sbsa"', step)
        self.assertIn('EXPECTED_ELF_MACHINE="AArch64"', step)
        self.assertIn("sudo env DEBIAN_FRONTEND=noninteractive apt-get install --yes --no-install-recommends cuda-cudart-13-5", step)
        self.assertNotIn("cuda-runtime-13-5", step)
        self.assertNotIn("cuda-drivers", step)
        self.assertNotIn("cuda-toolkit-13-5", step)

    def test_runtime_step_validates_architecture_soname_and_rejects_stubs(self):
        workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
        start = workflow.index("- name: Ensure CUDA 13.5 runtime is available for AppImage bundling")
        end = workflow.index("- name: Build Linux Debian and signed AppImage artifacts (no publish)", start)
        step = workflow[start:end]
        self.assertIn("readelf -h", step)
        self.assertIn("readelf -d", step)
        self.assertIn('"$EXPECTED_ELF_MACHINE"', step)
        self.assertIn('"libcudart.so.13"', step)
        self.assertIn("! -path '*/stubs/*'", step)

    def test_runtime_directory_is_exported_to_future_packaging_step(self):
        workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
        start = workflow.index("- name: Ensure CUDA 13.5 runtime is available for AppImage bundling")
        end = workflow.index("- name: Build Linux Debian and signed AppImage artifacts (no publish)", start)
        step = workflow[start:end]
        self.assertIn('CUDA_BUNDLE_RUNTIME_DIR="$BACKEND_RESOURCE_DIR/cuda-runtime"', step)
        self.assertIn('LD_LIBRARY_PATH=%s\\n', step)
        self.assertIn("$CUDA_BUNDLE_RUNTIME_DIR:$CUDA_RUNTIME_DIR", step)
        self.assertIn('>> "$GITHUB_ENV"', step)
        self.assertIn('ldd "$CUDA_WORKER"', step)
        self.assertIn('cuda-runtime-manifest.json', step)
        self.assertIn('libcublas.so.13', step)
        self.assertIn('libcudart.so.13', step)
        self.assertIn(r'libcuda\.so', step)

    def test_cuda_runtime_is_verified_in_both_final_package_formats(self):
        workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
        self.assertIn('DEB_CUDA_RUNTIME_DIR="$DEB_ARCHIVE_BACKEND_DIR/cuda-runtime"', workflow)
        self.assertIn('DEB_ARCHIVE_CUDA_RUNTIME_CLOSURE=PASS', workflow)
        self.assertIn('APPIMAGE_CUDA_RUNTIME_CLOSURE=PASS', workflow)
        self.assertIn('CUDA_DEBIAN_RUNTIME_MANIFEST=PASS', workflow)
        self.assertIn('APPIMAGE_CUDA_RUNTIME_MANIFEST=PASS', workflow)
        self.assertIn('all files, hashes, licenses', workflow)
        self.assertIn('APPIMAGE_CUDA_RUNTIME_DIR="$APPIMAGE_OPENMP_BACKEND_DIR/cuda-runtime"', workflow)
        self.assertIn('libcudart.so.13', workflow)
        self.assertIn('libcublas.so.13', workflow)

    def test_appimage_cuda_manifest_accounts_for_linuxdeploy_elf_rpath_rewrites(self):
        workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
        deb_start = workflow.index('DEB_CUDA_RUNTIME_DIR="$DEB_ARCHIVE_BACKEND_DIR/cuda-runtime"')
        app_start = workflow.index('APPIMAGE_CUDA_RUNTIME_DIR="$APPIMAGE_OPENMP_BACKEND_DIR/cuda-runtime"')
        app_end = workflow.index('\n          PY_CUDA_APPIMAGE\n', app_start)
        deb_block = workflow[deb_start:app_start]
        app_block = workflow[app_start:app_end]
        self.assertIn('record.get("sha256") != hashlib.sha256(path.read_bytes()).hexdigest()', deb_block)
        self.assertIn('file_bytes[:4] != b"\\x7fELF"', app_block)
        self.assertIn('data/license hash/size mismatch', app_block)
        self.assertIn('["readelf", "-h", str(path)]', app_block)
        self.assertIn('["readelf", "-d", str(path)]', app_block)
        self.assertIn('expected_machine', app_block)
        self.assertIn('soname_match', app_block)
        self.assertIn('"$ORIGIN"', app_block)
        self.assertNotIn('CUDA AppImage runtime manifest hash/size mismatch', app_block)

    def test_legacy_helper_workflow_pin_remains_stale_and_fails_closed(self):
        import hashlib
        import re

        helper = ARTIFACT_HELPER_PATH.read_text(encoding="utf-8")
        workflow_bytes = (
            WORKFLOW_PATH.read_bytes()
            .replace(b"\\r\\n", b"\\n")
            .replace(b"\\r", b"\\n")
        )
        current_hash = hashlib.sha256(workflow_bytes).hexdigest()
        current_size = len(workflow_bytes)

        pinned_hash_match = re.search(
            r'(?m)^LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SHA256 = "([0-9a-f]{64})"$',
            helper,
        )
        pinned_size_match = re.search(
            r"(?m)^LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SIZE = ([0-9]+)$",
            helper,
        )
        self.assertIsNotNone(pinned_hash_match)
        self.assertIsNotNone(pinned_size_match)

        pinned_identity = (
            pinned_hash_match.group(1),
            int(pinned_size_match.group(1)),
        )
        self.assertEqual(
            pinned_identity,
            (
                "f5b57535a5a3061c45f4e57810fe3d7b019d5c34ba04b601302bdd760f24d505",
                126219,
            ),
        )
        self.assertNotEqual(
            (current_hash, current_size),
            pinned_identity,
            "Workflow drift must leave the one-time Linux migration fail-closed.",
        )

    def test_legacy_helper_self_digest_is_stable_across_windows_crlf_checkout(self):
        import runpy
        from pathlib import Path

        helper_path = (
            Path(__file__).resolve().parents[3]
            / "rdt_connect/scripts/native_backend_bundle_artifact.py"
        )
        helper_module = runpy.run_path(str(helper_path))
        helper_source = helper_path.read_bytes()
        windows_checkout = helper_source.replace(b"\n", b"\r\n")

        digest_function = helper_module["_legacy_helper_source_sha256"]
        expected_digest = helper_module["LEGACY_LINUX_PACKAGE_ONLY_HELPER_SHA256"]
        self.assertEqual(digest_function(helper_source), expected_digest)
        self.assertEqual(digest_function(windows_checkout), expected_digest)



    def test_legacy_package_only_fingerprint_files_use_lf_checkout_policy(self):
        attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        rules = set(attributes.splitlines())
        for path in (
            ".github/workflows/actions.lock",
            ".github/workflows/linux-native-qualification.yml",
            "rdt_connect/scripts/native_backend_bundle_artifact.py",
        ):
            self.assertIn(f"/{path} text eol=lf", rules)

if __name__ == "__main__":
    unittest.main(verbosity=2)
class TestLinuxCudaWorkerRuntimePathContract:
    @staticmethod
    def workflow_text():
        from pathlib import Path

        for parent in Path(__file__).resolve().parents:
            candidate = parent / ".github/workflows/linux-native-qualification.yml"
            if candidate.is_file():
                return candidate.read_text(encoding="utf-8")
        raise AssertionError("Repository workflow file was not found.")

    def test_overlay_runs_after_bundle_staging_and_before_package_build(self):
        workflow = self.workflow_text()
        stage = workflow.index("- name: Verify and stage reusable Linux backend bundle")
        runtime = workflow.index("- name: Ensure CUDA 13.5 runtime is available for AppImage bundling")
        overlay = workflow.index("- name: Patch staged Linux CUDA worker runtime search path")
        package = workflow.index("- name: Build Linux Debian and signed AppImage artifacts (no publish)")
        upload = workflow.index("- name: Upload Linux CUDA worker runtime-path overlay provenance")
        assert stage < runtime < overlay < package < upload

    def test_overlay_preserves_relative_paths_and_existing_dynamic_tag(self):
        workflow = self.workflow_text()
        start = workflow.index("- name: Patch staged Linux CUDA worker runtime search path")
        end = workflow.find("\n      - name:", start + 1)
        step = workflow[start:] if end < 0 else workflow[start:end]

        required = (
            r'RDT_CUDA_ORIGIN_PREFIX="\$ORIGIN"',
            'RDT_CUDA_RELATIVE_LIB="${RDT_CUDA_ORIGIN_PREFIX}/lib"',
            'RDT_CUDA_RELATIVE_RUNTIME="${RDT_CUDA_ORIGIN_PREFIX}/cuda-runtime"',
            "patchelf --print-rpath",
            "patchelf --print-needed",
            "patchelf --force-rpath --set-rpath",
            "BEGIN RDT_CUDA_WORKER_RPATH_NORMALIZATION",
            "END RDT_CUDA_WORKER_RPATH_NORMALIZATION",
            "/usr/local/cuda-[0-9]*",
            "unsupported absolute CUDA worker RPATH entry",
            "host_toolkit_rpath_entries_removed",
            "readelf -d",
            "env -u LD_LIBRARY_PATH ldd",
            "libcudart.so.13",
            "libcublas.so.13",
            "libcuda.so.1",
            "libgomp.so.1",
            "RDT_LINUX_CUDA_WORKER_RPATH_OVERLAY=PASS",
        )
        for value in required:
            assert value in step, f"Missing CUDA worker overlay contract: {value}"

        assert 'staged_worker_sha256_before_overlay' in step
        assert 'packaged_worker_sha256_after_overlay' in step
        assert 'dynamic_tag_preserved' in step

    def test_cuda_runtime_symlinks_cannot_escape_private_runtime_directory(self):
        workflow = self.workflow_text()
        start = workflow.index("- name: Patch staged Linux CUDA worker runtime search path")
        end = workflow.find("\n      - name:", start + 1)
        step = workflow[start:] if end < 0 else workflow[start:end]

        assert 'RDT_CUDA_LIBRARY_REALPATH="$(realpath "$RDT_CUDA_LIBRARY_PATH")"' in step
        assert '"$RDT_CUDA_RUNTIME_DIR"/*)' in step
        assert "CUDA runtime symlink escapes its private directory" in step

    def test_missing_driver_is_the_only_allowed_unresolved_cuda_worker_library(self):
        workflow = self.workflow_text()
        start = workflow.index("- name: Patch staged Linux CUDA worker runtime search path")
        end = workflow.find("\n      - name:", start + 1)
        step = workflow[start:] if end < 0 else workflow[start:end]

        assert r"libcuda\.so\.1" in step
        assert "libcudart.so.13" in step
        assert "libcublas.so.13" in step
        assert "libgomp.so.1" in step
        assert "LD_LIBRARY_PATH unset" in step
        assert "find \"$RDT_CUDA_RESOURCE_DIR\"" in step
        assert "-name 'libcuda.so*'" in step

    def test_clean_debian_install_allows_only_missing_nvidia_driver_for_cuda_worker(self):
        workflow = self.workflow_text()
        step_start = workflow.index(
            "- name: Install Debian package in a clean native container and run real inference"
        )
        step_end = workflow.find("\n      - name:", step_start + 1)
        install_step = workflow[step_start:] if step_end < 0 else workflow[step_start:step_end]

        assert 'if find "$BACKEND_DIR"' in install_step
        assert '-name "libcuda.so*"' in install_step
        assert 'env -u LD_LIBRARY_PATH ldd "$binary"' in install_step
        assert 'if [[ "$binary" == "$BACKEND_DIR/rdt_whisper_worker_cuda" ]]; then' in install_step
        expected_driver_filter = 'grep -vE "^[[:space:]]*libcuda\\.so\\.1[[:space:]]+=>" '
        assert expected_driver_filter in install_step
        assert "for CUDA_RUNTIME_LIBRARY in libcudart.so.13 libcublas.so.13;" in install_step
        assert 'grep -Fq "$CUDA_RUNTIME_PATH" <<<"$LDD_OUT"' in install_step
        assert 'if [[ -n "$UNRESOLVED_OUT" ]]; then' in install_step

    def test_overlay_provenance_is_uploaded_for_90_days(self):
        workflow = self.workflow_text()
        start = workflow.index("- name: Upload Linux CUDA worker runtime-path overlay provenance")
        end = workflow.find("\n      - name:", start + 1)
        step = workflow[start:] if end < 0 else workflow[start:end]

        assert "actions/upload-artifact@v7.0.2" in step
        assert "retention-days: 90" in step
        assert "rdt-linux-cuda-worker-rpath-overlay" in step
        assert "steps.linux_cuda_worker_rpath.outcome == 'success'" in step


def test_linux_cuda_overlay_generates_literal_origin_prefix():
    import re
    import subprocess
    from pathlib import Path

    repository_root = Path(__file__).resolve().parents[3]
    workflow_source = (
        repository_root
        / ".github/workflows/linux-native-qualification.yml"
    ).read_text(encoding="utf-8")

    assignments = [
        line.strip()
        for line in workflow_source.splitlines()
        if re.match(r"^\s*RDT_CUDA_ORIGIN_PREFIX=", line)
    ]
    assert assignments == [r'RDT_CUDA_ORIGIN_PREFIX="\$ORIGIN"']

    # Execute the actual assignment extracted from the workflow, not a
    # separately hard-coded approximation of the production command.
    script = "\n".join((
        "set -euo pipefail",
        assignments[0],
        'printf "%s" "$RDT_CUDA_ORIGIN_PREFIX"',
    ))
    result = subprocess.run(
        ["/bin/bash", "-c", script],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout == "$ORIGIN"


def test_cuda_worker_rpath_normalizer_removes_host_toolkit_and_rejects_other_absolute_paths():
    import shlex
    import subprocess

    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    step_start = workflow.index(
        "- name: Patch staged Linux CUDA worker runtime search path"
    )
    step_end = workflow.find("\n      - name:", step_start + 1)
    step = workflow[step_start:] if step_end < 0 else workflow[step_start:step_end]

    begin_marker = "# BEGIN RDT_CUDA_WORKER_RPATH_NORMALIZATION"
    end_marker = "# END RDT_CUDA_WORKER_RPATH_NORMALIZATION"
    begin = step.index(begin_marker)
    end = step.index(end_marker, begin) + len(end_marker)
    normalizer = step[begin:end]

    def run_normalizer(before, dynamic_tag="RUNPATH"):
        script = "\n".join((
            "set -euo pipefail",
            r'RDT_CUDA_ORIGIN_PREFIX="\$ORIGIN"',
            r'RDT_CUDA_ORIGIN_BRACED="\${ORIGIN}"',
            'RDT_CUDA_RELATIVE_LIB="${RDT_CUDA_ORIGIN_PREFIX}/lib"',
            'RDT_CUDA_RELATIVE_RUNTIME="${RDT_CUDA_ORIGIN_PREFIX}/cuda-runtime"',
            "RDT_CUDA_DYNAMIC_TAG=" + shlex.quote(dynamic_tag),
            'RDT_CUDA_WORKER_PATH="/tmp/rdt-cuda-worker-test"',
            "patchelf() { printf 'PATCHELF_ARGS=%s\\n' \"$*\"; }",
            "RDT_CUDA_WORKER_RPATH_BEFORE=" + shlex.quote(before),
            normalizer,
            'printf "RPATH=%s\\n" "$RDT_CUDA_WORKER_RPATH_AFTER"',
            'printf "REMOVED=%s\\n" "${RDT_CUDA_HOST_TOOLKIT_RPATH_REMOVED[*]}"',
            'printf "CHANGED=%s\\n" "$RDT_CUDA_WORKER_RPATH_CHANGED"',
        ))
        return subprocess.run(
            ["/bin/bash", "-c", script],
            capture_output=True,
            text=True,
            check=False,
        )

    # Reproduce the actual ARM64 runner's absolute CUDA toolkit path.
    result = run_normalizer(
        "/usr/local/cuda-13.5/lib64:"
        "/usr/local/cuda-13.5/targets/sbsa-linux/lib:"
        "$ORIGIN/lib:$ORIGIN/plugins"
    )
    assert result.returncode == 0, result.stderr
    assert "RPATH=$ORIGIN/lib:$ORIGIN/plugins:$ORIGIN/cuda-runtime" in result.stdout
    assert (
        "REMOVED=/usr/local/cuda-13.5/lib64 "
        "/usr/local/cuda-13.5/targets/sbsa-linux/lib"
    ) in result.stdout
    assert "CHANGED=1" in result.stdout
    assert (
        "PATCHELF_ARGS=--set-rpath "
        "$ORIGIN/lib:$ORIGIN/plugins:$ORIGIN/cuda-runtime "
        "/tmp/rdt-cuda-worker-test"
    ) in result.stdout

    # Preserve DT_RPATH instead of silently converting it to DT_RUNPATH.
    forced_rpath = run_normalizer(
        "/usr/local/cuda-13.5/lib64:$ORIGIN/lib",
        dynamic_tag="RPATH",
    )
    assert forced_rpath.returncode == 0, forced_rpath.stderr
    assert (
        "PATCHELF_ARGS=--force-rpath --set-rpath "
        "$ORIGIN/lib:$ORIGIN/cuda-runtime /tmp/rdt-cuda-worker-test"
    ) in forced_rpath.stdout

    # Do not duplicate a runtime path that already exists.
    existing_runtime = run_normalizer(
        "/usr/local/cuda-13.5/targets/sbsa-linux/lib:"
        "$ORIGIN/lib:$ORIGIN/cuda-runtime"
    )
    assert existing_runtime.returncode == 0, existing_runtime.stderr
    assert "RPATH=$ORIGIN/lib:$ORIGIN/cuda-runtime" in existing_runtime.stdout

    # An unrelated absolute path must fail closed.
    unsafe = run_normalizer("/opt/cuda/lib:$ORIGIN/lib")
    assert unsafe.returncode != 0
    assert "unsupported absolute CUDA worker RPATH entry: /opt/cuda/lib" in unsafe.stderr

    # Empty search entries are unsafe and must also fail closed.
    malformed = run_normalizer("/usr/local/cuda-13.5/lib64:::$ORIGIN/lib")
    assert malformed.returncode != 0
    assert "empty search entry" in malformed.stderr



def test_package_only_reuse_accepts_compatible_hosted_runner_image_refresh(monkeypatch):
    import importlib.util
    import sys

    import pytest

    repo_root = Path(__file__).resolve().parents[3]
    helper_path = repo_root / "rdt_connect/scripts/native_backend_bundle_artifact.py"
    spec = importlib.util.spec_from_file_location(
        "rdt_bundle_artifact_runner_compatibility_test",
        helper_path,
    )
    assert spec is not None and spec.loader is not None
    helper_module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = helper_module
    spec.loader.exec_module(helper_module)

    producer_runner = {
        "runner_os": "Linux",
        "runner_arch": "ARM64",
        "image_os": "ubuntu24",
        "image_version": "20261215.1",
        "release": "6.8.0-producer",
        "libc": "glibc 2.39",
    }
    live_runner = {
        "runner_os": "Linux",
        "runner_arch": "ARM64",
        "image_os": "ubuntu24",
        "image_version": "20261216.1",
        "release": "6.8.0-newer",
        "libc": "glibc 2.40",
    }
    monkeypatch.setattr(
        helper_module,
        "_runner_identity",
        lambda: live_runner,
    )

    producer_environment = {
        "runner": producer_runner,
        "toolchain": {"nvcc": "Cuda compilation tools, release 13.5"},
        "configuration": {"target": "linux-ARM64"},
    }
    prepared = helper_module._validate_environment(
        producer_environment,
        "linux",
        "ARM64",
        allow_compatible_package_reuse_runner=True,
    )

    # The old producer environment is retained byte-for-byte in the fingerprint.
    assert prepared["runner"] == producer_runner
    assert prepared["toolchain"] == producer_environment["toolchain"]
    assert prepared["configuration"] == producer_environment["configuration"]
    assert prepared["runner"] != live_runner

    # The ordinary build-input path remains tied to the current runner.
    current_build_environment = helper_module._validate_environment(
        producer_environment,
        "linux",
        "ARM64",
    )
    assert current_build_environment["runner"] == live_runner


def test_package_only_reuse_rejects_incompatible_runner_abi(monkeypatch):
    import importlib.util
    import sys

    import pytest

    repo_root = Path(__file__).resolve().parents[3]
    helper_path = repo_root / "rdt_connect/scripts/native_backend_bundle_artifact.py"
    spec = importlib.util.spec_from_file_location(
        "rdt_bundle_artifact_runner_abi_rejection_test",
        helper_path,
    )
    assert spec is not None and spec.loader is not None
    helper_module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = helper_module
    spec.loader.exec_module(helper_module)

    producer_runner = {
        "runner_os": "Linux",
        "runner_arch": "ARM64",
        "image_os": "ubuntu24",
        "image_version": "20261215.1",
        "release": "6.8.0-producer",
        "libc": "glibc 2.40",
    }
    producer_environment = {
        "runner": producer_runner,
        "toolchain": {"nvcc": "Cuda compilation tools, release 13.5"},
        "configuration": {"target": "linux-ARM64"},
    }

    incompatible_runners = (
        {
            **producer_runner,
            "image_version": "20261216.1",
            "release": "6.8.0-newer",
            "libc": "glibc 2.39",
        },
        {
            **producer_runner,
            "image_os": "ubuntu22",
        },
        {
            **producer_runner,
            "runner_arch": "X64",
        },
        {
            **producer_runner,
            "libc": "musl 1.2.5",
        },
    )

    for live_runner in incompatible_runners:
        monkeypatch.setattr(
            helper_module,
            "_runner_identity",
            lambda runner=live_runner: runner,
        )
        with pytest.raises(helper_module.BundleArtifactError):
            helper_module._validate_environment(
                producer_environment,
                "linux",
                "ARM64",
                allow_compatible_package_reuse_runner=True,
            )
def test_package_only_reuse_rejects_incompatible_runner_abi(monkeypatch):
    import importlib.util
    import sys

    import pytest

    repo_root = Path(__file__).resolve().parents[3]
    helper_path = repo_root / "rdt_connect/scripts/native_backend_bundle_artifact.py"
    spec = importlib.util.spec_from_file_location(
        "rdt_bundle_artifact_runner_abi_rejection_test",
        helper_path,
    )
    assert spec is not None and spec.loader is not None
    helper_module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = helper_module
    spec.loader.exec_module(helper_module)

    producer_runner = {
        "runner_os": "Linux",
        "runner_arch": "ARM64",
        "image_os": "ubuntu24",
        "image_version": "20261215.1",
        "release": "6.8.0-producer",
        "libc": "glibc 2.40",
    }
    producer_environment = {
        "runner": producer_runner,
        "toolchain": {"nvcc": "Cuda compilation tools, release 13.5"},
        "configuration": {"target": "linux-ARM64"},
    }

    incompatible_runners = (
        {
            **producer_runner,
            "image_version": "20261216.1",
            "release": "6.8.0-newer",
            "libc": "glibc 2.39",
        },
        {
            **producer_runner,
            "image_os": "ubuntu22",
        },
        {
            **producer_runner,
            "runner_arch": "X64",
        },
        {
            **producer_runner,
            "libc": "musl 1.2.5",
        },
    )

    for live_runner in incompatible_runners:
        monkeypatch.setattr(
            helper_module,
            "_runner_identity",
            lambda runner=live_runner: runner,
        )
        with pytest.raises(helper_module.BundleArtifactError):
            helper_module._validate_environment(
                producer_environment,
                "linux",
                "ARM64",
                allow_compatible_package_reuse_runner=True,
            )

    missing_producer_release = dict(producer_runner)
    del missing_producer_release["release"]
    with pytest.raises(helper_module.BundleArtifactError, match="release"):
        helper_module._validate_package_reuse_runner_compatibility(
            missing_producer_release,
            producer_runner,
            "linux",
            "ARM64",
        )

    missing_live_release = dict(producer_runner)
    del missing_live_release["release"]
    with pytest.raises(helper_module.BundleArtifactError, match="release"):
        helper_module._validate_package_reuse_runner_compatibility(
            producer_runner,
            missing_live_release,
            "linux",
            "ARM64",
        )
