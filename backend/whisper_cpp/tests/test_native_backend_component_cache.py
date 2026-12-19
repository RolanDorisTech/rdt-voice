from __future__ import annotations

import hashlib
import json
import os
import subprocess
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import sys

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_DIRECTORY = REPO_ROOT / "rdt_connect" / "scripts"
sys.path.insert(0, str(SCRIPT_DIRECTORY))

import native_backend_component_cache as cache  # noqa: E402


class LinuxWorkerComponentCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.inputs_path = self.root / "inputs.json"
        source_paths = sorted(set(
            cache.COMPONENTS["cpu"]["source_paths"]
            + cache.COMPONENTS["cuda"]["source_paths"]
            + cache.COMPONENTS["vulkan"]["source_paths"]
            + ["backend/whisper_cpp/hardware", "licenses/third-party"]
        ))
        inventory = []
        for source in source_paths:
            path = source + "/fixture" if source in {
                "backend/whisper_cpp/worker", "backend/whisper_cpp/hardware", "licenses/third-party"
            } else source
            inventory.append([path, "100644", "file", "b" * 64, 1])
        inventory.sort(key=lambda row: row[0])
        inputs = {
            "platform": "linux",
            "architecture": "x64",
            "environment": {
                "runner": {
                    "runner_os": "Linux", "runner_arch": "X64",
                    "image_os": "ubuntu24", "image_version": "20261211.1",
                    "system": "Linux", "release": "6.8", "machine": "x86_64", "libc": "glibc|2.39",
                },
                "toolchain": {
                    "cmake": "cmake 3.30", "ninja": "1.12", "whisper_cpp_commit": "d" * 40,
                    "whisper_cpp_submodules": "clean", "cc": "gcc 14", "cxx": "g++ 14",
                    "linker": "GNU ld 2.42", "nvcc": "CUDA 13.5", "glslc": "shaderc 1.4",
                    "dpkg_inventory_sha256": "e" * 64,
                },
                "configuration": {
                    "target": "linux-x64", "whisper_cpp_pin": "d" * 40,
                    "cuda_architectures": "75-real;80-real;86-real;75-virtual",
                    "cpu_isa_baseline": "generic-x86-64-v1", "arm_dotprod_required": False,
                    "cuda_required": True, "vulkan_required": True,
                },
            },
            "source_paths": source_paths,
            "source_inventory": inventory,
        }
        fingerprint = hashlib.sha256(cache._canonical(inputs)).hexdigest()
        self.inputs_path.write_text(json.dumps({
            "schema": "rdt-connect-native-backend-bundle-inputs",
            "schema_version": 1,
            "artifact_name": "rdt-connect-backend-bundle-linux-x64",
            "input_fingerprint_sha256": fingerprint,
            "inputs": inputs,
        }), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {
            "GITHUB_REPOSITORY": "RolanDorisTech/rdt-voice",
            "GITHUB_REF": "refs/heads/validation/cache-test",
            "GITHUB_RUN_ID": "12345",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_SHA": "c" * 40,
        })
        self.env.start()
        self.inventory_hash = "b" * 64
        self.inventory_patch = mock.patch.object(
            cache, "_current_source_inventory", side_effect=lambda _root, _inputs, component: [
                [path + "/fixture" if path == "backend/whisper_cpp/worker" else path,
                 "100644", "file", self.inventory_hash, 1]
                for path in sorted(cache.COMPONENTS[component]["source_paths"])
            ],
        )
        self.inventory_patch.start()
        self.package_patch = mock.patch.object(
            cache, "_linux_vulkan_package_identity",
            return_value="glslc=1.4\nlibvulkan-dev=1.3\nspirv-headers=1.3",
        )
        self.package_patch.start()

    def tearDown(self) -> None:
        self.package_patch.stop()
        self.inventory_patch.stop()
        self.env.stop()
        self.temp.cleanup()

    def _worker(self, path: Path, machine: int = 62) -> Path:
        header = bytearray(64)
        header[:4] = b"\x7fELF"
        header[4] = 2
        header[5] = 1
        header[6] = 1
        struct.pack_into("<H", header, 18, machine)
        path.write_bytes(header)
        path.chmod(0o755)
        return path

    def test_keys_are_component_and_branch_specific(self) -> None:
        inputs = cache._load_inputs(self.inputs_path)
        _, cuda_context = cache._source_context(self.root, inputs, "cuda")
        _, vulkan_context = cache._source_context(self.root, inputs, "vulkan")
        self.assertNotEqual(cuda_context["fingerprint"], vulkan_context["fingerprint"])
        with mock.patch.dict(os.environ, {"GITHUB_REF": "refs/heads/another-branch"}):
            _, other = cache._source_context(self.root, inputs, "cuda")
        self.assertNotEqual(cuda_context["fingerprint"], other["fingerprint"])

    def test_create_rejects_symlink_worker_source(self) -> None:
        target = self._worker(self.root / "real-worker")
        link = self.root / "rdt_whisper_worker_cuda"
        link.symlink_to(target)
        cache_dir = self.root / "cache"
        with self.assertRaisesRegex(cache.ComponentCacheError, "worker source must not be a symlink"):
            cache.cmd_create(type("Args", (), {
                "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
                "worker": link, "cache_dir": cache_dir, "cpu_policy": None,
            })())
        self.assertFalse(cache_dir.exists())

    def test_create_rejects_symlink_cache_directory(self) -> None:
        worker = self._worker(self.root / "rdt_whisper_worker_cuda")
        real_cache = self.root / "real-cache"
        real_cache.mkdir()
        cache_link = self.root / "cache-link"
        cache_link.symlink_to(real_cache, target_is_directory=True)
        with self.assertRaisesRegex(cache.ComponentCacheError, "cache path must not be a symlink"):
            cache.cmd_create(type("Args", (), {
                "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
                "worker": worker, "cache_dir": cache_link, "cpu_policy": None,
            })())
        self.assertEqual(list(real_cache.iterdir()), [])

    def test_created_cache_verifies_and_stages_exact_worker(self) -> None:
        worker = self._worker(self.root / "rdt_whisper_worker_cuda")
        cache_dir = self.root / "cache"
        destination = self.root / "staged" / worker.name
        cache.cmd_create(type("Args", (), {
            "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
            "worker": worker, "cache_dir": cache_dir, "cpu_policy": None,
        })())
        cache.cmd_verify(type("Args", (), {
            "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
            "cache_dir": cache_dir, "destination": destination,
        })())
        self.assertEqual(destination.read_bytes(), worker.read_bytes())
        manifest = json.loads((cache_dir / "component-manifest.json").read_text())
        self.assertEqual(manifest["reuse_history"][-1]["consumed_by_run_id"], "12345")

    def test_changed_binary_is_rejected(self) -> None:
        worker = self._worker(self.root / "rdt_whisper_worker_cuda")
        cache_dir = self.root / "cache"
        cache.cmd_create(type("Args", (), {
            "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
            "worker": worker, "cache_dir": cache_dir, "cpu_policy": None,
        })())
        (cache_dir / worker.name).write_bytes(b"changed")
        with self.assertRaisesRegex(cache.ComponentCacheError, "ELF executable"):
            cache.cmd_verify(type("Args", (), {
                "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
                "cache_dir": cache_dir, "destination": self.root / "staged" / worker.name,
            })())

    def test_wrong_elf_architecture_is_rejected(self) -> None:
        worker = self._worker(self.root / "rdt_whisper_worker_cuda", machine=183)
        with self.assertRaisesRegex(cache.ComponentCacheError, "does not match Linux x64"):
            cache._validate_worker(worker, "x64", worker.name)

    def test_dotprod_is_rejected_for_x64(self) -> None:
        inputs = cache._load_inputs(self.inputs_path)
        with self.assertRaisesRegex(cache.ComponentCacheError, "only for Linux ARM64"):
            cache._context(inputs, "dotprod", [])

    def test_untracked_vulkan_selector_patch_is_hashed_by_explicit_allowlist(self) -> None:
        repo_root = self.root / "untracked-selector-repo"
        repo_root.mkdir()
        subprocess.run(
            ["git", "init"],
            cwd=repo_root,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        patch_file = repo_root / cache.VULKAN_SELECTOR_PATCH_PATH
        patch_file.parent.mkdir(parents=True)
        payload = b"untracked selector patch fixture"
        patch_file.write_bytes(payload)

        inventory = cache._git_source_inventory(
            repo_root, [cache.VULKAN_SELECTOR_PATCH_PATH]
        )
        self.assertEqual(
            inventory,
            [[
                cache.VULKAN_SELECTOR_PATCH_PATH,
                "100644",
                "file",
                hashlib.sha256(payload).hexdigest(),
                len(payload),
            ]],
        )

    def test_selector_patch_changes_only_vulkan_component_fingerprint(self) -> None:
        inputs = cache._load_inputs(self.inputs_path)
        original_rows = [list(row) for row in inputs["inputs"]["source_inventory"]]
        matching = [
            row for row in original_rows
            if row[0] == cache.VULKAN_SELECTOR_PATCH_PATH
        ]
        self.assertEqual(len(matching), 1)

        changed_rows = [list(row) for row in original_rows]
        for row in changed_rows:
            if row[0] == cache.VULKAN_SELECTOR_PATCH_PATH:
                row[3] = "a" * 64
                row[4] = int(row[4]) + 1

        package_identity = "glslc=1" + chr(10) + "libvulkan-dev=1" + chr(10) + "spirv-headers=1"
        with mock.patch.object(
            cache, "_linux_vulkan_package_identity", return_value=package_identity
        ):
            cpu_before = cache._context(inputs, "cpu", original_rows)
            cuda_before = cache._context(inputs, "cuda", original_rows)
            vulkan_before = cache._context(inputs, "vulkan", original_rows)
            cpu_after = cache._context(inputs, "cpu", changed_rows)
            cuda_after = cache._context(inputs, "cuda", changed_rows)
            vulkan_after = cache._context(inputs, "vulkan", changed_rows)

        def inventory_paths(context):
            return [str(row[0]) for row in context["identity"]["source_inventory"]]

        self.assertNotIn(cache.VULKAN_SELECTOR_PATCH_PATH, inventory_paths(cpu_before))
        self.assertNotIn(cache.VULKAN_SELECTOR_PATCH_PATH, inventory_paths(cuda_before))
        self.assertIn(cache.VULKAN_SELECTOR_PATCH_PATH, inventory_paths(vulkan_before))
        self.assertEqual(cpu_before["fingerprint"], cpu_after["fingerprint"])
        self.assertEqual(cuda_before["fingerprint"], cuda_after["fingerprint"])
        self.assertNotEqual(vulkan_before["fingerprint"], vulkan_after["fingerprint"])

    def test_cpu_policy_is_mandatory_and_target_specific(self) -> None:
        inputs = cache._load_inputs(self.inputs_path)
        self.assertEqual(
            cache._cpu_policy(inputs, "cpu", "generic-x86-64-v1"),
            {"verified": True, "baseline": "generic-x86-64-v1"},
        )
        with self.assertRaisesRegex(cache.ComponentCacheError, "requires verified ISA policy"):
            cache._cpu_policy(inputs, "cpu", "x86-64-v3")

    def test_changed_toolchain_changes_component_fingerprint(self) -> None:
        inputs = cache._load_inputs(self.inputs_path)
        _, original = cache._source_context(self.root, inputs, "cuda")
        inputs["inputs"]["environment"]["toolchain"]["nvcc"] = "CUDA 13.6"
        _, changed = cache._source_context(self.root, inputs, "cuda")
        self.assertNotEqual(original["fingerprint"], changed["fingerprint"])

    def test_installed_package_inventory_changes_every_component_fingerprint(self) -> None:
        inputs = cache._load_inputs(self.inputs_path)
        for component in ("cpu", "cuda", "vulkan"):
            with self.subTest(component=component):
                _, original = cache._source_context(self.root, inputs, component)
                inputs["inputs"]["environment"]["toolchain"]["dpkg_inventory_sha256"] = "f" * 64
                _, changed = cache._source_context(self.root, inputs, component)
                self.assertNotEqual(original["fingerprint"], changed["fingerprint"])
                inputs["inputs"]["environment"]["toolchain"]["dpkg_inventory_sha256"] = "e" * 64

    def test_vulkan_package_versions_are_part_of_only_the_vulkan_fingerprint(self) -> None:
        inputs = cache._load_inputs(self.inputs_path)
        with mock.patch.object(cache, "_linux_vulkan_package_identity", return_value="glslc=1\nlibvulkan-dev=1\nspirv-headers=1"):
            _, original_vulkan = cache._source_context(self.root, inputs, "vulkan")
        with mock.patch.object(cache, "_linux_vulkan_package_identity", return_value="glslc=2\nlibvulkan-dev=1\nspirv-headers=1"):
            _, changed_vulkan = cache._source_context(self.root, inputs, "vulkan")
            _, cuda_context = cache._source_context(self.root, inputs, "cuda")
        self.assertNotEqual(original_vulkan["fingerprint"], changed_vulkan["fingerprint"])
        self.assertEqual(cuda_context["identity"]["environment"]["toolchain"]["nvcc"], "CUDA 13.5")

    def test_changed_component_source_invalidates_fingerprint(self) -> None:
        inputs = cache._load_inputs(self.inputs_path)
        _, original = cache._source_context(self.root, inputs, "cuda")
        self.inventory_hash = "a" * 64
        _, changed = cache._source_context(self.root, inputs, "cuda")
        self.assertNotEqual(original["fingerprint"], changed["fingerprint"])

    def test_invalid_input_fingerprint_is_rejected(self) -> None:
        document = json.loads(self.inputs_path.read_text(encoding="utf-8"))
        document["inputs"]["environment"]["toolchain"]["nvcc"] = "CUDA 99"
        self.inputs_path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(cache.ComponentCacheError, "fingerprint does not match"):
            cache._load_inputs(self.inputs_path)

    def test_cache_manifest_symlink_is_rejected(self) -> None:
        worker = self._worker(self.root / "rdt_whisper_worker_cuda")
        cache_dir = self.root / "cache"
        cache.cmd_create(type("Args", (), {
            "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
            "worker": worker, "cache_dir": cache_dir, "cpu_policy": None,
        })())
        manifest_path = cache_dir / "component-manifest.json"
        original = self.root / "original-manifest.json"
        original.write_bytes(manifest_path.read_bytes())
        manifest_path.unlink()
        manifest_path.symlink_to(original)
        with self.assertRaisesRegex(cache.ComponentCacheError, "manifest is missing or unsafe"):
            cache.cmd_verify(type("Args", (), {
                "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
                "cache_dir": cache_dir, "destination": self.root / "staged" / worker.name,
            })())

    def test_cache_create_refuses_nonempty_directory(self) -> None:
        worker = self._worker(self.root / "rdt_whisper_worker_cuda")
        cache_dir = self.root / "cache"
        cache_dir.mkdir()
        (cache_dir / "unexpected.txt").write_text("do not overwrite", encoding="utf-8")
        with self.assertRaisesRegex(cache.ComponentCacheError, "non-empty directory"):
            cache.cmd_create(type("Args", (), {
                "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
                "worker": worker, "cache_dir": cache_dir, "cpu_policy": None,
            })())

    def test_cached_runner_mismatch_is_rejected(self) -> None:
        worker = self._worker(self.root / "rdt_whisper_worker_cuda")
        cache_dir = self.root / "cache"
        cache.cmd_create(type("Args", (), {
            "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
            "worker": worker, "cache_dir": cache_dir, "cpu_policy": None,
        })())
        manifest_path = cache_dir / "component-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["producer"]["runner"]["image_version"] = "different-image"
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(cache.ComponentCacheError, "runner identity"):
            cache.cmd_verify(type("Args", (), {
                "repo_root": self.root, "inputs": self.inputs_path, "component": "cuda",
                "cache_dir": cache_dir, "destination": self.root / "staged" / worker.name,
            })())


if __name__ == "__main__":
    unittest.main()
