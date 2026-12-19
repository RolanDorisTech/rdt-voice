from __future__ import annotations

import importlib.util
import tempfile
import unittest
from unittest.mock import patch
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

    def test_path_resolved_cxx_compiler_command_is_resumable(self):
        text = self.cache.read_text(encoding='utf-8')
        compiler_entry = 'CMAKE_CXX_COMPILER:FILEPATH=' + str(self.compiler)
        self.assertIn(compiler_entry, text)
        text = text.replace(compiler_entry, 'CMAKE_CXX_COMPILER:FILEPATH=cl.exe', 1)
        version = '14.50.35717'
        instance = self.root / 'pinned-vs-x64'
        compiler = instance / 'VC' / 'Tools' / 'MSVC' / version / 'bin' / 'HostX64' / 'x64' / 'cl.exe'
        compiler.parent.mkdir(parents=True, exist_ok=True)
        compiler.write_bytes(b'pinned x64 MSVC compiler fixture')
        additions = [
            'CMAKE_GENERATOR_INSTANCE:INTERNAL=' + str(instance),
            'CMAKE_VS_PLATFORM_TOOLSET_VERSION:STRING=' + version,
            'CMAKE_VS_PLATFORM_TOOLSET_HOST_ARCHITECTURE:STRING=X64',
        ]
        text = text.rstrip(chr(10) + chr(13)) + chr(10) + chr(10).join(additions) + chr(10)
        self.cache.write_text(text, encoding='utf-8')
        with patch.object(checkpoint.shutil, 'which', return_value=None):
            errors = checkpoint._validate_cache(self.cache, self.root, self.source, 'x64', 'cpu')
        self.assertEqual(errors, [])

    def test_unavailable_path_resolved_compiler_stays_rejected(self):
        text = self.cache.read_text(encoding="utf-8")
        text = text.replace(
            "CMAKE_CXX_COMPILER:FILEPATH=" + str(self.compiler),
            "CMAKE_CXX_COMPILER:FILEPATH=missing-cl.exe",
            1,
        )
        self.cache.write_text(text, encoding="utf-8")
        with patch.object(checkpoint.shutil, "which", return_value=None):
            errors = checkpoint._validate_cache(
                self.cache, self.root, self.source, "x64", "cpu"
            )
        self.assertIn(
            "CMake C++ compiler path is missing or unavailable", errors
        )

    def test_path_resolved_cuda_compiler_commands_are_resumable(self):
        text = self.cache.read_text(encoding='utf-8')
        compiler_entry = 'CMAKE_CXX_COMPILER:FILEPATH=' + str(self.compiler)
        self.assertIn(compiler_entry, text)
        text = text.replace(compiler_entry, 'CMAKE_CXX_COMPILER:FILEPATH=cl.exe', 1)
        text = text.replace('RDT_ENABLE_CUDA:BOOL=OFF', 'RDT_ENABLE_CUDA:BOOL=ON', 1)
        text = text.rstrip(chr(10) + chr(13)) + chr(10) + 'CMAKE_CUDA_COMPILER:FILEPATH=nvcc.exe' + chr(10)
        version = '14.50.35717'
        instance = self.root / 'pinned-vs-x64-cuda'
        compiler = instance / 'VC' / 'Tools' / 'MSVC' / version / 'bin' / 'HostX64' / 'x64' / 'cl.exe'
        compiler.parent.mkdir(parents=True, exist_ok=True)
        compiler.write_bytes(b'pinned x64 MSVC compiler fixture')
        additions = [
            'CMAKE_GENERATOR_INSTANCE:INTERNAL=' + str(instance),
            'CMAKE_VS_PLATFORM_TOOLSET_VERSION:STRING=' + version,
            'CMAKE_VS_PLATFORM_TOOLSET_HOST_ARCHITECTURE:STRING=X64',
        ]
        text += chr(10).join(additions) + chr(10)
        self.cache.write_text(text, encoding='utf-8')
        def resolve(name):
            return str(self.compiler) if name == 'nvcc.exe' else None
        with patch.object(checkpoint.shutil, 'which', side_effect=resolve):
            errors = checkpoint._validate_cache(self.cache, self.root, self.source, 'x64', 'cuda')
        self.assertEqual(errors, [])

    def test_arm64_visual_studio_compiler_resolves_from_pinned_instance(self):
        text = self.cache.read_text(encoding='utf-8')
        platform_entry = 'CMAKE_GENERATOR_PLATFORM:INTERNAL=x64'
        compiler_entry = 'CMAKE_CXX_COMPILER:FILEPATH=' + str(self.compiler)
        self.assertIn(platform_entry, text)
        self.assertIn(compiler_entry, text)
        text = text.replace(platform_entry, 'CMAKE_GENERATOR_PLATFORM:INTERNAL=ARM64', 1)
        text = text.replace(compiler_entry, 'CMAKE_CXX_COMPILER:FILEPATH=cl.exe', 1)
        version = '14.50.35717'
        instance = self.root / 'pinned-visual-studio'
        compiler = instance / 'VC' / 'Tools' / 'MSVC' / version / 'bin' / 'HostARM64' / 'arm64' / 'cl.exe'
        compiler.parent.mkdir(parents=True, exist_ok=True)
        compiler.write_bytes(b'pinned ARM64 MSVC compiler fixture')
        additions = [
            'CMAKE_GENERATOR_INSTANCE:INTERNAL=' + str(instance),
            'CMAKE_VS_PLATFORM_TOOLSET_VERSION:STRING=' + version,
            'CMAKE_VS_PLATFORM_TOOLSET_HOST_ARCHITECTURE:STRING=ARM64',
        ]
        text = text.rstrip(chr(10) + chr(13)) + chr(10) + chr(10).join(additions) + chr(10)
        self.cache.write_text(text, encoding='utf-8')
        with patch.object(checkpoint.shutil, 'which', return_value=None):
            errors = checkpoint._validate_cache(self.cache, self.root, self.source, 'ARM64', 'cpu')
        self.assertEqual(errors, [])

    def test_arm64_visual_studio_18_native_runner_host_fallback_resolves_compiler(self):
        text = self.cache.read_text(encoding="utf-8")
        generator_entry = "CMAKE_GENERATOR:INTERNAL=Visual Studio 17 2022"
        platform_entry = "CMAKE_GENERATOR_PLATFORM:INTERNAL=x64"
        compiler_entry = "CMAKE_CXX_COMPILER:FILEPATH=" + str(self.compiler)
        self.assertEqual(text.count(generator_entry), 1)
        self.assertEqual(text.count(platform_entry), 1)
        self.assertEqual(text.count(compiler_entry), 1)
        text = text.replace(generator_entry, "CMAKE_GENERATOR:INTERNAL=Visual Studio 18 2026", 1)
        text = text.replace(platform_entry, "CMAKE_GENERATOR_PLATFORM:INTERNAL=ARM64", 1)
        text = text.replace(compiler_entry, "CMAKE_CXX_COMPILER:FILEPATH=cl.exe", 1)
        version = "14.52.37025"
        instance = self.root / "Program Files" / "Microsoft Visual Studio" / "18" / "Enterprise"
        compiler = instance / "VC" / "Tools" / "MSVC" / version / "bin" / "HostARM64" / "arm64" / "cl.exe"
        compiler.parent.mkdir(parents=True, exist_ok=True)
        compiler.write_bytes(b"pinned VS18 ARM64 compiler fixture")
        additions = [
            "CMAKE_GENERATOR_INSTANCE:INTERNAL=" + str(instance),
            "CMAKE_VS_PLATFORM_TOOLSET_VERSION:STRING=" + version,
        ]
        text = text.rstrip(chr(10) + chr(13)) + chr(10) + chr(10).join(additions) + chr(10)
        self.cache.write_text(text, encoding="utf-8")
        with patch.object(checkpoint.platform, "machine", return_value="arm64"):
            with patch.object(checkpoint.shutil, "which", return_value=None):
                errors = checkpoint._validate_cache(self.cache, self.root, self.source, "ARM64", "cpu")
        self.assertEqual(errors, [])

    def test_arm64_visual_studio_compiler_missing_from_pinned_instance_is_rejected(self):
        text = self.cache.read_text(encoding='utf-8')
        platform_entry = 'CMAKE_GENERATOR_PLATFORM:INTERNAL=x64'
        compiler_entry = 'CMAKE_CXX_COMPILER:FILEPATH=' + str(self.compiler)
        self.assertIn(platform_entry, text)
        self.assertIn(compiler_entry, text)
        text = text.replace(platform_entry, 'CMAKE_GENERATOR_PLATFORM:INTERNAL=ARM64', 1)
        text = text.replace(compiler_entry, 'CMAKE_CXX_COMPILER:FILEPATH=cl.exe', 1)
        version = '14.50.35717'
        instance = self.root / 'missing-visual-studio-compiler'
        additions = [
            'CMAKE_GENERATOR_INSTANCE:INTERNAL=' + str(instance),
            'CMAKE_VS_PLATFORM_TOOLSET_VERSION:STRING=' + version,
            'CMAKE_VS_PLATFORM_TOOLSET_HOST_ARCHITECTURE:STRING=ARM64',
        ]
        text = text.rstrip(chr(10) + chr(13)) + chr(10) + chr(10).join(additions) + chr(10)
        self.cache.write_text(text, encoding='utf-8')
        with patch.object(checkpoint.shutil, 'which', return_value=str(self.compiler)):
            errors = checkpoint._validate_cache(self.cache, self.root, self.source, 'ARM64', 'cpu')
        self.assertIn('CMake C++ compiler path is missing or unavailable', errors)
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


    def test_windows_x64_checkpoint_verification_runs_on_cold_cache(self):
        workflow = (
            ROOT / ".github/workflows/windows-x64-installer.yml"
        ).read_text(encoding="utf-8")

        def step(name):
            marker = f"      - name: {name}\n"
            start = workflow.index(marker)
            end = workflow.find("\n      - name: ", start + len(marker))
            return workflow[start:end if end >= 0 else None]

        verify_step = step(
            "Verify restored Windows x64 CMake build trees; quarantine invalid state"
        )
        self.assertIn(
            "        if: ${{ steps.native_build_checkpoint_key.outputs.enabled == 'true' }}",
            verify_step,
        )
        self.assertNotIn(
            "native_build_checkpoint_restore.outputs.cache-hit",
            verify_step,
        )

        for component in ("cpu", "cuda", "vulkan"):
            build_step = step(
                f"Build Windows x64 {component} worker only when cache is unavailable"
            )
            self.assertIn(
                "steps.native_build_checkpoint_verify.outcome == 'success'",
                build_step,
            )

    def test_windows_arm64_checkpoint_verification_runs_on_cold_cache(self):
        workflow = (
            ROOT / ".github/workflows/windows-arm64-installer.yml"
        ).read_text(encoding="utf-8")
        step_name = "Verify restored Windows ARM64 CMake build trees; quarantine invalid state"
        step_start = workflow.index(f"- name: {step_name}")
        next_step = workflow.find("\n      - name:", step_start)
        step = workflow[step_start:next_step if next_step >= 0 else len(workflow)]
        condition = next(
            line.strip() for line in step.splitlines()
            if line.strip().startswith("if:")
        )
        self.assertNotIn("cache-hit", condition)
        self.assertIn(
            "steps.native_build_checkpoint_key.outputs.enabled == 'true'",
            condition,
        )

    def test_command_stamp_writes_manifest_for_valid_component(self):
        output = self.base / 'github-output.txt'
        manifest = self.base / 'checkpoint.json'
        identity = {'schema': checkpoint.SCHEMA, 'architecture': 'x64'}
        args = checkpoint.argparse.Namespace(
            output=str(output), repo_root=str(self.root), architecture='x64'
        )
        loaded = (identity, 'a' * 64, self.source, {'cpu': self.cache_dir}, manifest)
        with patch.object(checkpoint, '_load_inputs', return_value=loaded):
            result = checkpoint.command_stamp(args)
        self.assertEqual(result, 0)
        self.assertIn('saved=true', output.read_text(encoding='utf-8'))
        saved = checkpoint.json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(saved['identity_sha256'], 'a' * 64)
        self.assertEqual(saved['components']['cpu']['cmake_cache_sha256'], checkpoint._sha(self.cache))
        self.assertEqual(saved['components']['cpu']['cmake_cache_bytes'], self.cache.stat().st_size)

    def test_command_stamp_without_valid_trees_reports_failure(self):
        output = self.base / 'github-output.txt'
        manifest = self.base / 'checkpoint.json'
        empty_dir = self.base / 'empty-cpu-tree'
        empty_dir.mkdir()
        identity = {'schema': checkpoint.SCHEMA, 'architecture': 'x64'}
        args = checkpoint.argparse.Namespace(output=str(output), repo_root=str(self.root), architecture='x64')
        loaded = (identity, 'b' * 64, self.source, {'cpu': empty_dir}, manifest)
        with patch.object(checkpoint, '_load_inputs', return_value=loaded):
            result = checkpoint.command_stamp(args)
        self.assertNotEqual(result, 0)
        self.assertIn('saved=false', output.read_text(encoding='utf-8'))
        self.assertFalse(manifest.exists())

    def test_command_stamp_identity_failure_reports_failure(self):
        output = self.base / 'github-output.txt'
        args = checkpoint.argparse.Namespace(output=str(output), repo_root=str(self.root), architecture='x64')
        with patch.object(checkpoint, '_load_inputs', side_effect=RuntimeError('pinned toolchain unavailable')):
            result = checkpoint.command_stamp(args)
        self.assertNotEqual(result, 0)
        self.assertIn('saved=false', output.read_text(encoding='utf-8'))

    def test_command_stamp_rejects_and_quarantines_invalid_tree(self):
        output = self.base / 'github-output.txt'
        manifest = self.base / 'checkpoint.json'
        invalid_text = self.cache.read_text(encoding='utf-8').replace(
            'RDT_ENABLE_VULKAN:BOOL=OFF', 'RDT_ENABLE_VULKAN:BOOL=ON', 1
        )
        self.cache.write_text(invalid_text, encoding='utf-8')
        identity = {'schema': checkpoint.SCHEMA, 'architecture': 'x64'}
        args = checkpoint.argparse.Namespace(output=str(output), repo_root=str(self.root), architecture='x64')
        loaded = (identity, 'c' * 64, self.source, {'cpu': self.cache_dir}, manifest)
        with patch.object(checkpoint, '_load_inputs', return_value=loaded):
            result = checkpoint.command_stamp(args)
        self.assertNotEqual(result, 0)
        self.assertIn('saved=false', output.read_text(encoding='utf-8'))
        self.assertFalse(manifest.exists())
        self.assertEqual(len(list(self.base.glob('rdt-x64-worker-cpu.rejected-*'))), 1)



if __name__ == "__main__":
    unittest.main(verbosity=2)


def test_windows_native_build_checkpoint_source_inventory_hashes_vulkan_selector_patch():
    import hashlib
    import importlib.util
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    helper = root / "rdt_connect/scripts/native_build_checkpoint.py"
    patch_rel = "backend/whisper_cpp/worker/patches/ggml-vulkan-physical-selector-v1.patch"
    sys.path.insert(0, str(helper.parent))
    try:
        spec = importlib.util.spec_from_file_location("_rdt_windows_checkpoint_selector_contract", helper)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)

    rows = module._source_inventory(root)
    matches = [row for row in rows if row.get("path") == patch_rel]
    assert len(matches) == 1
    expected = hashlib.sha256((root / patch_rel).read_bytes()).hexdigest()
    assert matches[0].get("sha256") == expected
