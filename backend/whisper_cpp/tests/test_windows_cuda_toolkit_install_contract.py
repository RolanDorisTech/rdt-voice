import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class WindowsCudaToolkitInstallContractTests(unittest.TestCase):
    def test_download_artifact_uses_existing_release(self):
        arm = (ROOT / ".github/workflows/windows-arm64-installer.yml").read_text()
        self.assertIn("actions/download-artifact@v8.0.2", arm)
        cuda_download = arm.split(
            "- name: Download candidate ARM64 CUDA worker artifact", 1
        )[1].split("\n      - name:", 1)[0]
        self.assertIn("uses: actions/download-artifact@v8.0.2", cuda_download)
        bundle_download = arm.split(
            "- name: Download reusable Windows ARM64 backend bundle", 1
        )[1].split("\n      - name:", 1)[0]
        self.assertIn("uses: actions/download-artifact@v8.0.2", bundle_download)
        self.assertIn("actions/upload-artifact@v7.0.2", arm)

    def test_x64_installs_full_toolkit_and_verifies_nvcc(self):
        s = (ROOT / ".github/workflows/windows-x64-installer.yml").read_text()
        step = s.split("- name: Install CUDA 13.5 toolkit", 1)[1].split(
            "\n      - name:", 1
        )[0]
        self.assertIn("Start-Process -FilePath $installer", step)
        self.assertIn("-Wait -PassThru", step)
        args_line = next(line for line in step.splitlines() if "$installerArgs =" in line)
        for component in ("nvcc_13.5", "nvvm_13.5", "nvptxcompiler_13.5", "visual_studio_integration_13.5", "cudart_13.5", "cccl_13.5", "crt_13.5", "cublas_13.5", "cublas_dev_13.5"):
            self.assertIn(component, args_line)
        self.assertIn("$installerStartedAt", step)
        self.assertIn("rdt-cuda-installer-logs", step)
        workflow = (ROOT / ".github/workflows/windows-x64-installer.yml").read_text()
        self.assertIn("Upload CUDA installer diagnostics", workflow)
        self.assertIn("actions/upload-artifact@v7.0.2", workflow)
        self.assertIn("windows-x64-cuda-installer-diagnostics", workflow)
        self.assertIn("'nvcc_13.5'", step)
        self.assertIn("'cudart_13.5'", step)
        self.assertIn("'cccl_13.5'", step)
        self.assertIn("'crt_13.5'", step)
        self.assertIn("CUDA_INSTALLER_EXIT_CODE", step)
        install_start = step.index("$installerProcess = Start-Process")
        install_end = step.index("$defaultRoot =", install_start)
        installer_section = step[install_start:install_end]
        self.assertNotIn("if ($LASTEXITCODE -ne 0)", installer_section)
        self.assertIn(
            "if ($installerProcess.ExitCode -notin @(0, 3010))",
            installer_section,
        )
        self.assertIn("nvcc.exe", step)
        self.assertIn("CUDA_NVCC_PATH", step)
        self.assertIn("CUDA_PATH=$cudaRoot", step)

    def test_x64_toolchains_remain_available_for_prebuilt_component_packaging(self):
        workflow = (ROOT / ".github/workflows/windows-x64-installer.yml").read_text(encoding="utf-8")
        for name in (
            "Install pinned Windows x64 Vulkan SDK",
            "Install CUDA 13.5 toolkit (no NVIDIA driver)",
        ):
            step = workflow.split(f"- name: {name}", 1)[1].split("\n      - name:", 1)[0]
            self.assertIn("steps.backend-bundle-stage.outcome != 'success'", step, name)
            self.assertIn("inputs.reuse_only != true", step, name)
            self.assertNotIn("inputs.require_worker_component_cache_hits != true", step, name)
        for component in ("cpu", "cuda", "vulkan"):
            name = f"Build Windows x64 {component} worker only when cache is unavailable"
            step = workflow.split(f"- name: {name}", 1)[1].split("\n      - name:", 1)[0]
            self.assertIn("inputs.require_worker_component_cache_hits != true", step, name)

    def test_arm64_package_requires_runtime_not_compiler(self):
        workflow = (
            ROOT / ".github/workflows/windows-arm64-installer.yml"
        ).read_text(encoding="utf-8")
        step = workflow.split(
            "- name: Stage pinned native ARM64 CUDA runtime (no compiler or driver)",
            1
        )[1].split("\n      - name:", 1)[0]
        self.assertIn("stage_windows_arm64_cuda_redist.py", step)
        self.assertIn(
            "if: ${{ steps.backend-bundle-stage.outcome != 'success' }}",
            step,
        )
        self.assertNotIn("nvcc.exe", step.lower())
        self.assertNotIn("nvcc_13.5", step)


    def test_arm64_cross_build_error_interpolation_is_valid(self):
        script = (ROOT / ".github/scripts/build-windows-arm64-cuda-worker.ps1").read_text()
        self.assertIn("${FileName}: $($process.ExitCode)", script)
        self.assertNotIn("for $FileName: $($process.ExitCode)", script)


    def test_x64_reuse_stages_pinned_runtime_without_installing_compiler(self):
        workflow = (ROOT / ".github/workflows/windows-x64-installer.yml").read_text(encoding="utf-8")
        stage_name = "- name: Stage pinned native x64 CUDA runtime (no compiler or driver)"
        package_name = "- name: Package Windows x64 backend using verified prebuilt worker components"
        readiness_name = "- name: Require complete, independently verified Windows X64 worker set"
        self.assertLess(workflow.index(readiness_name), workflow.index(stage_name))
        self.assertLess(workflow.index(stage_name), workflow.index(package_name))
        step = workflow.split(stage_name, 1)[1].split("\n      - name:", 1)[0]
        self.assertIn("if: ${{ steps.backend-bundle-stage.outcome != 'success' && steps.worker_readiness.outcome == 'success' && inputs.reuse_only == true }}", step)
        self.assertIn("stage_windows_x64_cuda_redist.py", step)
        self.assertIn("RDT_CUDA_RUNTIME_REDIST_MANIFEST_SHA256", step)
        self.assertNotIn("nvcc.exe", step.lower())
        self.assertNotIn("cuda_13.5.0_windows_x86_64.exe", step)
        self.assertIn("CUDA_PATH=$cudaRoot", step)

        pins = workflow.split(
            "- name: Resolve pinned Windows x64 backend dependencies (metadata only)", 1
        )[1].split("\n      - name:", 1)[0]
        self.assertIn("$cudaRedistManifestSha256 = '7268daa3ce4520a92cbb0797b8fb6800db1ed12b2650b8ce09c7907786807bbf'", pins)
        self.assertIn("RDT_CUDA_RUNTIME_REDIST_MANIFEST_SHA256=$cudaRedistManifestSha256", pins)

        environment = (ROOT / "rdt_connect/scripts/native_backend_bundle_environment.py").read_text(encoding="utf-8")
        self.assertIn('"x64": "7268daa3ce4520a92cbb0797b8fb6800db1ed12b2650b8ce09c7907786807bbf"', environment)
        self.assertIn('toolchain["cuda_runtime_redist_manifest_sha256"] = redist_sha256', environment)
        self.assertIn("--cuda-runtime-redist-manifest-sha256 $env:RDT_CUDA_RUNTIME_REDIST_MANIFEST_SHA256", workflow)


class WindowsCudaInstallerDiagnosticsContractTests(unittest.TestCase):
    def test_cuda_13_5_component_ids_and_diagnostics_capture_are_preserved(self):
        from pathlib import Path

        repo_root = Path(__file__).resolve().parents[3]
        workflow = (
            repo_root / ".github/workflows/windows-x64-installer.yml"
        ).read_text(encoding="utf-8")

        expected_components = (
            "$installerArgs = @('-s', 'nvcc_13.5', 'nvvm_13.5', 'nvptxcompiler_13.5', 'visual_studio_integration_13.5', 'cudart_13.5', "
            "'cccl_13.5', 'crt_13.5', 'cublas_13.5', 'cublas_dev_13.5')"
        )
        self.assertIn(expected_components, workflow)
        for component in (
            "nvcc_13.5",
            "nvvm_13.5",
            "nvptxcompiler_13.5",
            "visual_studio_integration_13.5",
            "cudart_13.5",
            "cccl_13.5",
            "crt_13.5",
            "cublas_13.5",
            "cublas_dev_13.5",
        ):
            self.assertIn(f"'{component}'", workflow)

        self.assertIn("-RedirectStandardOutput $installerStdout", workflow)
        self.assertIn("-RedirectStandardError $installerStderr", workflow)
        self.assertIn("$installerStartedAt.AddHours(-24)", workflow)
        self.assertIn("$env:ProgramData\\NVIDIA Corporation", workflow)
        self.assertIn("$env:ProgramFiles\\NVIDIA Corporation\\Installer2", workflow)
        self.assertIn("cuda-installer-diagnostics.txt", workflow)
        self.assertIn("nvcc-install-layout.txt", workflow)
        self.assertLess(
            workflow.index("$cudaLogDirectory = Join-Path"),
            workflow.index("$installerArgs = @("),
        )
        self.assertNotIn("$installerArgs += '-loglevel:", workflow)
        self.assertIn(r'"$env:ProgramFiles\NVIDIA Corporation\Installer2\nvcc_13.5.*"', workflow)
        self.assertIn(
            r"^\.(log|txt|xml|json|nvi|nvx)$",
            workflow,
        )
        self.assertIn("CUDA_INSTALLER_LOG_FILES_FOUND", workflow)
        self.assertIn("CUDA_INSTALLER_LOG_FILES_COPIED", workflow)
        self.assertIn("if: always()", workflow)
        self.assertIn("actions/upload-artifact@v7.0.2", workflow)
        self.assertIn(
            "path: ${{ runner.temp }}/rdt-cuda-installer-logs/",
            workflow,
        )


def test_cuda_visual_studio_2026_integration_is_installed_and_verified():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    workflow = (
        root / ".github/workflows/windows-x64-installer.yml"
    ).read_text(encoding="utf-8")
    step = workflow.split(
        "- name: Install CUDA 13.5 toolkit",
        1,
    )[1].split("\n      - name:", 1)[0]

    assert "'visual_studio_integration_13.5'" in step
    assert "Microsoft.VisualStudio.Component.VC.Tools.x86.x64" in step
    assert "-version '[18.0,19.0)'" in step
    assert r"MSBuild\Microsoft\VC\v180\BuildCustomizations" in step
    assert "'CUDA 13.5.props'" in step
    assert "CUDA_VS_INTEGRATION_PROPS=" in step
    assert r'visual_studio_integration_13.5.*' in step


def test_cuda_installer_component_set_is_part_of_bundle_identity():
    import ast
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    workflow = (
        root / ".github/workflows/windows-x64-installer.yml"
    ).read_text(encoding="utf-8")
    step = workflow.split(
        "- name: Install CUDA 13.5 toolkit",
        1,
    )[1].split("\n      - name:", 1)[0]
    args_line = next(
        line for line in step.splitlines()
        if "$installerArgs =" in line
    )
    selected = re.findall(r"'([^']+)'", args_line)
    assert selected[0] == "-s"

    environment_source = (
        root / "rdt_connect/scripts/native_backend_bundle_environment.py"
    ).read_text(encoding="utf-8")
    syntax_tree = ast.parse(environment_source)
    component_assignment = next(
        node for node in ast.walk(syntax_tree)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name)
            and target.id == "WINDOWS_X64_CUDA_INSTALLER_COMPONENTS"
            for target in node.targets
        )
    )
    expected = list(ast.literal_eval(component_assignment.value))
    assert selected[1:] == expected
    assert (
        'toolchain["cuda_installer_components"] = '
        '";".join(WINDOWS_X64_CUDA_INSTALLER_COMPONENTS)'
    ) in environment_source


def test_windows_cuda_cmake_compiler_id_failure_preserves_diagnostics():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    script = (
        root / "rdt_connect/scripts/prepare-windows-bundle.ps1"
    ).read_text(encoding="utf-8")
    workflow = (
        root / ".github/workflows/windows-x64-installer.yml"
    ).read_text(encoding="utf-8")

    assert "CMakeConfigureLog.yaml" in script
    assert "CMakeError.log" in script
    assert "CMakeOutput.log" in script
    assert "CompilerIdCUDA" in script
    assert "$workerLogPrefix = if ($TargetArch -ieq 'ARM64')" in script
    assert "'rdt-x64-worker'" in script
    assert "'rdt-ARM64-worker'" in script
    assert 'Join-Path $runnerTemp "$workerLogPrefix-$Variant-cmake.log"' in script
    assert 'Join-Path $runnerTemp "$workerLogPrefix-$Variant-cmake-diagnostics"' in script
    assert "Get-Content -LiteralPath $sourcePath -Raw" in script
    assert "rdt-x64-worker-*.log" in workflow


def test_cuda_nvvm_component_installs_cicc_before_native_build():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    workflow = (
        root / ".github/workflows/windows-x64-installer.yml"
    ).read_text(encoding="utf-8")
    environment = (
        root / "rdt_connect/scripts/native_backend_bundle_environment.py"
    ).read_text(encoding="utf-8")

    assert "'nvvm_13.5'" in workflow
    assert "'nvptxcompiler_13.5'" in workflow
    assert r'Installer2\nvptxcompiler_13.5.*' in workflow
    assert '"nvptxcompiler_13.5"' in environment
    assert r'Installer2\nvvm_13.5.*' in workflow
    assert r"Join-Path $cudaRoot 'nvvm\bin\cicc.exe'" in workflow
    assert "CUDA_NVVM_COMPILER=" in workflow
    assert '"nvvm_13.5"' in environment


def test_windows_cmake_diagnostic_folders_are_uploaded_for_both_architectures():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    configurations = (
        (
            ".github/workflows/windows-x64-installer.yml",
            "rdt-x64-worker",
        ),
        (
            ".github/workflows/windows-arm64-installer.yml",
            "rdt-ARM64-worker",
        ),
    )

    for relative_path, prefix in configurations:
        workflow_text = (
            root / relative_path
        ).read_text(encoding="utf-8")

        log_path = f"${{{{ runner.temp }}}}/{prefix}-*.log"
        diagnostics_path = (
            f"${{{{ runner.temp }}}}/{prefix}-*-cmake-diagnostics/**"
        )

        log_count = workflow_text.count(log_path)
        diagnostics_count = workflow_text.count(diagnostics_path)

        assert log_count >= 2
        assert diagnostics_count == log_count

# Expose module-level contract functions to native unittest discovery.
import unittest as _rdt_unittest_discovery

def load_tests(loader, standard_tests, pattern):
    for _rdt_test_function in (
        test_cuda_visual_studio_2026_integration_is_installed_and_verified,
        test_cuda_installer_component_set_is_part_of_bundle_identity,
        test_windows_cuda_cmake_compiler_id_failure_preserves_diagnostics,
        test_cuda_nvvm_component_installs_cicc_before_native_build,
        test_windows_cmake_diagnostic_folders_are_uploaded_for_both_architectures,
    ):
        standard_tests.addTest(
            _rdt_unittest_discovery.FunctionTestCase(
                _rdt_test_function,
                description=_rdt_test_function.__name__,
            )
        )
    return standard_tests
