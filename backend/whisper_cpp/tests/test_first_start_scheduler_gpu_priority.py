import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from hardware.benchmark import run_first_start_benchmark


class FirstStartSchedulerGpuPriorityTests(unittest.TestCase):
    @staticmethod
    def context():
        return {
            "os": "linux",
            "architecture": "aarch64",
            "runtime_fingerprint": "gpu-priority-runtime",
            "worker_build": "gpu-priority-workers",
            "model_id": "test-model",
            "model_sha256": "a" * 64,
            "fixture_sha256": "b" * 64,
            "language": "auto",
        }

    @staticmethod
    def candidates():
        # Deliberately scramble discovery order. Unmeasured fallback ordering
        # must come from hardware class and memory, not enumeration order.
        return [
            {
                "candidate_id": "portable-cpu:cpu:host",
                "provider": "cpu",
                "identity_kind": "cpu",
                "identity_value": "host",
                "worker_path": "/test/rdt_whisper_worker",
                "worker_sha256": "1" * 64,
                "hardware_class": "cpu",
                "worker_variant": "cpu",
                "device": "Portable CPU",
                "capability_score": 1000,
                "dedicated_memory_bytes": 0,
                "eligible": True,
            },
            {
                "candidate_id": "arm-dotprod:cpu:host",
                "provider": "cpu",
                "identity_kind": "cpu",
                "identity_value": "host",
                "worker_path": "/test/rdt_whisper_worker_dotprod",
                "worker_sha256": "2" * 64,
                "hardware_class": "cpu",
                "worker_variant": "arm-dotprod",
                "device": "ARM dot-product CPU",
                "capability_score": 1,
                "dedicated_memory_bytes": 0,
                "eligible": True,
            },
            {
                "candidate_id": "cuda:pci:0000:01:00.0",
                "provider": "cuda",
                "identity_kind": "pci-bdf",
                "identity_value": "0000:01:00.0",
                "worker_path": "/test/rdt_whisper_worker_cuda",
                "worker_sha256": "3" * 64,
                "hardware_class": "pci:10de:2684",
                "worker_variant": "cuda",
                "device": "CUDA adapter",
                "capability_score": 100,
                "dedicated_memory_bytes": 8 * 1024**3,
                "eligible": True,
            },
            {
                "candidate_id": "vulkan:pci:0000:02:00.0",
                "provider": "vulkan",
                "identity_kind": "pci-bdf",
                "identity_value": "0000:02:00.0",
                "worker_path": "/test/rdt_whisper_worker_vulkan",
                "worker_sha256": "4" * 64,
                "hardware_class": "pci:1002:744c",
                "worker_variant": "vulkan",
                "device": "Dedicated Vulkan adapter",
                "capability_score": 1,
                "dedicated_memory_bytes": 12 * 1024**3,
                "eligible": True,
            },
        ]

    @staticmethod
    def measurement(candidate, context, inference_ms):
        return {
            "actual_provider": candidate["provider"],
            "identity_kind": candidate["identity_kind"],
            "identity_value": candidate["identity_value"],
            "model_sha256": context["model_sha256"],
            "fixture_sha256": context["fixture_sha256"],
            "transcript": "verified fixture transcript",
            "segments": [
                {"start": 0.0, "end": 1.0, "text": "verified fixture transcript"}
            ],
            "inference_times_ms": [
                inference_ms, inference_ms, inference_ms
            ],
            "audio_duration_ms": 12000.0,
            "load_ms": 2.0,
            "warmup_ms": 1.0,
        }

    def test_unmeasured_hardware_uses_dedicated_gpu_then_arm_cpu_order(self):
        candidates = self.candidates()
        context = self.context()
        attempted = []

        def runner(candidate, candidate_context):
            attempted.append(candidate["candidate_id"])
            return self.measurement(candidate, context, 10.0)

        with tempfile.TemporaryDirectory(prefix="rdt-first-start-gpu-order-") as td:
            report = run_first_start_benchmark(
                candidates,
                context,
                runner,
                cache_path=Path(td) / "first-start-profile.json",
                force=True,
                session_deadline_enabled=False,
                prefer_gpu_when_unmeasured=True,
            )

        expected = [
            "vulkan:pci:0000:02:00.0",
            "cuda:pci:0000:01:00.0",
            "arm-dotprod:cpu:host",
            "portable-cpu:cpu:host",
        ]
        self.assertEqual(attempted, expected)
        self.assertEqual(
            [item["candidate_id"] for item in report["candidate_order"]],
            expected,
        )
        self.assertEqual(report["status"], "measured")

    def test_fastest_freshly_measured_cpu_can_beat_gpu_candidates(self):
        candidates = self.candidates()
        context = self.context()
        attempted = []
        times = {
            "vulkan:pci:0000:02:00.0": 12.0,
            "cuda:pci:0000:01:00.0": 10.0,
            "arm-dotprod:cpu:host": 2.0,
            "portable-cpu:cpu:host": 8.0,
        }

        def runner(candidate, candidate_context):
            candidate_id = candidate["candidate_id"]
            attempted.append(candidate_id)
            return self.measurement(
                candidate, context, times[candidate_id]
            )

        with tempfile.TemporaryDirectory(prefix="rdt-first-start-measured-winner-") as td:
            report = run_first_start_benchmark(
                candidates,
                context,
                runner,
                cache_path=Path(td) / "first-start-profile.json",
                force=True,
                session_deadline_enabled=False,
                prefer_gpu_when_unmeasured=True,
            )

        self.assertEqual(len(attempted), 4)
        self.assertEqual(report["status"], "measured")
        self.assertEqual(report["selection_kind"], "measured")
        self.assertEqual(
            report["reason"], "fastest_qualified_median_inference"
        )
        self.assertEqual(
            report["selected_candidate_id"], "arm-dotprod:cpu:host"
        )
        self.assertEqual(
            report["selected_candidate"]["median_inference_ms"], 2.0
        )


    def test_candidate_specific_history_keeps_estimated_order_with_gpu_preference(self):
        candidates = self.candidates()
        context = self.context()
        attempted = []
        estimates = {
            "portable-cpu:cpu:host": (
                1.0, "exact_candidate_device_provider_worker_context"
            ),
            "arm-dotprod:cpu:host": (
                2.0, "no_compatible_performance_history"
            ),
            "cuda:pci:0000:01:00.0": (
                3.0, "no_compatible_performance_history"
            ),
            "vulkan:pci:0000:02:00.0": (
                4.0, "no_compatible_performance_history"
            ),
        }

        def historical_estimate(candidate, ranking_context, history):
            cost, evidence = estimates[candidate["candidate_id"]]
            return {
                "evidence": evidence,
                "sample_count": 1 if evidence.startswith("exact_") else 0,
                "confidence": 0.8,
                "qualification_probability": 0.9,
                "expected_qualification_ms": cost,
                "expected_cost_ms": cost,
            }

        def runner(candidate, candidate_context):
            attempted.append(candidate["candidate_id"])
            return self.measurement(candidate, context, 10.0)

        with patch(
            "hardware.benchmark._ranking_estimate",
            side_effect=historical_estimate,
        ):
            with tempfile.TemporaryDirectory(
                prefix="rdt-first-start-history-order-"
            ) as directory:
                report = run_first_start_benchmark(
                    candidates,
                    context,
                    runner,
                    cache_path=Path(directory) / "first-start-profile.json",
                    force=True,
                    session_deadline_enabled=False,
                    prefer_gpu_when_unmeasured=True,
                )

        expected = [
            "portable-cpu:cpu:host",
            "arm-dotprod:cpu:host",
            "cuda:pci:0000:01:00.0",
            "vulkan:pci:0000:02:00.0",
        ]
        self.assertEqual(attempted, expected)
        self.assertEqual(
            [item["candidate_id"] for item in report["candidate_order"]],
            expected,
        )
        self.assertEqual(report["status"], "measured")


if __name__ == "__main__":
    unittest.main()
