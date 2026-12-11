from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/windows-x64-installer.yml"


class WindowsX64CudaInstallerDiscoveryContractTests(unittest.TestCase):
    def test_default_nvcc_path_is_checked_before_recursive_fallback(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        start_marker = "- name: Install CUDA 13.5 toolkit (no NVIDIA driver)"
        end_marker = "- name: Upload CUDA installer diagnostics"

        start = source.index(start_marker)
        end = source.index(end_marker, start + len(start_marker))
        step = source[start:end]

        self.assertIn("$nvcc = $null", step)
        self.assertIn(
            r"$defaultRoot = Join-Path $env:ProgramFiles 'NVIDIA GPU Computing Toolkit\CUDA\v13.5'",
            step,
        )
        self.assertIn("$roots = @($env:CUDA_PATH", step)
        self.assertIn(
            "Test-Path -LiteralPath $candidateNvcc -PathType Leaf",
            step,
        )
        self.assertIn(
            r"$defaultNvcc = Join-Path $defaultRoot 'bin\nvcc.exe'",
            step,
        )
        self.assertIn(
            "Test-Path -LiteralPath $defaultNvcc -PathType Leaf",
            step,
        )
        self.assertIn(
            'Write-Host "CUDA_NVCC_DEFAULT_PATH_EXISTS=$defaultNvccExists"',
            step,
        )
        self.assertIn("if ($defaultNvccExists) {", step)
        self.assertIn(
            "Get-ChildItem -LiteralPath $candidate -Filter 'nvcc.exe' "
            "-File -Recurse -Force -ErrorAction SilentlyContinue",
            step,
        )
        self.assertIn("$nvccOutput = & $nvcc --version", step)
        self.assertIn(r"release 13\.5", step)

        default_root_init = step.index("$defaultRoot = Join-Path")
        roots_init = step.index("$roots = @(")
        nvcc_init = step.index("$nvcc = $null")
        default_check = step.index("Test-Path -LiteralPath $defaultNvcc")
        candidate_check = step.index(
            "Test-Path -LiteralPath $candidateNvcc -PathType Leaf"
        )
        recursive_fallback = step.index(
            "Get-ChildItem -LiteralPath $candidate -Filter 'nvcc.exe'"
        )
        version_check = step.index("$nvccOutput = & $nvcc --version")

        self.assertLess(default_root_init, roots_init)
        self.assertLess(roots_init, nvcc_init)
        self.assertLess(nvcc_init, default_check)
        self.assertLess(default_check, candidate_check)
        self.assertLess(candidate_check, recursive_fallback)
        self.assertLess(recursive_fallback, version_check)


if __name__ == "__main__":
    unittest.main()
