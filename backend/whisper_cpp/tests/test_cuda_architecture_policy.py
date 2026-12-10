from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "rdt_connect/scripts"))
from cuda_architecture_policy import parse_cuda_architectures  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
