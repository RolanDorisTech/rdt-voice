import os
import unittest
from pathlib import Path
from unittest.mock import patch

import sys

_RDT_CONNECT_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_RDT_CONNECT_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_RDT_CONNECT_REPO_ROOT))

from backend.whisper_cpp.hardware.first_start import (
    FIRST_START_SESSION_TIMEOUT_ENV,
    FIRST_START_SESSION_TIMEOUT_MAX_SECONDS,
    _configured_first_start_session_timeout_seconds,
)


ROOT = Path(__file__).resolve().parents[3]


class FirstStartSessionBudgetContractTests(unittest.TestCase):
    def test_default_session_budget_remains_180_seconds(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(FIRST_START_SESSION_TIMEOUT_ENV, None)
            self.assertEqual(
                _configured_first_start_session_timeout_seconds(),
                180.0,
            )

    def test_native_launcher_can_pass_a_shorter_remaining_budget(self):
        with patch.dict(
            os.environ,
            {FIRST_START_SESSION_TIMEOUT_ENV: "73.25"},
        ):
            self.assertEqual(
                _configured_first_start_session_timeout_seconds(),
                73.25,
            )

    def test_exact_maximum_is_accepted(self):
        with patch.dict(
            os.environ,
            {FIRST_START_SESSION_TIMEOUT_ENV: "180"},
        ):
            self.assertEqual(
                _configured_first_start_session_timeout_seconds(),
                FIRST_START_SESSION_TIMEOUT_MAX_SECONDS,
            )

    def test_zero_negative_nonfinite_and_over_limit_values_are_rejected(self):
        for value in ("0", "-1", "nan", "inf", "180.001", "invalid"):
            with self.subTest(value=value):
                with patch.dict(
                    os.environ,
                    {FIRST_START_SESSION_TIMEOUT_ENV: value},
                ):
                    with self.assertRaisesRegex(
                        ValueError,
                        "first_start_session_timeout_configuration_invalid",
                    ):
                        _configured_first_start_session_timeout_seconds()

    def test_execution_uses_one_deadline_for_readiness_and_comparison(self):
        source = (
            ROOT / "backend/whisper_cpp/hardware/first_start.py"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "session_budget_seconds = "
            "_configured_first_start_session_timeout_seconds()",
            source,
        )
        self.assertIn(
            "session_deadline = time.monotonic() + session_budget_seconds",
            source,
        )
        self.assertIn(
            '"_benchmark_deadline_monotonic": session_deadline',
            source,
        )
        self.assertIn(
            "session_deadline - FIRST_START_NEW_CANDIDATE_RESERVE_SECONDS",
            source,
        )


if __name__ == "__main__":
    unittest.main()
