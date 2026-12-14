from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "rdt_connect/scripts/native_build_checkpoint.py"
SPEC = importlib.util.spec_from_file_location("native_build_checkpoint_under_test", HELPER)
checkpoint = importlib.util.module_from_spec(SPEC)
assert SPEC is not None and SPEC.loader is not None
SPEC.loader.exec_module(checkpoint)


class NativeBuildCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "repo"
        self.source = self.base / "whisper.cpp"
        (self.root / "backend/whisper_cpp/worker").mkdir(parents=True)
        (self.source / ".git").mkdir(parents=True)
        (self.root / "backend/whisper_cpp/worker/CMakeLists.txt").write_text("project(worker)\n")
        (self.source / "CMakeLists.txt").write_text("project(whisper)\n")
        self.compiler = self.base / "cl.exe"
        self.compiler.write_text("compiler")
        self.cache_dir = self.base / "rdt-x64-worker-cpu"
        self.cache_dir.mkdir()
        self.cache = self.cache_dir / "CMakeCache.txt"
        self.cache.write_text(
            "\n".join((
                "CMAKE_HOME_DIRECTORY:INTERNAL=" + str(self.root / "backend/whisper_cpp/worker"),
                "CMAKE_GENERATOR:INTERNAL=Visual Studio 17 2022",
                "CMAKE_GENERATOR_PLATFORM:INTERNAL=x64",
                "CMAKE_CXX_COMPILER:FILEPATH=" + str(self.compiler),
                "WHISPER_CPP_SOURCE:UNINITIALIZED=" + str(self.source),
                "RDT_ENABLE_CUDA:BOOL=OFF",
                "RDT_ENABLE_VULKAN:BOOL=OFF",
                "RDT_ENABLE_ARM_DOTPROD:BOOL=OFF",
            )) + "\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_exact_cmake_cache_is_resumable(self):
        errors = checkpoint._validate_cache(
            self.cache, self.root, self.source, "x64", "cpu"
        )
        self.assertEqual(errors, [])

    def test_wrong_component_flags_are_rejected(self):
        self.cache.write_text(
            self.cache.read_text(encoding="utf-8").replace(
                "RDT_ENABLE_VULKAN:BOOL=OFF", "RDT_ENABLE_VULKAN:BOOL=ON"
            ),
            encoding="utf-8",
        )
        errors = checkpoint._validate_cache(
            self.cache, self.root, self.source, "x64", "cpu"
        )
        self.assertTrue(any("RDT_ENABLE_VULKAN" in error for error in errors))

    def test_wrong_source_or_architecture_is_rejected(self):
        errors = checkpoint._validate_cache(
            self.cache, self.root, self.source, "ARM64", "cpu"
        )
        self.assertTrue(errors)

    def test_quarantine_preserves_incomplete_build_tree(self):
        preserved = checkpoint._quarantine(self.cache_dir)
        self.assertIsNotNone(preserved)
        self.assertTrue((preserved / "CMakeCache.txt").is_file())
        self.assertFalse(self.cache_dir.exists())

    def test_component_sets_are_architecture_specific(self):
        self.assertEqual(checkpoint.VARIANTS["x64"], ("cpu", "cuda", "vulkan"))
        self.assertEqual(checkpoint.VARIANTS["ARM64"], ("cpu", "arm-dotprod", "vulkan"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
