from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hardware.first_start import (
    _load_interrupted_attempt_state,
    _record_interrupted_attempt,
    _record_unqualified_comparison,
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
