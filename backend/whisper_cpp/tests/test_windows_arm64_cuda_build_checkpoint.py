from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "rdt_connect/scripts/windows_arm64_cuda_build_checkpoint.py"
SPEC = importlib.util.spec_from_file_location("arm64_cuda_checkpoint_under_test", HELPER)
assert SPEC is not None and SPEC.loader is not None
checkpoint = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checkpoint)


class WindowsArm64CudaCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "repo"
        self.build = self.base / "rdt-arm64-cuda-worker-build"
        self.manifest = self.base / "rdt-arm64-cuda-ninja-checkpoint.json"
        self.build.mkdir()
        self.expected = {
            "CMAKE_HOME_DIRECTORY": str(self.root / "backend/whisper_cpp/worker"),
            "CMAKE_GENERATOR": "Ninja",
            "CMAKE_MAKE_PROGRAM": str(self.base / "ninja.exe"),
            "CMAKE_BUILD_TYPE": "Release",
            "CMAKE_SYSTEM_NAME": "Windows",
            "CMAKE_SYSTEM_PROCESSOR": "ARM64",
            "CMAKE_TOOLCHAIN_FILE": str(self.base / "toolchain.cmake"),
            "WHISPER_CPP_SOURCE": str(self.base / "whisper.cpp"),
            "RDT_WHISPER_CPP_COMMIT": "a" * 40,
            "CMAKE_C_COMPILER": str(self.base / "cl.exe"),
            "CMAKE_CXX_COMPILER": str(self.base / "cl.exe"),
            "CMAKE_CUDA_COMPILER": str(self.base / "nvcc.exe"),
            "CMAKE_CUDA_HOST_COMPILER": str(self.base / "cl.exe"),
            "CMAKE_CUDA_ARCHITECTURES": "75-real;86-real;75-virtual",
            "CMAKE_CUDA_FLAGS": "--use-local-env",
            "CUDAToolkit_ROOT": str(self.base / "CUDA/v13.5"),
            "CUDAToolkit_LIBRARY_DIR": str(self.base / "CUDA/v13.5/lib/arm64"),
            "CUDA_CUDART": str(self.base / "CUDA/v13.5/lib/arm64/cudart.lib"),
            "CUDA_cudart_LIBRARY": str(self.base / "CUDA/v13.5/lib/arm64/cudart.lib"),
            "CUDA_cudart_static_LIBRARY": str(self.base / "CUDA/v13.5/lib/arm64/cudart_static.lib"),
            "CUDA_cuda_driver_LIBRARY": str(self.base / "CUDA/v13.5/lib/arm64/cuda.lib"),
            "CUDA_cublas_LIBRARY": str(self.base / "CUDA/v13.5/lib/arm64/cublas.lib"),
            "CUDA_cublasLt_LIBRARY": str(self.base / "CUDA/v13.5/lib/arm64/cublasLt.lib"),
        }
        self.identity = {
            "schema": checkpoint.SCHEMA,
            "input_fingerprint_sha256": "1" * 64,
            "runner": {"image_os": "windows-2022", "image_version": "20261201.1"},
            "toolchain": {
                "cmake_path": str(self.base / "cmake.exe"),
                "cmake_version": "cmake version 4.2.0",
                "ninja_path": str(self.base / "ninja.exe"),
                "ninja_version": "1.13.2",
                "cl_path": str(self.base / "cl.exe"),
                "nvcc_path": str(self.base / "nvcc.exe"),
            },
            "worker": {
                "source_hashes": {"worker/CMakeLists.txt": "2" * 64},
                "cuda_architectures": "75-real;86-real;75-virtual",
            },
            "cmake_cache_expected": self.expected,
        }

    def tearDown(self):
        self.temp.cleanup()

    def _write_valid_tree(self):
        self.build.mkdir(exist_ok=True)
        cache_lines = []
        for key, value in self.expected.items():
            kind = "FILEPATH" if key in checkpoint.PATH_KEYS else "STRING"
            cache_lines.append(f"{key}:{kind}={value}")
        (self.build / "CMakeCache.txt").write_text(
            "\n".join(cache_lines) + "\n", encoding="utf-8"
        )
        (self.build / "build.ninja").write_text(
            "ninja_required_version = 1.10\n", encoding="utf-8"
        )
        (self.build / "CMakeFiles").mkdir(exist_ok=True)
        (self.build / "CMakeFiles/rules.ninja").write_text(
            "# verified generated rules\n", encoding="utf-8"
        )

    def test_valid_configured_tree_can_be_stamped_and_restored(self):
        self._write_valid_tree()
        saved, reason = checkpoint.stamp_checkpoint(
            self.identity, self.build, self.manifest
        )
        self.assertTrue(saved, reason)
        accepted, reason = checkpoint.verify_checkpoint(
            self.identity, self.build, self.manifest
        )
        self.assertTrue(accepted, reason)

    def test_runner_or_toolchain_identity_change_rejects_and_quarantines(self):
        self._write_valid_tree()
        self.assertTrue(
            checkpoint.stamp_checkpoint(self.identity, self.build, self.manifest)[0]
        )
        changed = json.loads(json.dumps(self.identity))
        changed["runner"]["image_version"] = "different-image"
        accepted, reason = checkpoint.verify_checkpoint(
            changed, self.build, self.manifest
        )
        self.assertFalse(accepted)
        self.assertIn("identity mismatch", reason)
        self.assertFalse(self.build.exists())
        self.assertFalse(self.manifest.exists())
        self.assertTrue(list(self.base.glob(self.build.name + ".rejected-*")))

    def test_cache_tampering_is_rejected_and_preserved(self):
        self._write_valid_tree()
        self.assertTrue(
            checkpoint.stamp_checkpoint(self.identity, self.build, self.manifest)[0]
        )
        cache = self.build / "CMakeCache.txt"
        cache.write_text(
            cache.read_text(encoding="utf-8").replace(
                "CMAKE_GENERATOR:STRING=Ninja",
                "CMAKE_GENERATOR:STRING=Unix Makefiles",
            ),
            encoding="utf-8",
        )
        accepted, reason = checkpoint.verify_checkpoint(
            self.identity, self.build, self.manifest
        )
        self.assertFalse(accepted)
        self.assertIn("digest", reason)
        preserved = list(self.base.glob(self.build.name + ".rejected-*"))
        self.assertEqual(len(preserved), 1)
        self.assertTrue((preserved[0] / "CMakeCache.txt").is_file())

    def test_wrong_cached_compiler_or_architecture_is_rejected_at_stamp(self):
        self._write_valid_tree()
        cache = self.build / "CMakeCache.txt"
        cache.write_text(
            cache.read_text(encoding="utf-8").replace(
                "CMAKE_SYSTEM_PROCESSOR:STRING=ARM64",
                "CMAKE_SYSTEM_PROCESSOR:STRING=X64",
            ),
            encoding="utf-8",
        )
        saved, reason = checkpoint.stamp_checkpoint(
            self.identity, self.build, self.manifest
        )
        self.assertFalse(saved)
        self.assertIn("CMAKE_SYSTEM_PROCESSOR", reason)
        self.assertFalse(self.build.exists())
        self.assertTrue(list(self.base.glob(self.build.name + ".rejected-*")))

    def test_missing_ninja_state_cannot_be_saved(self):
        self._write_valid_tree()
        (self.build / "build.ninja").unlink()
        saved, reason = checkpoint.stamp_checkpoint(
            self.identity, self.build, self.manifest
        )
        self.assertFalse(saved)
        self.assertIn("build.ninja", reason)
        self.assertFalse(self.build.exists())

    def test_manifest_hash_detects_build_file_tampering(self):
        self._write_valid_tree()
        self.assertTrue(
            checkpoint.stamp_checkpoint(self.identity, self.build, self.manifest)[0]
        )
        (self.build / "build.ninja").write_text("tampered\n", encoding="utf-8")
        accepted, reason = checkpoint.verify_checkpoint(
            self.identity, self.build, self.manifest
        )
        self.assertFalse(accepted)
        self.assertIn("build.ninja digest", reason)

    def test_unstamped_partial_tree_is_quarantined_not_reused(self):
        self._write_valid_tree()
        accepted, reason = checkpoint.verify_checkpoint(
            self.identity, self.build, self.manifest
        )
        self.assertFalse(accepted)
        self.assertIn("manifest", reason)
        preserved = list(self.base.glob(self.build.name + ".rejected-*"))
        self.assertEqual(len(preserved), 1)
        self.assertTrue((preserved[0] / "build.ninja").is_file())

    def test_missing_checkpoint_is_a_normal_cache_miss(self):
        accepted, reason = checkpoint.verify_checkpoint(
            self.identity, self.build / "missing", self.manifest
        )
        self.assertFalse(accepted)
        self.assertIn("no restored checkpoint", reason)

    def test_identity_digest_binds_worker_runner_and_toolchain(self):
        original = checkpoint._identity_digest(self.identity)
        for section, key, value in (
            ("runner", "image_version", "new-image"),
            ("toolchain", "ninja_path", str(self.base / "other-ninja.exe")),
            ("worker", "cuda_architectures", "90-real;90-virtual"),
        ):
            changed = json.loads(json.dumps(self.identity))
            changed[section][key] = value
            self.assertNotEqual(original, checkpoint._identity_digest(changed))

    def test_workflow_prefers_completed_worker_artifact_before_checkpoint_restore(self):
        workflow = (ROOT / ".github/workflows/windows-arm64-installer.yml").read_text(
            encoding="utf-8"
        )
        job = workflow.split("  build-cuda-arm64-worker:", 1)[1].split(
            "  signing-preflight:", 1
        )[0]
        stage = job.index("id: stage-cuda-worker")
        key = job.index("id: cuda-checkpoint-key")
        restore = job.index("actions/cache/restore@v6.1.0")
        build = job.index("Build ARM64 CUDA worker on x64 host")
        upload = job.index("id: upload-cuda-worker")
        stamp = job.index("id: stamp-cuda-checkpoint")
        save = job.index("actions/cache/save@v6.1.0")
        self.assertLess(stage, key)
        self.assertLess(key, restore)
        self.assertLess(restore, build)
        self.assertLess(build, upload)
        self.assertLess(upload, stamp)
        self.assertLess(stamp, save)
        self.assertIn("if: steps.stage-cuda-worker.outcome != 'success'", job)
        self.assertIn("steps.upload-cuda-worker.outcome != 'success'", job)
        self.assertIn("rdt-arm64-cuda-worker-build", job)
        self.assertIn("rdt-arm64-cuda-ninja-checkpoint.json", job)
        self.assertIn("-CheckpointIdentityPath", job)

    def test_builder_verifies_restored_checkpoint_before_configure(self):
        builder = (ROOT / ".github/scripts/build-windows-arm64-cuda-worker.ps1").read_text(
            encoding="utf-8"
        )
        helper_path = (
            "$checkpointHelper = Join-Path $repoRoot "
            "'rdt_connect/scripts/windows_arm64_cuda_build_checkpoint.py'"
        )
        self.assertIn(helper_path, builder)
        verify = builder.index("python $checkpointHelper verify")
        configure = builder.index("cmake @configureArgs")
        self.assertLess(verify, configure)
        self.assertIn("CMAKE_MAKE_PROGRAM:FILEPATH=$ninjaPath", builder)
        self.assertIn("CMAKE_MAKE_PROGRAM = $ninjaPath", builder)


if __name__ == "__main__":
    unittest.main(verbosity=2)
