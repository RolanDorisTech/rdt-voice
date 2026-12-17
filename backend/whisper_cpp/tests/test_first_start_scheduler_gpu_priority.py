import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from hardware.first_start import (
    _cpu_readiness_fallback_allowed,
    _gpu_first_start_candidates,
)

from hardware.benchmark import (
    _benchmark_cohort_key,
    _build_benchmark_cohorts,
    _allocate_candidate_timeout_seconds,
    run_first_start_benchmark,
)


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
                "device_type": "discrete",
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
                "device_type": "discrete",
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

    def test_cuda_precedes_vulkan_for_same_nvidia_adapter_even_with_slower_history(self):
        candidates = self.candidates()
        cuda = next(item for item in candidates if item["provider"] == "cuda")
        vulkan = next(item for item in candidates if item["provider"] == "vulkan")
        vulkan.update({
            "identity_value": cuda["identity_value"],
            "hardware_class": cuda["hardware_class"],
            "vendor_id": "10de",
            "device_type": "discrete",
            "dedicated_memory_bytes": cuda["dedicated_memory_bytes"],
        })
        context = self.context()
        attempted = []
        estimated_costs = {
            cuda["candidate_id"]: 100.0,
            vulkan["candidate_id"]: 1.0,
            "arm-dotprod:cpu:host": 50.0,
            "portable-cpu:cpu:host": 50.0,
        }

        def estimate(candidate, ranking_context, history):
            cost = estimated_costs[candidate["candidate_id"]]
            return {
                "evidence": "exact_candidate_device_provider_worker_context",
                "sample_count": 3,
                "confidence": 1.0,
                "qualification_probability": 1.0,
                "expected_qualification_ms": cost,
                "expected_cost_ms": cost,
            }

        def runner(candidate, candidate_context):
            attempted.append(candidate["candidate_id"])
            return self.measurement(candidate, context, 10.0)

        with patch("hardware.benchmark._ranking_estimate", side_effect=estimate):
            with tempfile.TemporaryDirectory(prefix="rdt-cuda-same-gpu-") as td:
                run_first_start_benchmark(
                    candidates,
                    context,
                    runner,
                    cache_path=Path(td) / "first-start-profile.json",
                    force=True,
                    session_deadline_enabled=False,
                    prefer_gpu_when_unmeasured=True,
                )

        self.assertEqual(
            attempted[:2],
            ["cuda:pci:0000:01:00.0", "vulkan:pci:0000:02:00.0"],
        )

    def test_first_start_gpu_filter_excludes_cpu_workers(self):
        selected = _gpu_first_start_candidates(self.candidates())
        self.assertEqual(
            {item["provider"] for item in selected},
            {"cuda", "vulkan"},
        )
        self.assertEqual(
            {item["candidate_id"] for item in selected},
            {"cuda:pci:0000:01:00.0", "vulkan:pci:0000:02:00.0"},
        )

    def test_first_start_comparison_measures_gpu_candidates_only(self):
        candidates = _gpu_first_start_candidates(self.candidates())
        context = self.context()
        attempted = []
        times = {
            "vulkan:pci:0000:02:00.0": 12.0,
            "cuda:pci:0000:01:00.0": 10.0,
        }

        def runner(candidate, candidate_context):
            candidate_id = candidate["candidate_id"]
            attempted.append(candidate_id)
            return self.measurement(candidate, context, times[candidate_id])

        with tempfile.TemporaryDirectory(prefix="rdt-first-start-gpu-only-") as td:
            report = run_first_start_benchmark(
                candidates,
                context,
                runner,
                cache_path=Path(td) / "first-start-profile.json",
                force=True,
                session_deadline_enabled=False,
                prefer_gpu_when_unmeasured=True,
            )

        self.assertEqual(set(attempted), set(times))
        self.assertEqual(len(attempted), 2)
        self.assertEqual(report["status"], "measured")
        self.assertEqual(
            report["selected_candidate_id"],
            "cuda:pci:0000:01:00.0",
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
            "cuda:pci:0000:01:00.0",
            "vulkan:pci:0000:02:00.0",
            "arm-dotprod:cpu:host",
            "portable-cpu:cpu:host",
        ]
        self.assertEqual(attempted, expected)
        self.assertEqual(
            [item["candidate_id"] for item in report["candidate_order"]],
            expected,
        )
        self.assertEqual(report["status"], "measured")


    def test_distinct_discrete_devices_remain_separate_benchmark_candidates(self):
        candidates = self.candidates()
        cuda = next(item for item in candidates if item["provider"] == "cuda")
        cuda.update({
            "hardware_class": "pci:10de:2684",
            "device_type": "discrete",
            "dedicated_memory_bytes": 16 * 1024**3,
        })
        sibling = dict(cuda)
        sibling.update({
            "candidate_id": "cuda:pci:0000:03:00.0",
            "identity_value": "0000:03:00.0",
            "runtime_selector": "1",
            "device": "Second NVIDIA adapter",
            "capability_score": 200,
        })

        cohorts, representatives, equivalent = _build_benchmark_cohorts(
            [cuda, sibling], self.context()
        )
        self.assertEqual(len(cohorts), 2)
        self.assertEqual(len(representatives), 2)
        self.assertEqual(
            sorted(item["candidate_id"] for item in representatives),
            ["cuda:pci:0000:01:00.0", "cuda:pci:0000:03:00.0"],
        )
        self.assertEqual(equivalent, [])

    def test_distinct_integrated_devices_remain_separate_without_vram_inflation(self):
        candidates = self.candidates()
        vulkan = next(item for item in candidates if item["provider"] == "vulkan")
        vulkan.update({
            "hardware_class": "pci:8086:9a49",
            "vendor_id": "8086",
            "device_id": "9a49",
            "device_type": "integrated",
            "device_memory_bytes": 128 * 1024**3,
            "dedicated_memory_bytes": 0,
        })
        sibling = dict(vulkan)
        sibling.update({
            "candidate_id": "vulkan:pci:0000:03:00.0",
            "identity_value": "0000:03:00.0",
            "runtime_selector": "1",
            "device": "Second Intel integrated adapter",
        })

        cohorts, representatives, equivalent = _build_benchmark_cohorts(
            [vulkan, sibling], self.context()
        )
        self.assertEqual(len(cohorts), 2)
        self.assertEqual(len(representatives), 2)
        self.assertEqual(
            sorted(item["identity_value"] for item in representatives),
            ["0000:02:00.0", "0000:03:00.0"],
        )
        self.assertEqual(equivalent, [])

    def test_provider_hardware_worker_driver_runtime_and_model_split_cohorts(self):
        candidates = self.candidates()
        cuda = next(item for item in candidates if item["provider"] == "cuda")
        cuda.update({
            "driver": "nvidia",
            "driver_version": "555.42",
            "runtime_version": "12.6",
            "runtime_selector_kind": "cuda-ordinal",
        })
        context = self.context()
        base_key = _benchmark_cohort_key(cuda, context)
        self.assertIsNotNone(base_key)

        mutations = (
            {"provider": "vulkan", "worker_variant": "vulkan",
             "runtime_selector_kind": "vulkan-ordinal"},
            {"hardware_class": "pci:10de:2685"},
            {"worker_sha256": "f" * 64},
            {"driver_version": "556.01"},
            {"runtime_version": "12.7"},
            {"runtime_selector_kind": "cuda-uuid"},
        )
        for mutation in mutations:
            changed = dict(cuda)
            changed.update(mutation)
            with self.subTest(mutation=mutation):
                self.assertNotEqual(
                    _benchmark_cohort_key(changed, context), base_key
                )

        changed_context = dict(context, model_sha256="c" * 64)
        self.assertNotEqual(
            _benchmark_cohort_key(cuda, changed_context), base_key
        )

        unknown = dict(
            cuda,
            identity_kind="unavailable",
            identity_value="-",
        )
        self.assertIsNone(_benchmark_cohort_key(unknown, context))

        missing_driver = dict(cuda)
        missing_driver.pop("driver_version")
        self.assertIsNone(_benchmark_cohort_key(missing_driver, context))




    def test_dynamic_candidate_budget_redistributes_unused_time(self):
        first = _allocate_candidate_timeout_seconds(
            165.0, 5, 60.0, 15.0
        )
        # A fast first candidate leaves more time for the remaining four.
        after_fast_candidate = _allocate_candidate_timeout_seconds(
            155.0, 4, 60.0, 15.0
        )
        after_slow_candidate = _allocate_candidate_timeout_seconds(
            105.0, 3, 60.0, 15.0
        )

        self.assertAlmostEqual(first, 30.0)
        self.assertAlmostEqual(after_fast_candidate, 35.0)
        self.assertAlmostEqual(after_slow_candidate, 30.0)

    def test_dynamic_candidate_budget_caps_each_attempt_at_sixty_seconds(self):
        self.assertEqual(
            _allocate_candidate_timeout_seconds(
                300.0, 1, 60.0, 15.0
            ),
            60.0,
        )

    def test_dynamic_candidate_budget_never_consumes_finalization_reserve(self):
        self.assertAlmostEqual(
            _allocate_candidate_timeout_seconds(
                20.0, 5, 60.0, 15.0
            ),
            1.0,
        )
        self.assertEqual(
            _allocate_candidate_timeout_seconds(
                14.0, 2, 60.0, 15.0
            ),
            0.0,
        )

    def test_dynamic_candidate_budget_supports_no_per_candidate_cap(self):
        self.assertAlmostEqual(
            _allocate_candidate_timeout_seconds(
                100.0, 2, None, 10.0
            ),
            45.0,
        )

    def test_failed_cuda_candidate_does_not_suppress_vulkan_on_same_gpu(self):
        candidates = self.candidates()
        cuda = next(dict(item) for item in candidates if item["provider"] == "cuda")
        vulkan = next(dict(item) for item in candidates if item["provider"] == "vulkan")

        same_gpu = {
            "identity_kind": "pci-bdf",
            "identity_value": cuda["identity_value"],
            "hardware_class": cuda["hardware_class"],
            "device_type": cuda["device_type"],
        }
        cuda.update(same_gpu)
        vulkan.update(same_gpu)
        vulkan.update({
            "candidate_id": "vulkan:pci:0000:01:00.0",
            "worker_variant": "vulkan",
            "worker_sha256": "4" * 64,
            "worker_path": "/test/rdt_whisper_worker_vulkan",
            "runtime_selector_kind": "vulkan-ordinal",
            "selector_kind": "vulkan-ordinal",
            "runtime_selector_value": "0",
            "selector_value": "0",
            "runtime_index": 0,
        })
        cuda.update({
            "runtime_selector_kind": "cuda-ordinal",
            "selector_kind": "cuda-ordinal",
            "runtime_selector_value": "0",
            "selector_value": "0",
            "runtime_index": 0,
        })

        attempted = []

        def runner(candidate, context):
            attempted.append(candidate["provider"])
            if candidate["provider"] == "cuda":
                raise RuntimeError("simulated_cuda_initialization_failure")
            return self.measurement(candidate, context, 10.0)

        with tempfile.TemporaryDirectory(prefix="rdt-cuda-vulkan-failover-") as tmp:
            report = run_first_start_benchmark(
                [cuda, vulkan],
                self.context(),
                runner,
                cache_path=Path(tmp) / "profile.json",
                force=True,
                candidate_timeout_seconds=60.0,
                session_deadline_enabled=False,
                prefer_gpu_when_unmeasured=True,
            )

        self.assertEqual(attempted, ["cuda", "vulkan"])
        self.assertEqual(
            report["selected_candidate_id"],
            "vulkan:pci:0000:01:00.0",
        )
        statuses = {
            item["provider"]: item["status"]
            for item in report["candidate_results"]
        }
        self.assertEqual(
            statuses,
            {"cuda": "disqualified", "vulkan": "qualified"},
        )
    def test_cpu_fallback_requires_verified_readiness_and_gpu_exhaustion(self):
        self.assertTrue(
            _cpu_readiness_fallback_allowed({"verified": True}, False)
        )
        self.assertFalse(
            _cpu_readiness_fallback_allowed({"verified": True}, True)
        )
        self.assertFalse(
            _cpu_readiness_fallback_allowed({"verified": False}, False)
        )
        self.assertFalse(
            _cpu_readiness_fallback_allowed({}, False)
        )
        self.assertFalse(
            _cpu_readiness_fallback_allowed({"verified": True}, None)
        )
    def test_intel_and_amd_vulkan_candidates_are_both_benchmarked(self):
        template = next(
            dict(item) for item in self.candidates()
            if item["provider"] == "vulkan"
        )
        cpu = next(
            dict(item) for item in self.candidates()
            if item["candidate_id"] == "portable-cpu:cpu:host"
        )
        specifications = (
            (
                "intel-vulkan:pci:0000:03:00.0",
                "0000:03:00.0",
                "pci:8086:56a0",
                "5" * 64,
                6 * 1024**3,
                15.0,
            ),
            (
                "amd-vulkan:pci:0000:04:00.0",
                "0000:04:00.0",
                "pci:1002:744c",
                "6" * 64,
                8 * 1024**3,
                12.0,
            ),
        )
        candidates = []
        expected_times = {}
        for candidate_id, bdf, hardware_class, worker_hash, memory, timing in specifications:
            candidate = dict(template)
            candidate.update({
                "candidate_id": candidate_id,
                "identity_kind": "pci-bdf",
                "identity_value": bdf,
                "hardware_class": hardware_class,
                "device_type": "discrete",
                "worker_variant": "vulkan",
                "worker_sha256": worker_hash,
                "worker_path": f"/test/{candidate_id}",
                "dedicated_memory_bytes": memory,
                "eligible": True,
            })
            candidates.append(candidate)
            expected_times[candidate_id] = timing

        gpu_candidates = _gpu_first_start_candidates([cpu, *candidates])
        self.assertEqual(
            {item["candidate_id"] for item in gpu_candidates},
            set(expected_times),
        )

        attempted = []
        context = self.context()

        def runner(candidate, candidate_context):
            candidate_id = candidate["candidate_id"]
            attempted.append(candidate_id)
            return self.measurement(
                candidate, context, expected_times[candidate_id]
            )

        with tempfile.TemporaryDirectory(prefix="rdt-intel-amd-vulkan-") as tmp:
            report = run_first_start_benchmark(
                gpu_candidates,
                context,
                runner,
                cache_path=Path(tmp) / "profile.json",
                force=True,
                session_deadline_enabled=False,
                prefer_gpu_when_unmeasured=True,
            )

        self.assertEqual(set(attempted), set(expected_times))
        self.assertEqual(len(attempted), 2)
        self.assertEqual(report["benchmark_comparison_count"], 2)
        self.assertEqual(report["status"], "measured")
        self.assertEqual(
            {item["candidate_id"] for item in report["candidate_results"]},
            set(expected_times),
        )
        self.assertTrue(
            all(item["status"] == "qualified" for item in report["candidate_results"])
        )





def test_gpu_first_start_runtime_pipeline_keeps_identity_bound_provider_candidates():
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    engine = (root / "backend/whisper_cpp/engine.py").read_text(encoding="utf-8")
    discovery = (root / "backend/whisper_cpp/hardware/discovery.py").read_text(encoding="utf-8")
    first_start = (root / "backend/whisper_cpp/hardware/first_start.py").read_text(encoding="utf-8")
    benchmark = (root / "backend/whisper_cpp/hardware/benchmark.py").read_text(encoding="utf-8")
    runner = (root / "backend/whisper_cpp/hardware/runner.py").read_text(encoding="utf-8")
    assert "worker_candidates()" in engine
    assert "worker_candidates()" in discovery
    assert "_gpu_first_start_candidates" in first_start
    for field in ("candidate_id", "provider", "identity_kind", "identity_value"):
        assert field in first_start
    assert "_candidate_identity_valid" in benchmark
    assert "identity_kind" in benchmark and "identity_value" in benchmark
    assert "benchmark_actual_device_identity_mismatch" in runner


def test_gpu_first_start_pipeline_uses_real_inventory_and_identity_call_sites():
    import ast
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    paths = {"engine": root / "backend/whisper_cpp/engine.py", "discovery": root / "backend/whisper_cpp/hardware/discovery.py", "first_start": root / "backend/whisper_cpp/hardware/first_start.py", "benchmark": root / "backend/whisper_cpp/hardware/benchmark.py", "runner": root / "backend/whisper_cpp/hardware/runner.py"}
    trees = {key: ast.parse(value.read_text(encoding="utf-8")) for key, value in paths.items()}
    definitions = lambda tree: {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    calls = lambda tree, name: any(isinstance(node, ast.Call) and ((isinstance(node.func, ast.Name) and node.func.id == name) or (isinstance(node.func, ast.Attribute) and node.func.attr == name)) for node in ast.walk(tree))
    assert calls(trees["engine"], "worker_candidates")
    assert calls(trees["discovery"], "worker_candidates")
    assert "_gpu_first_start_candidates" in definitions(trees["first_start"])
    assert calls(trees["first_start"], "_gpu_first_start_candidates")
    assert "_candidate_identity_valid" in definitions(trees["benchmark"])
    assert calls(trees["benchmark"], "_candidate_identity_valid")
    first_start_literals = {node.value for node in ast.walk(trees["first_start"]) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert {"candidate_id", "provider", "identity_kind", "identity_value"}.issubset(first_start_literals)
    runner_literals = {node.value for node in ast.walk(trees["runner"]) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert "benchmark_actual_device_identity_mismatch" in runner_literals

if __name__ == "__main__":
    unittest.main()

def test_incomplete_selection_uses_first_qualified_hardware_priority_candidate():
    from hardware.benchmark import _first_qualified_candidate_in_order

    ordered = [
        {"candidate_id": "vulkan-discrete-first", "provider": "vulkan"},
        {"candidate_id": "cuda-discrete-second", "provider": "cuda"},
        {"candidate_id": "cpu-third", "provider": "cpu"},
    ]
    results = [
        {
            "candidate_id": "cpu-third",
            "status": "qualified",
            "median_inference_ms": 1.0,
        },
        {
            "candidate_id": "cuda-discrete-second",
            "status": "qualified",
            "median_inference_ms": 2.0,
        },
        {
            "candidate_id": "vulkan-discrete-first",
            "status": "qualified",
            "median_inference_ms": 50.0,
        },
    ]

    selected = _first_qualified_candidate_in_order(ordered, results)

    assert selected is not None
    assert selected["candidate_id"] == "vulkan-discrete-first"
    assert selected["median_inference_ms"] == 50.0

def test_incomplete_first_start_uses_hardware_order_not_fastest_partial_median():
    from hardware.first_start import _first_qualified_priority_candidate

    candidates = [
        {"candidate_id": "vulkan-discrete-first", "provider": "vulkan"},
        {"candidate_id": "cuda-discrete-second", "provider": "cuda"},
        {"candidate_id": "cpu-last", "provider": "cpu"},
    ]
    candidate_by_id = {
        item["candidate_id"]: item for item in candidates
    }
    results = [
        {"candidate_id": "cpu-last", "status": "qualified", "median_inference_ms": 0.1},
        {"candidate_id": "cuda-discrete-second", "status": "qualified", "median_inference_ms": 1.0},
        {"candidate_id": "vulkan-discrete-first", "status": "qualified", "median_inference_ms": 90.0},
    ]
    qualified_ids = {
        item["candidate_id"]
        for item in results
        if item["status"] == "qualified"
    }

    selected = _first_qualified_priority_candidate(
        candidate_by_id,
        qualified_ids,
        candidates,
    )

    assert selected is not None
    assert selected["candidate_id"] == "vulkan-discrete-first"
