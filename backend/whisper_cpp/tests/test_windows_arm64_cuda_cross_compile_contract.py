from pathlib import Path
import re
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[3]


class WindowsArm64CudaCrossCompileContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = (ROOT / ".github/workflows/windows-arm64-installer.yml").read_text(encoding="utf-8")
        cls.cross_script = (ROOT / ".github/scripts/build-windows-arm64-cuda-worker.ps1").read_text(encoding="utf-8")
        cls.bundle = (ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1").read_text(encoding="utf-8")
        cls.artifact_helper = (ROOT / "rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py").read_text(encoding="utf-8")
        cls.stager = (ROOT / "backend/whisper_cpp/stage_cuda_runtime.py").read_text(encoding="utf-8")
        cls.redist_stager = (ROOT / "rdt_connect/scripts/stage_windows_arm64_cuda_redist.py").read_text(encoding="utf-8")
        cls.worker_cmake = (ROOT / "backend/whisper_cpp/worker/CMakeLists.txt").read_text(encoding="utf-8")

    def test_cross_worker_is_built_as_a_separate_x64_host_job(self):
        self.assertIn("build-cuda-arm64-worker:", self.workflow)
        self.assertIn("runs-on: windows-2022", self.workflow)
        self.assertIn("needs: [signing-preflight, build-cuda-arm64-worker]", self.workflow)
        self.assertIn("needs: [signing-preflight, build-cuda-arm64-worker]", self.workflow)
        self.assertIn("uses: actions/download-artifact@v8.0.2", self.workflow)
        self.assertIn("artifact-ids: ${{ steps.find-cuda-worker.outputs.artifact_id }}", self.workflow)
        self.assertIn("rdt-windows-arm64-cuda-worker", self.workflow)
        self.assertNotIn("gh run download", self.workflow)
        self.assertIn("actions/download-artifact@v8.0.2", self.workflow)
        self.assertIn("actions/upload-artifact@v7.0.2", self.workflow)
        self.assertIn("run-id: ${{ steps.find-cuda-worker.outputs.run_id }}", self.workflow)
        self.assertIn("github-token: ${{ github.token }}", self.workflow)
        self.assertIn("id: verify-cuda-worker", self.workflow)
        self.assertIn("if: steps.stage-cuda-worker.outcome != 'success' && inputs.allow_arm64_cuda_worker_build == true", self.workflow)
        self.assertIn("retention-days: 90", self.workflow)

    def test_arm64_cuda_reuse_is_default_and_fresh_build_requires_explicit_opt_in(self):
        from pathlib import Path
        import yaml

        project_root = Path(__file__).resolve().parents[3]
        installer_path = (
            project_root
            / ".github/workflows/windows-arm64-installer.yml"
        )
        coordinator_path = (
            project_root
            / ".github/workflows/windows-linux-native-qualification.yml"
        )

        installer_text = installer_path.read_text(encoding="utf-8")
        installer = yaml.load(installer_text, Loader=yaml.BaseLoader)

        expected_defaults = {
            "reuse_only": "true",
            "allow_arm64_cuda_worker_build": "false",
            "require_worker_component_cache_hits": "true",
        }

        for event in ("workflow_call", "workflow_dispatch"):
            with self.subTest(event=event):
                inputs = installer["on"][event]["inputs"]
                for name, expected in expected_defaults.items():
                    self.assertEqual(inputs[name]["default"], expected, name)

        # The actual CUDA build must remain opt-in. Keep the explicit opt-in
        # connected to the workflow's CUDA build/guard logic.
        self.assertIn("allow_arm64_cuda_worker_build", installer_text)
        self.assertIn("require_worker_component_cache_hits", installer_text)

        coordinator_text = coordinator_path.read_text(encoding="utf-8")
        coordinator = yaml.load(
            coordinator_text,
            Loader=yaml.BaseLoader,
        )
        coordinator_inputs = (
            coordinator["on"]["workflow_dispatch"]["inputs"]
        )
        self.assertEqual(
            coordinator_inputs["allow_arm64_cuda_worker_build"]["default"],
            "false",
        )
        arm64_job = coordinator["jobs"]["windows-arm64"]
        self.assertEqual(
            arm64_job["with"]["allow_arm64_cuda_worker_build"],
            "${{ inputs.allow_arm64_cuda_worker_build == true }}",
        )
        self.assertEqual(
            arm64_job["with"]["require_worker_component_cache_hits"],
            "true",
            "Coordinator must explicitly require exact worker cache hits.",
        )
        self.assertGreaterEqual(
            coordinator_text.count("allow_arm64_cuda_worker_build"),
            2,
            "Coordinator must declare and forward the explicit CUDA opt-in.",
        )

    def test_arm64_cuda_cross_build_has_six_hour_job_budget(self):
        lines = self.workflow.splitlines()
        job_header = "  build-cuda-arm64-worker:"
        self.assertIn(job_header, lines, "ARM64 CUDA worker job is missing.")

        job_start = lines.index(job_header)
        job_body = []

        for line in lines[job_start + 1:]:
            if line.strip():
                indent = len(line) - len(line.lstrip(" "))
                if indent <= 2:
                    break
            job_body.append(line)

        self.assertEqual(
            [
                line.strip()
                for line in job_body
                if line.strip().startswith("timeout-minutes:")
            ],
            ["timeout-minutes: 360"],
            "ARM64 CUDA worker must retain exactly one six-hour build budget.",
        )

    def test_nvidia_cross_toolchain_is_pinned_and_arm64_outputs_are_verified(self):
        for value in (
            "cuda_13.5.0_windows_x86_64.exe",
            "cuda_cross_arm64_13.5.0_windows.exe",
            "cudart_cross_13.5",
            "nvcc_cross_13.5",
            "cublas_cross_13.5",
            "lib/arm64",
            "Hostx64",
            "arm64",
            "verify_engine_checkout.py",
            "0xAA64",
            "Get-FileHash",
        ):
            self.assertIn(value, self.cross_script)

    def test_native_arm64_job_keeps_runtime_staging_and_uses_prebuilt_worker(self):
        runtime_start = self.workflow.index(
            "- name: Stage pinned native ARM64 CUDA runtime"
        )
        runtime_end = self.workflow.index(
            "- name: Package Windows ARM64 backend using verified prebuilt worker components",
            runtime_start,
        )
        runtime_step = self.workflow[runtime_start:runtime_end]
        self.assertIn("stage_windows_arm64_cuda_redist.py", runtime_step)
        self.assertIn("RDT_CUDA_RUNTIME_REDIST_MANIFEST_SHA256", runtime_step)
        self.assertNotIn("cuda_13.5.0_windows_arm64.exe", runtime_step)
        self.assertIn("cudart64_*.dll", self.redist_stager)
        self.assertIn("cublas64_*.dll", self.redist_stager)
        self.assertIn("cublasLt64_*.dll", self.redist_stager)
        self.assertIn("0xAA64", self.redist_stager)
        self.assertIn("nvcc.exe", self.redist_stager)
        self.assertIn("nvcuda.dll", self.redist_stager)
        self.assertIn("-PrebuiltCudaWorker", self.workflow)
        self.assertIn("-PrebuiltCudaWorkerManifest", self.workflow)
        self.assertIn("-RequireGpuWorker", self.workflow)

    def test_arm64_cuda_cross_build_requires_explicit_sass_and_single_ptx(self):
        inputs = (ROOT / ".github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1").read_text(encoding="utf-8")
        policy = (ROOT / "rdt_connect/scripts/cuda_architecture_policy.py").read_text(encoding="utf-8")
        self.assertIn("^[1-9][0-9]*-(real|virtual)$", inputs)
        self.assertIn("exactly one -virtual PTX target", inputs)
        self.assertIn("parse_cuda_architectures", self.artifact_helper)
        self.assertIn("cuda_architecture_policy.py", self.artifact_helper)
        self.assertIn("exactly one -virtual PTX target", policy)

    def test_bundle_packager_validates_and_stages_the_pinned_prebuilt_worker(self):
        for value in (
            "PrebuiltCudaWorker",
            "PrebuiltCudaWorkerManifest",
            "windows_arm64_cuda_worker_artifact.py",
            "verify-package",
            "CudaArchitectures",
            "SHA256",
            "RDT-CUDA-WORKER-PROVENANCE.json",
            "rdt_whisper_worker_cuda.exe",
        ):
            self.assertIn(value, self.bundle)
        # A cached CUDA component is reusable only after its provenance,
        # architecture, and SHA-256 have been verified. The compiler is
        # required only when neither verified prebuilt source is available.
        self.assertIn("windows_native_worker_component_artifact.py", self.bundle)
        self.assertIn("--expected-component $component", self.bundle)
        self.assertIn(
            "$verifiedPrebuiltWorkerPaths[$component] = $workerPath",
            self.bundle,
        )
        self.assertIn(
            "$hasVerifiedPrebuiltCudaWorker = $hasPrebuiltCudaWorker -or "
            "$verifiedPrebuiltWorkerPaths.ContainsKey('cuda')",
            self.bundle,
        )
        self.assertIn(
            "if ($EnableCuda -and -not $hasVerifiedPrebuiltCudaWorker)",
            self.bundle,
        )
        self.assertIn("Build-WorkerVariant -Variant 'cuda'", self.bundle)
        self.assertIn("0xAA64", self.artifact_helper)
        self.assertIn("cuda_architecture_policy.py", self.artifact_helper)
        self.assertIn("invalid RDT_CUDA_ARCHITECTURES SASS/PTX policy", self.artifact_helper)
        self.assertIn("verify-package", self.bundle)
        self.assertIn("--expected-repository $env:GITHUB_REPOSITORY", self.bundle)
        self.assertIn("--expected-ref $env:GITHUB_REF", self.bundle)

    def test_runtime_stager_searches_nested_bins_and_rejects_wrong_pe_architecture(self):
        self.assertIn("def read_pe_machine", self.stager)
        self.assertIn("cuda_bin.rglob", self.stager)
        self.assertIn("expected_machine", self.stager)
        self.assertIn("resolve_windows_dll(name, search_dirs, expected_machine)", self.stager)


    def test_ninja_cross_build_declares_arm64_target_architecture(self):
        for value in (
            "set(CMAKE_SYSTEM_NAME Windows)",
            "set(CMAKE_SYSTEM_PROCESSOR ARM64)",
            "-DCMAKE_TOOLCHAIN_FILE:FILEPATH=$toolchainPath",
            "-DCMAKE_SYSTEM_PROCESSOR:STRING=ARM64",
            "$cmakeCachePath = Join-Path $buildDir 'CMakeCache.txt'",
            "CMAKE_SYSTEM_PROCESSOR = 'ARM64'",
            "ARM64_CMAKE_TARGET_ARCHITECTURE=ARM64",
        ):
            self.assertIn(value, self.cross_script)

        self.assertIn(
            'CMAKE_SYSTEM_PROCESSOR MATCHES "^(ARM64|arm64|aarch64)$"',
            self.worker_cmake,
        )
        self.assertIn("set(GGML_NATIVE ON CACHE BOOL", self.worker_cmake)
        self.assertIn("set(GGML_MACHINE_SUPPORTS_fma ON CACHE BOOL", self.worker_cmake)


if __name__ == "__main__":
    unittest.main()


class WindowsArm64CudaArtifactHandoffContractTests(unittest.TestCase):
    def test_package_downloads_same_run_artifact_without_gh_cli(self):
        from pathlib import Path
        workflow = Path(".github/workflows/windows-arm64-installer.yml").read_text(encoding="utf-8")
        import re
        package_job_match = re.search(
            r"(?ms)^  package:\n(?P<body>.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)",
            workflow,
        )
        self.assertIsNotNone(package_job_match, "ARM64 package job missing")
        package_job = package_job_match.group("body")
        self.assertIn("uses: actions/checkout@v7.0.1", package_job)
        self.assertIn("uses: actions/download-artifact@v8.0.2", package_job)
        self.assertLess(
            package_job.index("uses: actions/checkout@v7.0.1"),
            package_job.index("uses: actions/download-artifact@v8.0.2"),
        )
        workflow = Path(".github/workflows/windows-arm64-installer.yml").read_text(
            encoding="utf-8"
        )
        package_match = re.search(r"(?ms)^  package:\s*\n(?P<package>.*?)(?=^  [A-Za-z0-9_-]+:\s*$|\Z)", workflow)
        self.assertIsNotNone(package_match)
        package = package_match.group("package")
        self.assertIn("uses: actions/download-artifact@v8.0.2", package)
        self.assertIn("artifact-ids: ${{ needs.build-cuda-arm64-worker.outputs.worker_artifact_id }}", package)
        self.assertIn("RDT_PREBUILT_CUDA_WORKER=$worker", package)
        self.assertIn("RDT_PREBUILT_CUDA_WORKER_MANIFEST=$manifest", package)
        self.assertNotIn("gh run download", package)
        self.assertIn(
            "name: rdt-windows-arm64-cuda-worker",
            workflow.split("  build-cuda-arm64-worker:", 1)[1].split(
                "  signing-preflight:", 1
            )[0],
        )

    def test_cross_build_uses_typed_arm64_cuda_cmake_paths_and_target(self):
        builder = Path(
            ".github/scripts/build-windows-arm64-cuda-worker.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn("-DCMAKE_CUDA_HOST_COMPILER:FILEPATH=$clPath", builder)
        self.assertIn("-DCUDAToolkit_LIBRARY_DIR:PATH=$cudaLib", builder)
        self.assertIn("-DCUDA_cublas_LIBRARY:FILEPATH=$cudaLib/cublas.lib", builder)
        self.assertIn("--target rdt_whisper_worker", builder)
        self.assertIn("Hostx64", builder)
        self.assertIn("arm64", builder)



    def test_package_uses_successful_producer_artifact_id_across_partial_reruns(self):
        workflow = Path(".github/workflows/windows-arm64-installer.yml").read_text(
            encoding="utf-8"
        )
        worker_match = re.search(
            r"(?ms)^  build-cuda-arm64-worker:\s*\n(?P<body>.*?)(?=^  [A-Za-z0-9_-]+:\s*$|\Z)",
            workflow,
        )
        self.assertIsNotNone(worker_match)
        worker_job = worker_match.group("body")
        self.assertIn(
            "worker_artifact_id: ${{ steps.upload-cuda-worker.outputs.artifact-id }}",
            worker_job,
        )
        self.assertIn("id: upload-cuda-worker", worker_job)

        package_match = re.search(
            r"(?ms)^  package:\s*\n(?P<body>.*?)(?=^  [A-Za-z0-9_-]+:\s*$|\Z)",
            workflow,
        )
        self.assertIsNotNone(package_match)
        package = package_match.group("body")
        self.assertIn(
            "artifact-ids: ${{ needs.build-cuda-arm64-worker.outputs.worker_artifact_id }}",
            package,
        )

        download_match = re.search(
            r"(?ms)^      - name: Download verified ARM64 CUDA worker artifact\s*\n"
            r"(?P<step>.*?)(?=^      - name:|\Z)",
            package,
        )
        self.assertIsNotNone(download_match)
        self.assertNotIn("github.run_attempt", download_match.group("step"))

class WindowsArm64CudaCrossRunReuseContractTests(unittest.TestCase):
    def test_cross_run_worker_reuse_is_validated_before_build_skip(self):
        workflow = Path(".github/workflows/windows-arm64-installer.yml").read_text(encoding="utf-8")
        build = workflow.split("  build-cuda-arm64-worker:", 1)[1].split("  signing-preflight:", 1)[0]
        for marker in (
            "actions: read",
            "prepare-windows-arm64-cuda-worker-inputs.ps1",
            "RDT_CUDA_ARCHITECTURES: ${{ vars.RDT_CUDA_ARCHITECTURES }}",
            "windows_arm64_cuda_worker_artifact.py select",
            "actions/download-artifact@v8.0.2",
            "artifact-ids: ${{ steps.find-cuda-worker.outputs.artifact_id }}",
            "id: verify-cuda-worker",
            "$helper verify",
            "--expected-attempt",
            "--expected-repository",
            "windows_arm64_cuda_worker_artifact.py record-reuse",
            "--source-attempt",
            "--repository $env:GITHUB_REPOSITORY",
            "if: steps.stage-cuda-worker.outcome != 'success'",
            "build-windows-arm64-cuda-worker.ps1",
            "retention-days: 90",
        ):
            self.assertIn(marker, build)
        self.assertIn("--expected-commit-sha '${{ steps.find-cuda-worker.outputs.commit_sha }}'", build)
        self.assertIn("--source-commit-sha '${{ steps.find-cuda-worker.outputs.commit_sha }}'", build)
        self.assertIn("--source-artifact-name '${{ steps.find-cuda-worker.outputs.artifact_name }}'", build)
        attempt_qualified_name = "rdt-windows-arm64-cuda-worker-${{ github.run_id }}-${{ github.run_attempt }}"
        self.assertEqual(workflow.count(attempt_qualified_name), 1)
        self.assertIn("--source-attempt", build)
        self.assertLess(build.index("$helper verify"),
                        build.index("if: steps.stage-cuda-worker.outcome != 'success'"))
        self.assertLess(build.index("actions/download-artifact@v8.0.2"),
                        build.index("$helper verify"))

    def test_reusable_workflow_caller_grants_only_required_artifact_read_scope(self):
        workflow = Path(".github/workflows/windows-linux-native-qualification.yml").read_text(encoding="utf-8")
        block = workflow.split("  windows-arm64:", 1)[1].split("  required-targets:", 1)[0]
        self.assertIn("actions: read", block)
        self.assertIn("contents: read", block)

    def test_component_manifest_binds_runner_toolchain_cuda_sources_and_binary(self):
        helper = Path("rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py").read_text(encoding="utf-8")
        for marker in (
            "image_version",
            "visual_studio_version",
            "cl_version",
            "cmake_version",
            "ninja_version",
            "cuda_installer_md5",
            "cuda_architectures",
            "source_files",
            "input_fingerprint_sha256",
            "0xAA64",
            "reuse_history",
        ):
            self.assertIn(marker, helper)
        self.assertNotIn("runner.release", helper)
