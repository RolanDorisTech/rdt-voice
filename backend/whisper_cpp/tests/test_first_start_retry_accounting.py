from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from hardware.first_start import (
    _FirstStartCancellationFile,
    _finalize_shutdown_interruption,
    _first_start_attempt_state_path,
    _first_start_cancel_was_shutdown,
    _load_interrupted_attempt_state,
    _record_interrupted_attempt,
    _record_unqualified_comparison,
    execute_first_start_benchmark,
)


class FirstStartRetryAccountingTests(unittest.TestCase):
    def test_mixed_interruption_then_unqualified_failure_disables_after_two(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "attempt-state.json"

            first = _record_interrupted_attempt(state_path, "interrupted-run")
            self.assertFalse(first["disabled"])
            self.assertEqual(first["interrupted_attempts"], 1)
            self.assertEqual(first["unqualified_comparisons"], 0)

            second = _record_unqualified_comparison(state_path, "unqualified-run")
            self.assertTrue(second["disabled"])
            self.assertEqual(second["interrupted_attempts"], 1)
            self.assertEqual(second["unqualified_comparisons"], 1)

            persisted = _load_interrupted_attempt_state(state_path)
            self.assertTrue(persisted["disabled"])

    def test_unqualified_then_interruption_also_shares_the_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "attempt-state.json"

            first = _record_unqualified_comparison(state_path, "unqualified-run")
            self.assertFalse(first["disabled"])

            second = _record_interrupted_attempt(state_path, "interrupted-run")
            self.assertTrue(second["disabled"])

    def test_one_failure_does_not_disable_mandatory_comparison(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "attempt-state.json"

            state = _record_interrupted_attempt(state_path, "interrupted-run")
            self.assertFalse(state["disabled"])

            persisted = _load_interrupted_attempt_state(state_path)
            self.assertFalse(persisted["disabled"])


    def test_recovered_orchestration_failure_is_counted_once(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "attempt-state.json"

            first = _record_interrupted_attempt(state_path, "orchestration-run")
            recovered = _record_interrupted_attempt(state_path, "orchestration-run")

            self.assertEqual(first["interrupted_attempts"], 1)
            self.assertEqual(recovered["interrupted_attempts"], 1)
            self.assertFalse(recovered["disabled"])

    def test_start_now_marker_is_resumable_and_not_a_shutdown_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "cancel"
            marker.write_text("start-now\n", encoding="utf-8")
            event = _FirstStartCancellationFile(marker)

            self.assertTrue(event.is_set())
            self.assertEqual(event.reason(), "start-now")
            self.assertFalse(_first_start_cancel_was_shutdown(event))

    def test_shutdown_marker_is_counted_once_and_preserves_scheduler_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            attempt_state_path = root / "profile.attempt-state.json"
            report_path = root / "report.json"
            marker_path = root / "profile.running"
            scheduler_checkpoint = root / "profile.checkpoint"

            marker_path.write_text(
                '{"schema":1,"status":"running","run_id":"shutdown-run"}',
                encoding="utf-8",
            )
            scheduler_checkpoint.write_text(
                '{"completed":false,"pending_candidate_ids":["gpu-b"]}',
                encoding="utf-8",
            )
            cancel_path = root / "cancel"
            cancel_path.write_text("shutdown\n", encoding="utf-8")
            event = _FirstStartCancellationFile(cancel_path)

            self.assertEqual(event.reason(), "shutdown")
            self.assertTrue(_first_start_cancel_was_shutdown(event))

            report = {
                "status": "incomplete",
                "completed": False,
                "pending_candidate_ids": ["gpu-b"],
            }
            first = _finalize_shutdown_interruption(
                attempt_state_path,
                report_path,
                marker_path,
                report,
                "shutdown-run",
            )
            second = _finalize_shutdown_interruption(
                attempt_state_path,
                report_path,
                marker_path,
                report,
                "shutdown-run",
            )

            self.assertEqual(first["interrupted_attempts"], 1)
            self.assertEqual(second["interrupted_attempts"], 1)
            self.assertFalse(second["disabled"])
            self.assertFalse(marker_path.exists())
            self.assertTrue(scheduler_checkpoint.is_file())
            self.assertEqual(
                report["reason"],
                "first_start_interrupted_by_app_shutdown",
            )

    def test_shutdown_state_write_failure_preserves_running_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            attempt_state_path = root / "profile.attempt-state.json"
            report_path = root / "report.json"
            marker_path = root / "profile.running"
            marker_path.write_text(
                '{"schema":1,"status":"running","run_id":"shutdown-run"}',
                encoding="utf-8",
            )
            report = {"status": "incomplete"}

            with patch(
                "hardware.first_start._record_interrupted_attempt",
                side_effect=OSError("retry state unavailable"),
            ):
                with self.assertRaises(OSError):
                    _finalize_shutdown_interruption(
                        attempt_state_path,
                        report_path,
                        marker_path,
                        report,
                        "shutdown-run",
                    )

            self.assertTrue(marker_path.is_file())
            self.assertFalse(report_path.exists())

    def test_third_start_after_process_restart_bypasses_hardware_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model_path = root / "model.bin"
            profile_path = root / "first-start-profile-model.json"
            report_path = root / "first-start-model.json"
            progress_path = root / "progress.json"
            model_path.write_bytes(b"test model placeholder")

            attempt_state_path = _first_start_attempt_state_path(profile_path)
            _record_interrupted_attempt(attempt_state_path, "shutdown-one")
            _record_interrupted_attempt(attempt_state_path, "shutdown-two")

            # The next execute call is a new orchestration invocation. Its
            # retry decision must come from the durable file, before discovery.
            with patch.dict(os.environ, {
                "RDT_BENCHMARK_RUN_ID": "third-start",
                "RDT_BENCHMARK_PROGRESS_PATH": str(progress_path),
                "RDT_BENCHMARK_CANCEL_PATH": "",
                "RDT_BENCHMARK_SESSION_TIMEOUT_SECONDS": "180",
            }):
                with patch(
                    "hardware.discovery.discover_hardware_candidates",
                    side_effect=AssertionError(
                        "hardware discovery must not run after two failed attempts"
                    ),
                ) as discovery:
                    report = execute_first_start_benchmark(
                        model_path,
                        "model",
                        [],
                        profile_path,
                        report_path,
                    )

            discovery.assert_not_called()
            self.assertEqual(report["status"], "skipped-after-retry-limit")
            self.assertEqual(report["selection_kind"], "capability-fallback")
            self.assertEqual(
                report["reason"],
                "mandatory_benchmark_disabled_after_two_failed_attempts",
            )
            persisted = _load_interrupted_attempt_state(attempt_state_path)
            self.assertEqual(persisted["interrupted_attempts"], 2)
            self.assertTrue(persisted["disabled"])
            progress = __import__("json").loads(
                progress_path.read_text(encoding="utf-8")
            )
            self.assertEqual(progress["phase"], "benchmark-skipped")

    def test_orchestration_exception_persists_failure_before_marker_cleanup(self):
        source_path = Path(__file__).resolve().parents[1] / "hardware" / "first_start.py"
        source = source_path.read_text(encoding="utf-8")
        anchor = (
            'failure = provisional_report(\n'
            '                "benchmark_orchestration_error:" + type(exc).__name__\n'
            '            )'
        )
        start = source.index(anchor)
        end = source.index("            return failure", start)
        branch = source[start:end]

        record = branch.index("_record_interrupted_attempt(")
        report_state = branch.index('failure["retry_state"]')
        marker_cleanup = branch.index("_remove_run_marker(marker)")

        self.assertLess(record, report_state)
        self.assertLess(report_state, marker_cleanup)
        self.assertIn("except OSError as state_error:", branch)
        self.assertIn("preserving its marker.", branch)


if __name__ == "__main__":
    unittest.main()
