from __future__ import annotations
from unittest.mock import patch

import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "rdt_connect/scripts/native_build_tree_checkpoint.py"

import importlib.util

SPEC = importlib.util.spec_from_file_location(
    "linux_native_build_tree_checkpoint_under_test", HELPER
)
assert SPEC is not None and SPEC.loader is not None
checkpoint = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checkpoint)


class LinuxNativeBuildTreeCheckpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self._github_environment = patch.dict(
            "os.environ",
            {
                "GITHUB_REPOSITORY": "RolanDorisTech/rdt-voice",
                "GITHUB_RUN_ID": "50100000000",
                "GITHUB_RUN_ATTEMPT": "1",
                "GITHUB_SHA": "a" * 40,
                "GITHUB_REF": "refs/heads/test",
            },
        )
        self._github_environment.start()
        self.addCleanup(self._github_environment.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.source = self.base / "whisper.cpp"
        self.worker_source = self.base / "worker"
        self.make = self.base / "make"
        self.cc = self.base / "cc"
        self.cxx = self.base / "cxx"
        for path in (self.source, self.worker_source):
            path.mkdir()
        for path in (self.make, self.cc, self.cxx):
            path.write_text("tool", encoding="utf-8")

        self.build = self.base / "build-cpu"
        self.checkpoint_dir = self.base / "checkpoint-cpu"
        self.identity = {
            "schema": checkpoint.SCHEMA,
            "schema_version": checkpoint.SCHEMA_VERSION,
            "architecture": "x64",
            "component": "cpu",
            "component_fingerprint_sha256": "a" * 64,
            "component_identity": {"ref": "refs/heads/test"},
            "paths": {
                "worker_source": str(self.worker_source),
                "whisper_cpp_source": str(self.source),
                "build_directory": str(self.build),
            },
            "generator": {
                "name": "Unix Makefiles",
                "make_program_path": str(self.make),
                "make_version": "GNU Make 4.3",
            },
            "toolchain": {
                "c_compiler_path": str(self.cc),
                "cxx_compiler_path": str(self.cxx),
            },
            "configuration": {"cuda_architectures": ""},
        }
        self._write_tree()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _write_tree(self) -> None:
        (self.build / "CMakeFiles").mkdir(parents=True, exist_ok=True)
        values = (
            f"CMAKE_HOME_DIRECTORY:INTERNAL={self.worker_source}",
            "CMAKE_GENERATOR:INTERNAL=Unix Makefiles",
            f"CMAKE_MAKE_PROGRAM:FILEPATH={self.make}",
            "CMAKE_BUILD_TYPE:STRING=Release",
            "CMAKE_SYSTEM_NAME:INTERNAL=Linux",
            f"CMAKE_C_COMPILER:FILEPATH={self.cc}",
            f"CMAKE_CXX_COMPILER:FILEPATH={self.cxx}",
            f"WHISPER_CPP_SOURCE:PATH={self.source}",
            "RDT_ENABLE_CUDA:BOOL=OFF",
            "RDT_ENABLE_VULKAN:BOOL=OFF",
            "RDT_ENABLE_ARM_DOTPROD:BOOL=OFF",
        )
        (self.build / "CMakeCache.txt").write_text(
            "\n".join(values) + "\n", encoding="utf-8"
        )
        (self.build / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
        (self.build / "CMakeFiles/Makefile2").write_text(
            "# generated makefile\n", encoding="utf-8"
        )
        (self.build / "CMakeFiles/Makefile.cmake").write_text(
            "# generated dependency file\n", encoding="utf-8"
        )
        (self.build / "CMakeFiles/TargetDirectories.txt").write_text(
            "CMakeFiles/rdt_whisper_worker.dir\n", encoding="utf-8"
        )

    def test_exact_unix_makefiles_cache_is_resumable(self) -> None:
        self.assertEqual(
            checkpoint._validate_cache(self.build, self.identity), []
        )

    def test_wrong_component_flags_are_rejected(self) -> None:
        cache = self.build / "CMakeCache.txt"
        cache.write_text(
            cache.read_text(encoding="utf-8").replace(
                "RDT_ENABLE_VULKAN:BOOL=OFF",
                "RDT_ENABLE_VULKAN:BOOL=ON",
            ),
            encoding="utf-8",
        )
        errors = checkpoint._validate_cache(self.build, self.identity)
        self.assertTrue(any("RDT_ENABLE_VULKAN" in item for item in errors))

    def test_wrong_generator_or_make_program_is_rejected(self) -> None:
        cache = self.build / "CMakeCache.txt"
        original = cache.read_text(encoding="utf-8")
        cache.write_text(
            original.replace(
                "CMAKE_GENERATOR:INTERNAL=Unix Makefiles",
                "CMAKE_GENERATOR:INTERNAL=Ninja",
            ),
            encoding="utf-8",
        )
        self.assertTrue(
            any(
                "CMAKE_GENERATOR" in item
                for item in checkpoint._validate_cache(self.build, self.identity)
            )
        )

    def test_wrong_compiler_or_source_is_rejected(self) -> None:
        cache = self.build / "CMakeCache.txt"
        original = cache.read_text(encoding="utf-8")
        cache.write_text(
            original.replace(
                f"CMAKE_CXX_COMPILER:FILEPATH={self.cxx}",
                f"CMAKE_CXX_COMPILER:FILEPATH={self.make}",
            ),
            encoding="utf-8",
        )
        errors = checkpoint._validate_cache(self.build, self.identity)
        self.assertTrue(any("CMAKE_CXX_COMPILER" in item for item in errors))

    def test_valid_tree_can_be_stamped_and_restored(self) -> None:
        saved, reason = checkpoint.stamp_checkpoint(
            self.identity, self.build, self.checkpoint_dir
        )
        self.assertTrue(saved, reason)
        accepted, reason = checkpoint.verify_checkpoint(
            self.identity, self.build, self.checkpoint_dir
        )
        self.assertTrue(accepted, reason)

    def test_component_identity_change_rejects_and_preserves_tree(self) -> None:
        saved, reason = checkpoint.stamp_checkpoint(
            self.identity, self.build, self.checkpoint_dir
        )
        self.assertTrue(saved, reason)
        changed = dict(self.identity)
        changed["component_fingerprint_sha256"] = "b" * 64
        accepted, reason = checkpoint.verify_checkpoint(
            changed, self.build, self.checkpoint_dir
        )
        self.assertFalse(accepted)
        self.assertIn("identity", reason)
        self.assertFalse(self.build.exists())
        self.assertEqual(
            len(list(self.base.glob(self.build.name + ".rejected-*"))), 1
        )

    def test_makefile_tampering_is_rejected_and_preserved(self) -> None:
        self.assertTrue(
            checkpoint.stamp_checkpoint(
                self.identity, self.build, self.checkpoint_dir
            )[0]
        )
        (self.build / "Makefile").write_text("tampered\n", encoding="utf-8")
        accepted, reason = checkpoint.verify_checkpoint(
            self.identity, self.build, self.checkpoint_dir
        )
        self.assertFalse(accepted)
        self.assertIn("control-file digest", reason)
        preserved = list(self.base.glob(self.build.name + ".rejected-*"))
        self.assertEqual(len(preserved), 1)
        self.assertTrue((preserved[0] / "Makefile").is_file())

    def test_missing_generated_make_state_cannot_be_stamped(self) -> None:
        (self.build / "CMakeFiles/Makefile2").unlink()
        saved, reason = checkpoint.stamp_checkpoint(
            self.identity, self.build, self.checkpoint_dir
        )
        self.assertFalse(saved)
        self.assertIn("Makefile2", reason)

    def test_unstamped_partial_tree_is_quarantined_not_reused(self) -> None:
        accepted, reason = checkpoint.verify_checkpoint(
            self.identity, self.build, self.checkpoint_dir
        )
        self.assertFalse(accepted)
        self.assertIn("manifest", reason)
        preserved = list(self.base.glob(self.build.name + ".rejected-*"))
        self.assertEqual(len(preserved), 1)
        self.assertTrue((preserved[0] / "Makefile").is_file())

    def test_missing_checkpoint_is_a_normal_cache_miss(self) -> None:
        missing = self.base / "missing-build"
        accepted, reason = checkpoint.verify_checkpoint(
            self.identity, missing, self.base / "missing-checkpoint"
        )
        self.assertFalse(accepted)
        self.assertIn("no restored", reason)

    def test_build_directories_are_independent_per_component(self) -> None:
        root = self.base / "runner-temp"
        cpu = checkpoint.component_build_directory(root, "cpu")
        cuda = checkpoint.component_build_directory(root, "cuda")
        vulkan = checkpoint.component_build_directory(root, "vulkan")
        dotprod = checkpoint.component_build_directory(root, "dotprod")
        self.assertEqual(len({cpu, cuda, vulkan, dotprod}), 4)
        self.assertEqual(cpu.name, "cpu")
        self.assertEqual(cuda.name, "cmake-cuda")
        self.assertEqual(vulkan.name, "cmake-vulkan")
        self.assertEqual(dotprod.name, "cmake-dotprod")

    def test_dotprod_checkpoint_is_arm64_only(self) -> None:
        with self.assertRaises(checkpoint.CheckpointError):
            checkpoint.component_checkpoint_directory(
                self.base, "x64", "dotprod"
            )
        self.assertEqual(
            checkpoint.component_checkpoint_directory(
                self.base, "ARM64", "dotprod"
            ).name,
            "dotprod",
        )


class LinuxNativeBuildTreeWorkflowContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = (
            ROOT / ".github/workflows/linux-native-qualification.yml"
        ).read_text(encoding="utf-8")

    def test_each_component_has_an_independent_checkpoint_restore_and_save(self) -> None:
        for component, label in (
            ("cpu", "portable CPU"),
            ("cuda", "CUDA"),
            ("vulkan", "Vulkan"),
            ("dotprod", "ARM64 dot-product"),
        ):
            with self.subTest(component=component):
                self.assertIn(
                    f"linux-{component}-build-tree-key", self.workflow
                )
                self.assertIn(
                    f"linux-{component}-build-tree-restore", self.workflow
                )
                self.assertIn(
                    f"linux-{component}-build-tree-verify", self.workflow
                )
                self.assertIn(
                    f"linux-{component}-build-tree-stamp", self.workflow
                )
                self.assertIn(
                    f"linux-{component}-build-tree-save", self.workflow
                )
                self.assertIn(
                    f"rdt-linux-component-checkpoints/${{{{ matrix.arch }}}}/{component}",
                    self.workflow,
                )
                self.assertIn(
                    f"rdt-linux-component-build/{component}",
                    self.workflow,
                )

    def test_completed_worker_cache_is_checked_before_build_tree_restore(self) -> None:
        for component in ("cpu", "cuda", "vulkan", "dotprod"):
            key = self.workflow.index(
                f"id: linux-{component}-build-tree-key"
            )
            restore = self.workflow.index(
                f"id: linux-{component}-build-tree-restore"
            )
            verify = self.workflow.index(
                f"id: linux-{component}-build-tree-verify"
            )
            build = self.workflow.index(
                f"prepare-linux-worker-component.sh {component}"
            )
            self.assertLess(key, restore)
            self.assertLess(restore, verify)
            self.assertLess(verify, build)
        self.assertGreaterEqual(
            self.workflow.count("worker_cache_hit != 'true'"), 4
        )

    def test_checkpoint_saves_are_failure_only_and_precede_next_component(self) -> None:
        order = (
            "Save reusable portable CPU worker component",
            "Stamp Linux CPU CMake checkpoint after interrupted work",
            "Save resumable Linux CPU CMake build tree",
            "Restore verified CUDA worker cache",
            "Save reusable CUDA worker component",
            "Stamp Linux CUDA CMake checkpoint after interrupted work",
            "Save resumable Linux CUDA CMake build tree",
            "Restore verified Vulkan worker cache",
            "Save reusable Vulkan worker component",
            "Stamp Linux VULKAN CMake checkpoint after interrupted work",
            "Save resumable Linux VULKAN CMake build tree",
            "Restore verified ARM64 dot-product worker cache",
            "Save reusable ARM64 dot-product worker component",
            "Stamp Linux DOTPROD CMake checkpoint after interrupted work",
            "Save resumable Linux DOTPROD CMake build tree",
            "Build one-folder Linux backend bundle",
        )
        positions = [self.workflow.index(name) for name in order]
        self.assertEqual(positions, sorted(positions))
        for component in ("cpu", "cuda", "vulkan", "dotprod"):
            block = self.workflow.split(
                f"      - name: Stamp Linux {component.upper() if component != 'cpu' else 'CPU'} CMake checkpoint after interrupted work\n",
                1,
            )[1].split("      - name:", 1)[0]
            self.assertIn("always()", block)
            self.assertIn("outcome == 'failure'", block)

    def test_linux_component_builds_use_an_explicit_resumable_generator(self) -> None:
        self.assertEqual(
            self.workflow.count('CMAKE_GENERATOR="Unix Makefiles" \\'),
            4,
        )
        self.assertIn("CMAKE_GENERATOR: \"Unix Makefiles\"", self.workflow)

    def test_each_component_build_is_bounded_to_a_checkpointable_window(self) -> None:
        components = (
            ("Verify or build portable CPU worker component", "45m"),
            ("Verify or build CUDA worker component", "300m"),
            ("Verify or build Vulkan worker component", "45m"),
            ("Verify or build ARM64 dot-product worker component", "45m"),
        )
        workflow_lines = self.workflow.splitlines()

        for label, window in components:
            with self.subTest(component=label):
                header = f"      - name: {label}"
                try:
                    start = workflow_lines.index(header)
                except ValueError:
                    self.fail(f"Workflow step not found: {label}")

                end = next(
                    (
                        index
                        for index in range(start + 1, len(workflow_lines))
                        if workflow_lines[index].startswith("      - name:")
                    ),
                    len(workflow_lines),
                )
                block = "\n".join(workflow_lines[start:end])

                expected_timeout = (
                    "timeout --signal=TERM --kill-after=30s "
                    + window
                    + " env "
                    + chr(92)
                )
                self.assertIn(expected_timeout, block)
                self.assertNotIn("timeout-minutes:", block)
                self.assertIn(
                    'CMAKE_GENERATOR="Unix Makefiles" ' + chr(92),
                    block,
                )
    def test_completed_worker_cache_format_remains_separate(self) -> None:
        helper = (
            ROOT / "rdt_connect/scripts/native_backend_component_cache.py"
        ).read_text(encoding="utf-8")
        self.assertIn("shutil.copy2(worker, cached_worker)", helper)
        self.assertNotIn("CMakeCache.txt", helper)
        self.assertNotIn("cmake_build", helper)


if __name__ == "__main__":
    unittest.main(verbosity=2)
