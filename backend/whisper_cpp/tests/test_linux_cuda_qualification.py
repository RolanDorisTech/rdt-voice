from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from backend.whisper_cpp.scripts.qualify_linux_cuda import (
    cuda_architecture_value,
    normalize_pci_bdf,
    parse_cuda_probe_output,
    parse_nvidia_smi_csv,
    safe_benchmark_result,
    validate_cuda_candidate_inventory,
    _version_string,
    _write_failure_evidence,
    _atomic_private_json,
    _require_unused_evidence_path,
    nvcc_gencode_arguments,
    _worker_build_cache_key,
    _worker_build_source_identity,
    _load_cached_cuda_worker,
    _publish_cached_cuda_worker,
)


class LinuxCudaQualificationTests(unittest.TestCase):
    def setUp(self):
        self.nvidia = {
            "0000:01:00.0": {
                "pci_bdf": "0000:01:00.0",
                "driver_version": "580.95.05",
                "compute_capability": (7, 5),
                "cuda_ordinal": 0,
            },
            "0000:02:00.0": {
                "pci_bdf": "0000:02:00.0",
                "driver_version": "580.95.05",
                "compute_capability": (7, 5),
                "cuda_ordinal": 1,
            },
        }

    def candidate(self, bdf: str, selector: str) -> dict:
        return {
            "candidate_id": f"rdt_whisper_worker_cuda:cuda:{bdf}",
            "provider": "cuda",
            "identity_kind": "pci-bdf",
            "identity_value": bdf,
            "fallback_usable": True,
            "vendor_id": "10de",
            "driver": "nvidia",
            "driver_version": "580.95.05",
            "runtime_selector_kind": "cuda-ordinal",
            "runtime_selector": selector,
        }

    def test_normalizes_four_and_eight_digit_pci_domains(self):
        self.assertEqual(normalize_pci_bdf("0000:01:00.0"), "0000:01:00.0")
        self.assertEqual(normalize_pci_bdf("00000000:01:00.0"), "0000:01:00.0")
        self.assertEqual(normalize_pci_bdf("00000001:0A:1f.7"), "0001:0a:1f.7")

    def test_rejects_malformed_or_out_of_range_pci_domains(self):
        for value in ("01:00.0", "0000:01:00.8", "00010000:01:00.0", "no-device"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_pci_bdf(value)

    def test_parses_nvidia_smi_devices_by_stable_bdf(self):
        text = (
            "0, NVIDIA T4, GPU-00000000-0000-0000-0000-000000000001, "
            "00000000:01:00.0, 580.95.05, 16384, 7.5\n"
            "1, NVIDIA T4, GPU-00000000-0000-0000-0000-000000000002, "
            "00000000:02:00.0, 580.95.05, 16384, 7.5\n"
        )
        devices = parse_nvidia_smi_csv(text)
        self.assertEqual(set(devices), {"0000:01:00.0", "0000:02:00.0"})
        self.assertEqual(devices["0000:02:00.0"]["nvidia_smi_index"], 1)
        self.assertEqual(devices["0000:01:00.0"]["memory_total_mib"], 16384)
        self.assertEqual(devices["0000:02:00.0"]["compute_capability"], (7, 5))

    def test_rejects_duplicate_or_incomplete_nvidia_smi_identity(self):
        row = (
            "0, NVIDIA T4, GPU-00000000-0000-0000-0000-000000000001, "
            "00000000:01:00.0, 580.95.05, 16384, 7.5"
        )
        with self.assertRaisesRegex(ValueError, "duplicate"):
            parse_nvidia_smi_csv(row + "\n" + row)
        with self.assertRaises(ValueError):
            parse_nvidia_smi_csv("0, NVIDIA T4, GPU-X, N/A, 580.95.05, 16384")

    def test_rejects_duplicate_nvidia_smi_index_or_gpu_uuid(self):
        first = (
            "0, NVIDIA T4, GPU-00000000-0000-0000-0000-000000000001, "
            "00000000:01:00.0, 580.95.05, 16384, 7.5"
        )
        duplicate_index = (
            "0, NVIDIA T4, GPU-00000000-0000-0000-0000-000000000002, "
            "00000000:02:00.0, 580.95.05, 16384, 7.5"
        )
        duplicate_uuid = (
            "1, NVIDIA T4, GPU-00000000-0000-0000-0000-000000000001, "
            "00000000:02:00.0, 580.95.05, 16384, 7.5"
        )
        with self.assertRaisesRegex(ValueError, "duplicate_device_index"):
            parse_nvidia_smi_csv(first + "\n" + duplicate_index)
        with self.assertRaisesRegex(ValueError, "duplicate_device_uuid"):
            parse_nvidia_smi_csv(first + "\n" + duplicate_uuid)

    def test_architecture_list_uses_sass_for_each_cc_and_one_ptx(self):
        self.assertEqual(
            cuda_architecture_value([
                {"compute_capability": (7, 5)},
                {"compute_capability": (8, 6)},
                {"compute_capability": (8, 6)},
            ]),
            "75-real;86-real;86-virtual",
        )

    def test_architecture_list_rejects_empty_or_invalid_capability(self):
        with self.assertRaises(ValueError):
            cuda_architecture_value([])
        with self.assertRaises(ValueError):
            cuda_architecture_value([{"compute_capability": (7, 10)}])
        with self.assertRaises(ValueError):
            cuda_architecture_value([{"compute_capability": (True, 5)}])

    def test_nvcc_probe_arguments_include_each_sass_and_exactly_one_ptx(self):
        self.assertEqual(
            nvcc_gencode_arguments("75-real;86-real;86-virtual"),
            [
                "-gencode", "arch=compute_75,code=sm_75",
                "-gencode", "arch=compute_86,code=sm_86",
                "-gencode", "arch=compute_86,code=compute_86",
            ],
        )
        with self.assertRaisesRegex(ValueError, "one_ptx"):
            nvcc_gencode_arguments("75-real;75-virtual;86-virtual")
        with self.assertRaisesRegex(ValueError, "requires_sass"):
            nvcc_gencode_arguments("75-virtual")

    def test_parses_runtime_probe_with_physical_pci_identity(self):
        output = (
            "RDT_CUDA_VERSIONS\t13050\t13050\n"
            "RDT_CUDA_DEVICE\t0\t00000000:01:00.0\t7\t5\t17179869184\tNVIDIA T4\tKERNEL_OK\n"
            "RDT_CUDA_DEVICE\t1\t00000000:02:00.0\t7\t5\t17179869184\tNVIDIA T4\tKERNEL_OK\n"
        )
        versions, devices = parse_cuda_probe_output(output)
        self.assertEqual(versions, {"runtime": 13050, "driver_api": 13050})
        self.assertEqual(devices["0000:02:00.0"]["cuda_ordinal"], 1)
        self.assertEqual(devices["0000:01:00.0"]["compute_capability"], (7, 5))
        self.assertTrue(devices["0000:01:00.0"]["kernel_execution_verified"])

    def test_runtime_version_integer_is_decoded_using_cuda_encoding(self):
        self.assertEqual(_version_string(13050), "13.5")
        self.assertEqual(_version_string(12011), "12.1.1")
        with self.assertRaisesRegex(ValueError, "version_invalid"):
            _version_string(0)

    def test_runtime_probe_rejects_unknown_rows_duplicate_ordinals_and_gaps(self):
        with self.assertRaisesRegex(ValueError, "schema_invalid"):
            parse_cuda_probe_output("unexpected probe banner\n")
        duplicate_ordinal = (
            "RDT_CUDA_VERSIONS\t13050\t13050\n"
            "RDT_CUDA_DEVICE\t0\t0000:01:00.0\t7\t5\t1000\tT4\tKERNEL_OK\n"
            "RDT_CUDA_DEVICE\t0\t0000:02:00.0\t7\t5\t1000\tT4\tKERNEL_OK\n"
        )
        with self.assertRaisesRegex(ValueError, "duplicate_ordinal"):
            parse_cuda_probe_output(duplicate_ordinal)
        gap = (
            "RDT_CUDA_VERSIONS\t13050\t13050\n"
            "RDT_CUDA_DEVICE\t1\t0000:01:00.0\t7\t5\t1000\tT4\tKERNEL_OK\n"
        )
        with self.assertRaisesRegex(ValueError, "not_contiguous"):
            parse_cuda_probe_output(gap)
        kernel_failure = (
            "RDT_CUDA_VERSIONS\t13050\t13050\n"
            "RDT_CUDA_DEVICE\t0\t0000:01:00.0\t7\t5\t1000\tT4\tKERNEL_FAIL_2\n"
        )
        with self.assertRaisesRegex(ValueError, "kernel_execution_not_verified"):
            parse_cuda_probe_output(kernel_failure)

    def test_evidence_destination_existing_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "evidence.json"
            _require_unused_evidence_path(destination)
            destination.write_text("prior evidence", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "already_exists"):
                _require_unused_evidence_path(destination)

    def test_evidence_destination_dangling_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / "evidence.json"
            destination.symlink_to(root / "missing-target.json")
            self.assertFalse(destination.exists())
            with self.assertRaisesRegex(RuntimeError, "must_not_be_symlink"):
                _require_unused_evidence_path(destination)

    @unittest.skipUnless(os.name == "posix", "Private mode-bit checks require POSIX")
    @unittest.skipUnless(os.name == "posix", "Private file mode checks require POSIX")
    def test_failure_evidence_is_written_private_without_user_content(self):
        with tempfile.TemporaryDirectory() as directory:
            work_dir = Path(directory) / "work"
            args = SimpleNamespace(work_dir=work_dir, output=None)
            _write_failure_evidence(args, RuntimeError("nvidia_driver_missing"))
            path = work_dir / "evidence" / "cuda-qualification.json"
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "failed")
            self.assertEqual(payload["failure"]["reason"], "nvidia_driver_missing")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertNotIn("transcript", json.dumps(payload))
            with self.assertRaisesRegex(RuntimeError, "already_exists"):
                _atomic_private_json(path, {"status": "replacement_must_not_overwrite"})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["status"], "failed")

    def test_runtime_probe_rejects_duplicate_bdf_or_missing_versions(self):
        duplicate = (
            "RDT_CUDA_VERSIONS\t13050\t13050\n"
            "RDT_CUDA_DEVICE\t0\t0000:01:00.0\t7\t5\t1000\tT4\tKERNEL_OK\n"
            "RDT_CUDA_DEVICE\t1\t00000000:01:00.0\t7\t5\t1000\tT4\tKERNEL_OK\n"
        )
        with self.assertRaisesRegex(ValueError, "duplicate"):
            parse_cuda_probe_output(duplicate)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            parse_cuda_probe_output("RDT_CUDA_DEVICE\t0\t0000:01:00.0\t7\t5\t1000\tT4\tKERNEL_OK\n")

    def test_candidate_inventory_requires_exact_runtime_set_and_bound_nvidia(self):
        candidates = [
            self.candidate("0000:01:00.0", "0"),
            self.candidate("0000:02:00.0", "1"),
        ]
        result = validate_cuda_candidate_inventory(candidates, self.nvidia)
        self.assertEqual(set(result), set(self.nvidia))
        self.assertEqual(result["0000:02:00.0"]["runtime_selector"], "1")

    def test_candidate_inventory_rejects_missing_identity_or_incomplete_mapping(self):
        invalid = self.candidate("0000:01:00.0", "0")
        invalid["identity_kind"] = "unavailable"
        with self.assertRaisesRegex(ValueError, "identity"):
            validate_cuda_candidate_inventory([invalid], self.nvidia)
        with self.assertRaisesRegex(ValueError, "inventory_mismatch"):
            validate_cuda_candidate_inventory([self.candidate("0000:01:00.0", "0")], self.nvidia)

    def test_candidate_inventory_rejects_wrong_vendor_or_driver(self):
        for key, value in (("vendor_id", "1002"), ("driver", "nouveau"), ("provider", "vulkan")):
            candidate = self.candidate("0000:01:00.0", "0")
            candidate[key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "unverified"):
                validate_cuda_candidate_inventory([candidate], {"0000:01:00.0": self.nvidia["0000:01:00.0"]})

    def test_candidate_inventory_rejects_stale_driver_or_selector(self):
        candidate = self.candidate("0000:01:00.0", "0")
        candidate["driver_version"] = "old-driver"
        with self.assertRaisesRegex(ValueError, "driver_version"):
            validate_cuda_candidate_inventory([candidate], {"0000:01:00.0": self.nvidia["0000:01:00.0"]})
        candidate = self.candidate("0000:01:00.0", "gpu-zero")
        with self.assertRaisesRegex(ValueError, "selector"):
            validate_cuda_candidate_inventory([candidate], {"0000:01:00.0": self.nvidia["0000:01:00.0"]})
        candidate = self.candidate("0000:01:00.0", "1")
        with self.assertRaisesRegex(ValueError, "selector_ordinal_mapping_mismatch"):
            validate_cuda_candidate_inventory([candidate], {"0000:01:00.0": self.nvidia["0000:01:00.0"]})

    def test_safe_result_records_metrics_but_not_private_transcript_content(self):
        candidate = self.candidate("0000:01:00.0", "0")
        candidate["candidate_id"] = "candidate-1"
        result = {
            "candidate_id": "candidate-1", "actual_provider": "cuda",
            "identity_kind": "pci-bdf", "identity_value": "0000:01:00.0",
            "device": "NVIDIA T4", "architecture": "x64", "worker_variant": "cuda",
            "worker_version": "whisper.cpp/v1.9.5", "model_sha256": "a" * 64,
            "fixture_sha256": "b" * 64, "transcript": "private transcript",
            "segments": [{"start": 0.0, "end": 1.0, "text": "private segment"}],
            "inference_times_ms": [100.0, 110.0, 105.0], "median_inference_ms": 105.0,
            "mean_inference_ms": 105.0, "variance_inference_ms2": 16.667,
            "audio_duration_ms": 1000.0, "load_ms": 50.0, "warmup_ms": 120.0,
            "total_ms": 600.0,
        }
        safe = safe_benchmark_result(result, candidate)
        self.assertEqual(safe["status"], "qualified")
        self.assertEqual(safe["segment_count"], 1)
        self.assertAlmostEqual(safe["real_time_factor"], 0.105)
        self.assertNotIn("transcript", safe)
        self.assertNotIn("segments", safe)
        self.assertNotIn("private transcript", repr(safe))

    def test_safe_result_rejects_cpu_fallback_wrong_bdf_and_wrong_engine_revision(self):
        candidate = self.candidate("0000:01:00.0", "0")
        candidate["candidate_id"] = "candidate-1"
        result = {
            "candidate_id": "candidate-1", "actual_provider": "cuda",
            "identity_kind": "pci-bdf", "identity_value": "0000:01:00.0",
            "worker_version": "whisper.cpp/v1.9.5", "transcript": "text",
            "segments": [{"text": "segment"}], "inference_times_ms": [10.0, 11.0],
            "model_sha256": "a" * 64, "fixture_sha256": "b" * 64,
        }
        with self.assertRaisesRegex(RuntimeError, "provider"):
            safe_benchmark_result(dict(result, actual_provider="cpu"), candidate)
        with self.assertRaisesRegex(RuntimeError, "identity_mismatch"):
            safe_benchmark_result(dict(result, identity_value="0000:02:00.0"), candidate)
        with self.assertRaisesRegex(RuntimeError, "engine_version"):
            safe_benchmark_result(dict(result, worker_version="whisper.cpp/other"), candidate)

    def test_safe_result_requires_at_least_two_repetitions(self):
        candidate = self.candidate("0000:01:00.0", "0")
        candidate["candidate_id"] = "candidate-1"
        result = {
            "candidate_id": "candidate-1", "actual_provider": "cuda",
            "identity_kind": "pci-bdf", "identity_value": "0000:01:00.0",
            "worker_version": "whisper.cpp/v1.9.5", "transcript": "text",
            "segments": [{"text": "segment"}], "inference_times_ms": [10.0],
            "model_sha256": "a" * 64, "fixture_sha256": "b" * 64,
        }
        with self.assertRaisesRegex(RuntimeError, "repetitions"):
            safe_benchmark_result(result, candidate)

    def test_candidate_requires_valid_nvidia_driver_version_for_qualification(self) -> None:
        runtime = {"0000:01:00.0": self.nvidia["0000:01:00.0"]}
        for invalid_version in (None, "", "unknown", "580.95.05-beta"):
            with self.subTest(driver_version=invalid_version):
                candidate = self.candidate("0000:01:00.0", "0")
                candidate["driver_version"] = invalid_version
                with self.assertRaisesRegex(
                    ValueError,
                    "rdt_cuda_candidate_driver_version_missing_or_invalid",
                ):
                    validate_cuda_candidate_inventory([candidate], runtime)


@unittest.skipUnless(os.name == "posix", "Linux worker cache ownership requires POSIX")
class CudaWorkerBuildCacheTests(unittest.TestCase):
    def test_build_cache_round_trip_and_input_change_miss(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cuda-cache-") as directory:
            root = Path(directory)
            source = root / "worker"
            source.write_bytes(b"verified CUDA worker")
            source.chmod(0o755)
            cache = root / "cache"
            inputs = {"architecture": "75-real;75-virtual", "toolchain": "nvcc-13.5"}

            published = _publish_cached_cuda_worker(cache, source, inputs)
            loaded, status = _load_cached_cuda_worker(cache, inputs)
            self.assertEqual(status, "hit")
            self.assertEqual(loaded, published)
            self.assertEqual(loaded.read_bytes(), source.read_bytes())

            changed = dict(inputs, architecture="86-real;86-virtual")
            changed_worker, changed_status = _load_cached_cuda_worker(cache, changed)
            self.assertIsNone(changed_worker)
            self.assertEqual(changed_status, "cache_entry_missing")


    def test_build_cache_rejects_symlinked_cache_root(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cuda-cache-root-link-") as directory:
            root = Path(directory)
            worker = root / "worker"
            worker.write_bytes(b"verified worker")
            worker.chmod(0o755)

            real_cache = root / "real-cache"
            inputs = {"architecture": "75-real;75-virtual"}
            _publish_cached_cuda_worker(real_cache, worker, inputs)

            cache_link = root / "cache-link"
            cache_link.symlink_to(real_cache, target_is_directory=True)

            loaded, status = _load_cached_cuda_worker(cache_link, inputs)
            self.assertIsNone(loaded)
            self.assertEqual(status, "cache_root_symlink")

    def test_build_cache_rejects_symlinked_cache_entry(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cuda-cache-entry-link-") as directory:
            root = Path(directory)
            worker = root / "worker"
            worker.write_bytes(b"verified worker")
            worker.chmod(0o755)

            cache = root / "cache"
            inputs = {"architecture": "75-real;75-virtual"}
            published = _publish_cached_cuda_worker(cache, worker, inputs)

            entry = published.parent
            preserved_entry = root / "preserved-entry"
            entry.rename(preserved_entry)
            entry.symlink_to(preserved_entry, target_is_directory=True)

            loaded, status = _load_cached_cuda_worker(cache, inputs)
            self.assertIsNone(loaded)
            self.assertEqual(status, "cache_entry_missing")
            self.assertTrue((preserved_entry / "manifest.json").is_file())

    def test_build_cache_rejects_equal_size_binary_tampering(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cuda-cache-") as directory:
            root = Path(directory)
            source = root / "worker"
            source.write_bytes(b"original!")
            source.chmod(0o755)
            cache = root / "cache"
            inputs = {"architecture": "75-real;75-virtual"}

            published = _publish_cached_cuda_worker(cache, source, inputs)
            published.write_bytes(b"tampered!")
            published.chmod(0o755)

            loaded, status = _load_cached_cuda_worker(cache, inputs)
            self.assertIsNone(loaded)
            self.assertEqual(status, "cache_worker_hash_mismatch")

    def test_build_cache_rejects_symlinked_worker(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cuda-cache-") as directory:
            root = Path(directory)
            source = root / "worker"
            source.write_bytes(b"original worker")
            source.chmod(0o755)
            outside = root / "outside"
            outside.write_bytes(b"outside worker")
            cache = root / "cache"
            inputs = {"architecture": "75-real;75-virtual"}

            published = _publish_cached_cuda_worker(cache, source, inputs)
            published.unlink()
            published.symlink_to(outside)
            loaded, status = _load_cached_cuda_worker(cache, inputs)
            self.assertIsNone(loaded)
            self.assertEqual(status, "cache_worker_missing_or_unsafe")
            self.assertEqual(outside.read_bytes(), b"outside worker")

    def test_build_source_fingerprint_changes_when_worker_source_changes(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cuda-inputs-") as directory:
            root = Path(directory)
            files = (
                "rdt_connect/scripts/cuda_architecture_policy.py",
                "backend/whisper_cpp/engine-pins.json",
                "backend/whisper_cpp/scripts/verify_engine_checkout.py",
                "backend/whisper_cpp/scripts/qualify_linux_cuda.py",
                "backend/whisper_cpp/worker/CMakeLists.txt",
                "backend/whisper_cpp/worker/rdt_whisper_worker.cpp",
            )
            for relative in files:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f"input:{relative}\n", encoding="utf-8")

            first = _worker_build_source_identity(root)
            worker_source = root / "backend/whisper_cpp/worker/rdt_whisper_worker.cpp"
            worker_source.write_text("changed worker source\n", encoding="utf-8")
            second = _worker_build_source_identity(root)
            self.assertNotEqual(first["sha256"], second["sha256"])
            self.assertEqual(first["file_count"], len(files))


    def test_build_cache_rejects_insecure_cache_root_permissions(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cuda-cache-root-mode-") as directory:
            root = Path(directory)
            source = root / "worker"
            source.write_bytes(b"verified worker")
            source.chmod(0o755)
            cache = root / "cache"
            inputs = {"architecture": "75-real;75-virtual"}
            _publish_cached_cuda_worker(cache, source, inputs)

            cache.chmod(0o755)
            loaded, status = _load_cached_cuda_worker(cache, inputs)
            self.assertIsNone(loaded)
            self.assertEqual(status, "cache_root_permissions_insecure")

    def test_build_cache_rejects_insecure_cache_entry_permissions(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cuda-cache-entry-mode-") as directory:
            root = Path(directory)
            source = root / "worker"
            source.write_bytes(b"verified worker")
            source.chmod(0o755)
            cache = root / "cache"
            inputs = {"architecture": "75-real;75-virtual"}
            published = _publish_cached_cuda_worker(cache, source, inputs)

            published.parent.chmod(0o755)
            loaded, status = _load_cached_cuda_worker(cache, inputs)
            self.assertIsNone(loaded)
            self.assertEqual(status, "cache_entry_permissions_insecure")

    def test_build_cache_rejects_insecure_manifest_permissions(self):
        with tempfile.TemporaryDirectory(prefix="rdt-cuda-cache-manifest-mode-") as directory:
            root = Path(directory)
            source = root / "worker"
            source.write_bytes(b"verified worker")
            source.chmod(0o755)
            cache = root / "cache"
            inputs = {"architecture": "75-real;75-virtual"}
            published = _publish_cached_cuda_worker(cache, source, inputs)

            (published.parent / "manifest.json").chmod(0o644)
            loaded, status = _load_cached_cuda_worker(cache, inputs)
            self.assertIsNone(loaded)
            self.assertEqual(status, "cache_manifest_permissions_insecure")


if __name__ == "__main__":
    unittest.main()
