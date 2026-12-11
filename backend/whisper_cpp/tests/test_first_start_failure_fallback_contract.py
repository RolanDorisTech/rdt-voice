import ast
import json
import os
import tempfile
from unittest import mock
import unittest
from pathlib import Path
from backend.whisper_cpp.hardware import benchmark as benchmark_module
from backend.whisper_cpp.hardware import discovery as discovery_module
from backend.whisper_cpp.hardware import first_start as first_start_module
from backend.whisper_cpp.hardware import runner as runner_module

ROOT = Path(__file__).resolve().parents[3]


class FirstStartFailureFallbackContractTests(unittest.TestCase):
    def test_failed_benchmark_uses_partial_selection_path(self):
        source = (ROOT / "backend/whisper_cpp/hardware/first_start.py").read_text()
        self.assertIn("has_pending_candidates = (", source)
        self.assertIn('report.get("status") == "incomplete"', source)
        self.assertIn('report.get("status") == "failed"', source)
        self.assertIn("and has_pending_candidates", source)
        self.assertIn("_best_partial_qualified_candidate(", source)

    def test_partial_result_is_available_without_claiming_full_completion(self):
        source = (ROOT / "backend/whisper_cpp/hardware/first_start.py").read_text()
        self.assertIn('report["partial_engine_profile"] = (', source)
        self.assertIn('report["engine_profile"] = (', source)
        self.assertIn(
            '"completed": not is_incomplete and not is_not_required,',
            source,
        )
        self.assertIn(
            "if profile_data is not None and is_incomplete and not is_not_required",
            source,
        )
        self.assertIn(
            "if profile_data is not None and not is_incomplete and not is_not_required",
            source,
        )

    def test_cpu_readiness_is_skipped_when_comparison_is_not_required(self):
        source = (
            ROOT / "backend/whisper_cpp/hardware/first_start.py"
        ).read_text()
        discovery = source.index("candidates = discover_hardware_candidates(")
        readiness = source.index(
            "if cpu_candidate is not None and cpu_readiness_required:"
        )
        self.assertLess(discovery, readiness)
        self.assertIn(
            "cpu_readiness_required = len(benchmarkable_candidates) >= 2",
            source,
        )
        self.assertIn('"status": "not-required"', source)
        self.assertIn(
            'and cpu_readiness_required\n                    and not cpu_readiness["verified"]',
            source,
        )
        self.assertIn('item["fallback_usable"] = True', source)

    def test_native_launcher_supplies_a_bounded_cpu_readiness_cap(self):
        source = (ROOT / "rdt_connect/src-tauri/src/main.rs").read_text()
        self.assertIn(
            "const FIRST_START_CPU_READINESS_TIMEOUT: Duration = Duration::from_secs(60);",
            source,
        )
        self.assertIn(
            '"RDT_BENCHMARK_CPU_READINESS_TIMEOUT_SECONDS",\n'
            '        FIRST_START_CPU_READINESS_TIMEOUT.as_secs().to_string(),',
            source,
        )

    def test_first_start_runner_keywords_match_actual_runner_signature(self):
        first_path = ROOT / "backend/whisper_cpp/hardware/first_start.py"
        runner_path = ROOT / "backend/whisper_cpp/hardware/runner.py"
        first_tree = ast.parse(first_path.read_text(encoding="utf-8"))
        runner_tree = ast.parse(runner_path.read_text(encoding="utf-8"))

        execute_fn = next(
            node for node in first_tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "execute_first_start_benchmark"
        )
        runner_fn = next(
            node for node in runner_tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "run_candidate_benchmark"
        )
        accepted = {
            arg.arg
            for arg in (
                runner_fn.args.posonlyargs
                + runner_fn.args.args
                + runner_fn.args.kwonlyargs
            )
        }
        accepts_kwargs = runner_fn.args.kwarg is not None

        def called_name(node):
            if isinstance(node.func, ast.Name):
                return node.func.id
            if isinstance(node.func, ast.Attribute):
                return node.func.attr
            return None

        candidate_calls = [
            node for node in ast.walk(execute_fn)
            if isinstance(node, ast.Call)
            and called_name(node) == "run_candidate_benchmark"
        ]
        scheduler_calls = [
            node for node in ast.walk(execute_fn)
            if isinstance(node, ast.Call)
            and called_name(node) == "run_first_start_benchmark"
        ]
        self.assertEqual(len(candidate_calls), 1)
        self.assertEqual(len(scheduler_calls), 1)

        passed = {
            item.arg for item in candidate_calls[0].keywords
            if item.arg is not None
        }
        unsupported = passed - accepted
        self.assertTrue(accepts_kwargs or not unsupported, unsupported)

        scheduler_keywords = {
            item.arg for item in scheduler_calls[0].keywords
            if item.arg is not None
        }
        self.assertIn("cancel_event", scheduler_keywords)

    def test_zero_or_one_identity_verified_candidates_skip_mandatory_work(self):
        for verified_count in (0, 1):
            with self.subTest(identity_verified_candidates=verified_count):
                with tempfile.TemporaryDirectory(
                    prefix="rdt-first-start-not-required-"
                ) as directory:
                    root = Path(directory)
                    model_path = root / "model.bin"
                    fixture_path = root / "fixture.wav"
                    profile_path = root / "first-start-profile.json"
                    report_path = root / "first-start-report.json"

                    model_path.write_bytes(b"first-start behavioral test model")
                    fixture_path.write_bytes(b"first-start fixture test bytes")

                    cpu_name = (
                        "rdt_whisper_worker.exe"
                        if os.name == "nt"
                        else "rdt_whisper_worker"
                    )
                    cpu_worker = root / cpu_name
                    cpu_worker.write_bytes(b"packaged portable CPU worker")
                    cpu_worker.chmod(0o755)

                    worker_paths = [cpu_worker]
                    discovered = []

                    if verified_count == 1:
                        gpu_name = (
                            "rdt_whisper_worker_vulkan.exe"
                            if os.name == "nt"
                            else "rdt_whisper_worker_vulkan"
                        )
                        gpu_worker = root / gpu_name
                        gpu_worker.write_bytes(b"packaged Vulkan worker")
                        gpu_worker.chmod(0o755)
                        worker_paths.append(gpu_worker)
                        discovered.append({
                            "candidate_id": "vulkan:pci:0000:01:00.0",
                            "provider": "vulkan",
                            "device": "Test Vulkan adapter",
                            "identity_kind": "pci-bdf",
                            "identity_value": "0000:01:00.0",
                            "worker_path": str(gpu_worker),
                            "runtime_selector": "0",
                            "runtime_selector_kind": "vulkan-ordinal",
                            "eligible": True,
                            "fallback_usable": True,
                            "hardware_class": "pci:10de:1db6",
                            "dedicated_memory_bytes": 1024 * 1024 * 1024,
                            "_test_identity_verified": True,
                        })

                    def identity_gate(candidates):
                        return [
                            candidate
                            for candidate in candidates
                            if candidate.get("_test_identity_verified") is True
                        ]

                    environment = {
                        "RDT_BENCHMARK_RUN_ID": f"behavior-{verified_count}",
                        "RDT_BENCHMARK_SESSION_TIMEOUT_SECONDS": "120",
                        "RDT_BENCHMARK_CPU_READINESS_TIMEOUT_SECONDS": "60",
                        "RDT_BENCHMARK_PROGRESS_PATH": "",
                        "RDT_BENCHMARK_CANCEL_PATH": "",
                    }

                    attempt_state_path = (
                        first_start_module._first_start_attempt_state_path(
                            profile_path
                        )
                    )
                    marker_path = profile_path.with_name(
                        profile_path.name + ".running"
                    )

                    with mock.patch.dict(os.environ, environment):
                        with (
                            mock.patch.object(
                                first_start_module,
                                "locate_fixture",
                                return_value=fixture_path,
                            ),
                            mock.patch.object(
                                discovery_module,
                                "discover_hardware_candidates",
                                return_value=discovered,
                            ) as discover,
                            mock.patch.object(
                                first_start_module,
                                "_identity_verified_first_start_candidates",
                                side_effect=identity_gate,
                            ),
                            mock.patch.object(
                                first_start_module.os,
                                "access",
                                return_value=True,
                            ),
                            mock.patch.object(
                                benchmark_module,
                                "_cache_key",
                                return_value="behavioral-test-cache-key",
                            ),
                            mock.patch.object(
                                benchmark_module,
                                "run_first_start_benchmark",
                            ) as comparison,
                            mock.patch.object(
                                runner_module,
                                "run_cpu_readiness",
                            ) as cpu_readiness,
                            mock.patch.object(
                                runner_module,
                                "run_candidate_benchmark",
                            ) as candidate_runner,
                        ):
                            report = (
                                first_start_module.execute_first_start_benchmark(
                                    model_path=model_path,
                                    model_id="test-model",
                                    worker_paths=worker_paths,
                                    profile_path=profile_path,
                                    report_path=report_path,
                                )
                            )

                            discover.assert_called_once()
                            cpu_readiness.assert_not_called()
                            comparison.assert_not_called()
                            candidate_runner.assert_not_called()

                            portable_cpu = (
                                first_start_module._portable_cpu_readiness_candidate(
                                    worker_paths
                                )
                            )
                            self.assertIsNotNone(portable_cpu)
                            self.assertEqual(
                                Path(portable_cpu["worker_path"]).resolve(),
                                cpu_worker.resolve(),
                            )
                            self.assertTrue(cpu_worker.is_file())

                            self.assertEqual(report["status"], "not-required")
                            self.assertEqual(
                                report["selection_kind"], "capability-fallback"
                            )
                            self.assertEqual(
                                report["reason"],
                                "fewer_than_two_identity_verified_candidates",
                            )
                            self.assertEqual(
                                report["benchmarkable_candidate_count"],
                                verified_count,
                            )
                            self.assertFalse(report["completed"])
                            self.assertIsNone(report["selected_candidate_id"])
                            self.assertIsNone(report["selected_runtime"])
                            self.assertIsNone(report["engine_profile"])
                            self.assertIsNone(report["partial_engine_profile"])

                            readiness_report = report["cpu_readiness"]
                            self.assertFalse(readiness_report["verified"])
                            self.assertEqual(
                                readiness_report["status"], "not-required"
                            )
                            self.assertEqual(
                                readiness_report["worker_path"],
                                str(cpu_worker.resolve()),
                            )
                            self.assertIsNone(
                                readiness_report["timeout_seconds"]
                            )

                            if verified_count == 1:
                                self.assertEqual(len(discovered), 1)
                                self.assertEqual(
                                    discovered[0]["provider"], "vulkan"
                                )

                            self.assertTrue(report_path.is_file())
                            persisted = json.loads(
                                report_path.read_text(encoding="utf-8")
                            )
                            self.assertEqual(persisted["status"], "not-required")
                            self.assertIsNone(persisted["engine_profile"])

                            self.assertFalse(attempt_state_path.exists())
                            self.assertFalse(marker_path.exists())
                            self.assertFalse(
                                profile_path.with_name(
                                    profile_path.name + "-last-successful"
                                    + report_path.suffix
                                ).exists()
                            )

    def test_engine_loader_uses_partial_or_verified_cpu_fallback(self):
        source = (ROOT / "backend/whisper_cpp/engine.py").read_text()
        self.assertIn('partial.get("selection_kind")', source)
        self.assertIn('"partial-provisional"', source)
        self.assertIn('"cpu-readiness-fallback"', source)
        self.assertIn('report["engine_profile"] = partial', source)
        self.assertIn('report["completed"] = True', source)


if __name__ == "__main__":
    unittest.main()
