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

    def test_legacy_helper_workflow_pins_match_current_workflow_bytes(self):
        import hashlib
        helper = ARTIFACT_HELPER_PATH.read_text(encoding="utf-8")
        workflow_bytes = WORKFLOW_PATH.read_bytes()
        current_hash = hashlib.sha256(workflow_bytes).hexdigest()
        current_size = len(workflow_bytes)
        self.assertIn(current_hash, helper)
        self.assertRegex(
            helper,
            rf"(?m)^.*WORKFLOW.*SIZE.*=\s*{current_size}\b.*$",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
