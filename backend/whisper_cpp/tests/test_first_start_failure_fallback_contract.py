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
        self.assertIn("partial = _first_qualified_priority_candidate(", source)
        self.assertIn(
            'report["selection_kind"] = "priority_fallback"',
            source,
        )
        engine_source = (
            ROOT / "backend/whisper_cpp/engine.py"
        ).read_text(encoding="utf-8")
        self.assertIn(
            'and partial.get("selection_kind") in '
            '{"partial-provisional", "cpu-readiness-fallback", "priority_fallback"}',
            engine_source,
        )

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

    def test_cpu_readiness_precedes_discovery_and_unverified_cpu_is_excluded(self):
        source = (
            ROOT / "backend/whisper_cpp/hardware/first_start.py"
        ).read_text(encoding="utf-8")
        readiness = source.index("readiness_result = run_cpu_readiness(")
        discovery = source.index("candidates = discover_hardware_candidates(")
        self.assertLess(readiness, discovery)
        self.assertNotIn("cpu_readiness_required", source)
        self.assertIn(
            'cpu_candidate["eligible"] = cpu_readiness_verified',
            source,
        )
        self.assertIn(
            'cpu_candidate["fallback_usable"] = cpu_readiness_verified',
            source,
        )
        self.assertIn('"cpu_readiness_not_verified"', source)
        self.assertIn("no_verified_benchmark_candidates_or_cpu_fallback", source)

    def test_cpu_readiness_worker_skips_all_hardware_probe_paths(self):
        runner_source = (
            ROOT / "backend/whisper_cpp/hardware/runner.py"
        ).read_text(encoding="utf-8")
        engine_source = (
            ROOT / "backend/whisper_cpp/engine.py"
        ).read_text(encoding="utf-8")
        self.assertIn("skip_hardware_probes=True", runner_source)
        self.assertIn("skip_hardware_probes: bool = False", engine_source)
        self.assertGreaterEqual(engine_source.count("not skip_hardware_probes"), 2)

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

    def test_cpu_readiness_precedes_discovery_and_controls_cpu_fallback(self):
        cases = (
            (0, True, False),
            (1, True, False),
            (0, False, False),
            (1, False, False),
            (1, True, True),
        )
        for accelerator_count, readiness_passes, start_now_requested in cases:
            with self.subTest(
                accelerators=accelerator_count,
                readiness_passes=readiness_passes,
                start_now_requested=start_now_requested,
            ):
                with tempfile.TemporaryDirectory(
                    prefix="rdt-first-start-cpu-first-"
                ) as directory:
                    root = Path(directory)
                    model_path = root / "model.bin"
                    fixture_path = root / "fixture.wav"
                    profile_path = root / "first-start-profile.json"
                    report_path = root / "first-start-report.json"
                    cancel_marker_path = root / "first-start-cancel.marker"
                    model_path.write_bytes(b"first-start behavioral test model")
                    fixture_path.write_bytes(b"mocked pinned fixture")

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
                    cpu_id = f"{cpu_worker.stem}:cpu:host"
                    discovered.append({
                        "candidate_id": cpu_id,
                        "provider": "cpu",
                        "device": "CPU",
                        "identity_kind": "cpu",
                        "identity_value": "host",
                        "worker_path": str(cpu_worker.resolve()),
                        "runtime_selector": None,
                        "runtime_selector_kind": None,
                        "runtime_identity_kind": "cpu",
                        "runtime_identity_value": "host",
                        "eligible": True,
                        "fallback_usable": True,
                        "hardware_class": "cpu",
                        "dedicated_memory_bytes": 0,
                        "_test_identity_verified": True,
                    })
                    gpu_id = "vulkan:pci:0000:01:00.0"
                    if accelerator_count:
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
                            "candidate_id": gpu_id,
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

                    events = []

                    def readiness_side_effect(*args, **kwargs):
                        events.append("cpu-readiness")
                        if not readiness_passes:
                            raise TimeoutError("test_cpu_readiness_timeout")
                        if start_now_requested:
                            cancel_marker_path.write_text(
                                "start-now\n", encoding="utf-8"
                            )
                        return {
                            "verified": True,
                            "transcript_valid": True,
                            "total_ms": 125.0,
                            "inference_ms": 100.0,
                            "provider": "cpu",
                            "identity_kind": "cpu",
                            "identity_value": "host",
                        }

                    def discovery_side_effect(**kwargs):
                        events.append("discovery")
                        return discovered

                    identity_gate_batches = []

                    def identity_gate(candidates):
                        verified = [
                            item for item in candidates
                            if item.get("eligible", True)
                            and (
                                item.get("_test_identity_verified") is True
                                or item.get("candidate_id") == cpu_id
                            )
                        ]
                        identity_gate_batches.append(verified)
                        return verified

                    environment = {
                        "RDT_BENCHMARK_RUN_ID": (
                            f"cpu-first-{accelerator_count}-{int(readiness_passes)}"
                        ),
                        "RDT_BENCHMARK_SESSION_TIMEOUT_SECONDS": "120",
                        "RDT_BENCHMARK_CPU_READINESS_TIMEOUT_SECONDS": "60",
                        "RDT_BENCHMARK_PROGRESS_PATH": "",
                        "RDT_BENCHMARK_CANCEL_PATH": (
                            str(cancel_marker_path) if start_now_requested else ""
                        ),
                    }

                    comparison_report = {
                        "schema": 1,
                        "status": "provisional",
                        "selection_kind": "provisional",
                        "reason": "one_qualified_accelerator_candidate",
                        "candidate_results": [],
                        "candidate_order": [gpu_id],
                        "excluded_candidates": [],
                        "selected_candidate_id": gpu_id,
                        "pending_candidate_ids": [],
                    }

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
                                side_effect=discovery_side_effect,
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
                                return_value="cpu-first-behavioral-cache-key",
                            ),
                            mock.patch.object(
                                benchmark_module,
                                "run_first_start_benchmark",
                                return_value=comparison_report,
                            ) as comparison,
                            mock.patch.object(
                                runner_module,
                                "run_cpu_readiness",
                                side_effect=readiness_side_effect,
                            ) as cpu_readiness,
                            mock.patch.object(
                                runner_module,
                                "run_candidate_benchmark",
                            ) as candidate_runner,
                        ):
                            report = first_start_module.execute_first_start_benchmark(
                                model_path=model_path,
                                model_id="test-model",
                                worker_paths=worker_paths,
                                profile_path=profile_path,
                                report_path=report_path,
                            )

                    self.assertEqual(
                        events,
                        (
                            ["cpu-readiness"]
                            if start_now_requested
                            else ["cpu-readiness", "discovery"]
                        ),
                    )
                    cpu_readiness.assert_called_once()
                    if start_now_requested:
                        discover.assert_not_called()
                    else:
                        discover.assert_called_once()
                    candidate_runner.assert_not_called()
                    self.assertTrue(report_path.is_file())
                    self.assertEqual(
                        report["cpu_readiness"]["verified"], readiness_passes
                    )

                    if start_now_requested:
                        comparison.assert_not_called()
                        self.assertEqual(report["status"], "cpu-fallback")
                        self.assertEqual(
                            report["selection_kind"], "cpu-readiness-fallback"
                        )
                        self.assertEqual(
                            report["reason"],
                            "start_now_requested_after_cpu_readiness",
                        )
                        self.assertTrue(report["benchmark_skipped_by_user"])
                        self.assertEqual(
                            report["selected_runtime"]["provider"], "cpu"
                        )
                        self.assertEqual(
                            report["candidate_order"],
                            [cpu_id],
                        )
                        self.assertTrue(report["completed"])
                        self.assertIsNone(report["engine_profile"])
                        self.assertIsNone(report["partial_engine_profile"])
                        last_good = report_path.with_name(
                            f"{report_path.stem}-last-successful{report_path.suffix}"
                        )
                        self.assertFalse(last_good.exists())
                    elif accelerator_count == 0 and readiness_passes:
                        comparison.assert_not_called()
                        self.assertEqual(report["status"], "cpu-fallback")
                        self.assertEqual(
                            report["selection_kind"], "cpu-readiness-fallback"
                        )
                        self.assertEqual(
                            report["selected_runtime"]["provider"], "cpu"
                        )
                        self.assertEqual(
                            report["selected_runtime"]["candidate_id"], cpu_id
                        )
                        self.assertTrue(report["completed"])
                        self.assertIsNotNone(report["engine_profile"])
                    elif accelerator_count == 1 and not readiness_passes:
                        comparison.assert_called_once()
                        compared = comparison.call_args.args[0]
                        compared_by_id = {
                            str(item.get("candidate_id")): item
                            for item in compared
                        }
                        self.assertEqual(set(compared_by_id), {gpu_id})
                        self.assertNotIn(cpu_id, compared_by_id)
                        self.assertFalse(report["cpu_readiness"]["verified"])
                        verified_ids = {
                            str(item.get("candidate_id"))
                            for item in identity_gate_batches[-1]
                        }
                        self.assertEqual(verified_ids, {gpu_id})
                        self.assertEqual(report["status"], "provisional")
                        self.assertEqual(
                            report["selected_runtime"]["provider"], "vulkan"
                        )
                    elif accelerator_count == 1 and readiness_passes:
                        comparison.assert_called_once()
                        compared = comparison.call_args.args[0]
                        compared_ids = {
                            str(item.get("candidate_id")) for item in compared
                        }
                        self.assertEqual(compared_ids, {gpu_id})
                        self.assertNotIn(cpu_id, compared_ids)
                        self.assertTrue(report["cpu_readiness"]["verified"])
                        self.assertEqual(report["status"], "provisional")
                        self.assertEqual(
                            report["selected_runtime"]["provider"], "vulkan"
                        )
                        self.assertIsNotNone(report["engine_profile"])
                    else:
                        comparison.assert_not_called()
                        self.assertEqual(report["status"], "failed")
                        self.assertIsNone(report["selected_runtime"])
                        self.assertIsNone(report["engine_profile"])
                        self.assertFalse(report["cpu_readiness"]["verified"])

    def test_synthetic_cpu_readiness_candidate_does_not_change_runtime_fingerprint(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-first-start-synthetic-identity-"
        ) as directory:
            worker = Path(directory) / "rdt_whisper_worker"
            worker.write_bytes(b"portable CPU worker")
            worker.chmod(0o755)
            discovered = {
                "candidate_id": f"{worker.stem}:cpu:host",
                "provider": "cpu",
                "device": "CPU",
                "identity_kind": "cpu",
                "identity_value": "host",
                "worker_path": str(worker.resolve()),
                "runtime_identity_kind": "cpu",
                "runtime_identity_value": "host",
                "eligible": True,
                "fallback_usable": True,
            }
            synthetic = dict(
                discovered,
                candidate_id="synthetic-test-cpu",
                _first_start_synthetic=True,
            )
            discovered_identity = (
                first_start_module.build_first_start_runtime_identity(
                    [dict(discovered)], worker
                )
            )
            synthetic_identity = (
                first_start_module.build_first_start_runtime_identity(
                    [dict(discovered), synthetic], worker
                )
            )
            self.assertEqual(
                discovered_identity["runtime_fingerprint"],
                synthetic_identity["runtime_fingerprint"],
            )
            self.assertEqual(
                discovered_identity["worker_build"],
                synthetic_identity["worker_build"],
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

def test_start_now_ui_is_gated_by_native_cpu_readiness():
    from pathlib import Path as _Path

    project = _Path(__file__).resolve().parents[3]
    ui = (project / "rdt_connect/src/main.ts").read_text(encoding="utf-8")
    native = (
        project / "rdt_connect/src-tauri/src/main.rs"
    ).read_text(encoding="utf-8")

    assert 'typeof payload.startNowAvailable === "boolean"' in ui
    assert (
        "windowsLinuxFirstStartStartNowAvailable = "
        "payload.startNowAvailable === true;"
    ) in ui
    assert 'invoke<boolean>("start_now_first_start")' in ui

    click_start = ui.index(
        'firstStartStartNowButton.addEventListener("click"'
    )
    click_end = ui.index("\n});", click_start)
    click_handler = ui[click_start:click_end]
    assert "!windowsLinuxFirstStartStartNowAvailable" in click_handler
    assert "!isWindowsOrLinuxRuntime()" in click_handler

    readiness_marker = "if first_start_cpu_readiness_passed(&progress)"
    availability_marker = (
        'payload["startNowAvailable"] = Value::Bool('
    )
    availability_start = native.index(availability_marker)
    readiness_start = native.rfind(readiness_marker, 0, availability_start)
    assert readiness_start >= 0
    assert (
        "control.cpu_ready = true;"
        in native[readiness_start:availability_start]
    )

    availability_end = native.index(
        "if let Err(error) = app.emit", availability_start
    )
    availability_gate = native[availability_start:availability_end]
    for required in (
        "control.active",
        "control.cpu_ready",
        "!control.cancel_requested",
        "!control.finished",
    ):
        assert required in availability_gate
