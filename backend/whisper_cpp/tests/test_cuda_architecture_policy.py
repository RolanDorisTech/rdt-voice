from pathlib import Path
import contextlib
import io
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "rdt_connect/scripts"))
from cuda_architecture_policy import (  # noqa: E402
    parse_cuda_architectures,
    validate_cuda_architectures_against_nvcc,
)


class CudaArchitecturePolicyTests(unittest.TestCase):
    def test_accepts_multiple_sass_targets_and_exactly_one_ptx_target(self):
        self.assertEqual(
            parse_cuda_architectures("75-real;86-real;89-real;90-virtual"),
            ["75-real", "86-real", "89-real", "90-virtual"],
        )

    def test_accepts_ptx_for_same_compute_capability_as_a_sass_target(self):
        self.assertEqual(
            parse_cuda_architectures("90-real;90-virtual"),
            ["90-real", "90-virtual"],
        )

    def test_linux_and_windows_build_paths_use_the_same_explicit_policy(self):
        linux_worker = (ROOT / "rdt_connect/scripts/prepare-linux-worker.sh").read_text(encoding="utf-8")
        linux_workflow = (ROOT / ".github/workflows/linux-native-qualification.yml").read_text(encoding="utf-8")
        windows_environment = (ROOT / "rdt_connect/scripts/native_backend_bundle_environment.py").read_text(encoding="utf-8")
        windows_arm64_input = (ROOT / ".github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1").read_text(encoding="utf-8")
        windows_bundle = (ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1").read_text(encoding="utf-8")
        cmake = (ROOT / "backend/whisper_cpp/worker/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("cuda_architecture_policy.py", linux_worker)
        self.assertIn("--nvcc", linux_worker)
        arm64_build = (ROOT / ".github/scripts/build-windows-arm64-cuda-worker.ps1").read_text(encoding="utf-8")
        self.assertIn("--nvcc", windows_bundle)
        self.assertIn("--nvcc", arm64_build)
        self.assertIn("release 13\\.5", arm64_build)
        self.assertIn("cuda_architecture_policy.py --value", linux_workflow)
        self.assertIn("parse_cuda_architectures", windows_environment)
        self.assertIn("-real SASS targets", windows_arm64_input)
        self.assertIn("exactly one -virtual PTX target", windows_bundle)
        self.assertIn("_RDT_CUDA_REAL_COUNT LESS 1", cmake)
        self.assertIn("_RDT_CUDA_VIRTUAL_COUNT EQUAL 1", cmake)

    def test_policy_helper_is_part_of_every_cuda_reuse_fingerprint(self):
        bundle_artifact = (ROOT / "rdt_connect/scripts/native_backend_bundle_artifact.py").read_text(
            encoding="utf-8"
        )
        arm_artifact = (ROOT / "rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py").read_text(
            encoding="utf-8"
        )
        self.assertEqual(bundle_artifact.count('"rdt_connect/scripts/cuda_architecture_policy.py"'), 2)
        source_files = arm_artifact.split("SOURCE_FILES = (", 1)[1].split("\n)", 1)[0]
        self.assertIn('"rdt_connect/scripts/cuda_architecture_policy.py"', source_files)

    def test_rejects_missing_or_duplicate_ptx_and_missing_sass(self):
        invalid = (
            "", "75-real", "75-virtual", "75-real;86-virtual;90-virtual",
            "75-real;75-real;90-virtual", "75-real;;90-virtual", "native",
            "75;86-real;90-virtual", "75-real;90.0-virtual",
        )
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_cuda_architectures(value)


    def test_nvcc_supports_configured_sass_and_ptx_targets(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"], 0, stdout="sm_75 sm_86 sm_90\n"
            ),
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-arch"], 0, stdout="compute_75 compute_86 compute_90\n"
            ),
        ]
        with patch("cuda_architecture_policy.subprocess.run", side_effect=outputs) as run:
            result = validate_cuda_architectures_against_nvcc(
                "75-real;86-real;90-virtual", "nvcc"
            )
        self.assertEqual(result, ["75-real", "86-real", "90-virtual"])
        self.assertEqual(
            [call.args[0] for call in run.call_args_list],
            [["nvcc", "--list-gpu-code"], ["nvcc", "--list-gpu-arch"]],
        )

    def test_rejects_sass_target_missing_from_installed_nvcc(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"], 0, stdout="sm_75 sm_90\n"
            ),
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-arch"], 0, stdout="compute_75 compute_90\n"
            ),
        ]
        with patch("cuda_architecture_policy.subprocess.run", side_effect=outputs):
            with self.assertRaisesRegex(ValueError, "configured SASS targets are not supported by this nvcc: 86"):
                validate_cuda_architectures_against_nvcc(
                    "75-real;86-real;90-virtual", "nvcc"
                )

    def test_rejects_ptx_target_missing_from_installed_nvcc(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"], 0, stdout="sm_75 sm_86\n"
            ),
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-arch"], 0, stdout="compute_75 compute_86\n"
            ),
        ]
        with patch("cuda_architecture_policy.subprocess.run", side_effect=outputs):
            with self.assertRaisesRegex(ValueError, "configured PTX targets are not supported by this nvcc: 90"):
                validate_cuda_architectures_against_nvcc(
                    "75-real;86-real;90-virtual", "nvcc"
                )

    def test_rejects_nvcc_probe_failure(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"], 2, stdout="nvcc probe failed\n"
            ),
        ]
        with patch("cuda_architecture_policy.subprocess.run", side_effect=outputs):
            with self.assertRaisesRegex(ValueError, "failed with exit code 2"):
                validate_cuda_architectures_against_nvcc(
                    "75-real;90-virtual", "nvcc"
                )


    def test_rejects_architecture_specific_suffixes_and_leading_zeroes(self):
        invalid_values = (
            "90a-real;90-virtual",
            "90-real;90a-virtual",
            "100f-real;90-virtual",
            "100-real;90f-virtual",
            "090-real;90-virtual",
        )
        for value in invalid_values:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_cuda_architectures(value)

    def test_nvcc_stderr_cannot_satisfy_missing_sass_target(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"],
                0,
                stdout="sm_75\n",
                stderr="warning: diagnostic mentions sm_86\n",
            ),
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-arch"],
                0,
                stdout="compute_75\n",
                stderr="warning: diagnostic mentions compute_90\n",
            ),
        ]
        stderr_capture = io.StringIO()
        with contextlib.redirect_stderr(stderr_capture), patch("cuda_architecture_policy.subprocess.run", side_effect=outputs):
            with self.assertRaisesRegex(
                ValueError,
                "configured SASS targets are not supported by this nvcc: 86",
            ):
                validate_cuda_architectures_against_nvcc(
                    "75-real;86-real;75-virtual", "nvcc"
                )
        self.assertIn('warning: diagnostic mentions sm_86', stderr_capture.getvalue())
        self.assertIn('warning: diagnostic mentions compute_90', stderr_capture.getvalue())

    def test_nvcc_stderr_cannot_satisfy_missing_ptx_target(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"],
                0,
                stdout="sm_75\n",
                stderr="",
            ),
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-arch"],
                0,
                stdout="compute_75\n",
                stderr="warning: diagnostic mentions compute_90\n",
            ),
        ]
        stderr_capture = io.StringIO()
        with contextlib.redirect_stderr(stderr_capture), patch("cuda_architecture_policy.subprocess.run", side_effect=outputs):
            with self.assertRaisesRegex(
                ValueError,
                "configured PTX targets are not supported by this nvcc: 90",
            ):
                validate_cuda_architectures_against_nvcc(
                    "75-real;90-virtual", "nvcc"
                )
        self.assertIn('warning: diagnostic mentions compute_90', stderr_capture.getvalue())

    def test_nvcc_list_gpu_code_rejects_architecture_specific_sass_variant(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"], 0, stdout="sm_90a\n", stderr=""
            ),
        ]
        with patch("cuda_architecture_policy.subprocess.run", side_effect=outputs):
            with self.assertRaisesRegex(
                ValueError, r"unexpected output token.*sm_90a"
            ):
                validate_cuda_architectures_against_nvcc("90-real;90-virtual", "nvcc")

    def test_nvcc_list_gpu_arch_rejects_architecture_specific_ptx_variant(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"], 0, stdout="sm_90\n", stderr=""
            ),
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-arch"], 0, stdout="compute_90a\n", stderr=""
            ),
        ]
        with patch("cuda_architecture_policy.subprocess.run", side_effect=outputs):
            with self.assertRaisesRegex(
                ValueError, r"unexpected output token.*compute_90a"
            ):
                validate_cuda_architectures_against_nvcc("90-real;90-virtual", "nvcc")

    def test_nvcc_rejects_unexpected_stdout_tokens(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"],
                0,
                stdout="Supported architectures: sm_75 sm_86\n",
                stderr="",
            ),
        ]
        with patch("cuda_architecture_policy.subprocess.run", side_effect=outputs):
            with self.assertRaisesRegex(
                ValueError,
                "unexpected output token",
            ):
                validate_cuda_architectures_against_nvcc(
                    "75-real;75-virtual", "nvcc"
                )

    def test_nvcc_accepts_whitespace_and_comma_delimited_lists(self):
        outputs = [
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-code"],
                0,
                stdout="sm_75,sm_86 sm_90\n",
                stderr="",
            ),
            subprocess.CompletedProcess(
                ["nvcc", "--list-gpu-arch"],
                0,
                stdout="compute_75,compute_86 compute_90\n",
                stderr="",
            ),
        ]
        with patch("cuda_architecture_policy.subprocess.run", side_effect=outputs):
            result = validate_cuda_architectures_against_nvcc(
                "75-real;86-real;90-virtual", "nvcc"
            )
        self.assertEqual(result, ["75-real", "86-real", "90-virtual"])

    def test_windows_preflight_validators_match_numeric_policy(self):
        windows_bundle = (
            ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1"
        ).read_text(encoding="utf-8")
        windows_arm64_inputs = (
            ROOT / ".github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1"
        ).read_text(encoding="utf-8")

        expected = "'^[1-9][0-9]*-(real|virtual)$'"
        self.assertIn(expected, windows_bundle)
        self.assertIn(expected, windows_arm64_inputs)
        self.assertNotIn("[af]?", windows_bundle)
        self.assertNotIn("[af]?", windows_arm64_inputs)


if __name__ == "__main__":
    unittest.main()
