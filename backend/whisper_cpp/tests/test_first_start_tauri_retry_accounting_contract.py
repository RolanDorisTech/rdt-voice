from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[3]
RUST = ROOT / "rdt_connect/src-tauri/src/main.rs"
PYTHON = ROOT / "backend/whisper_cpp/hardware/first_start.py"


class FirstStartTauriRetryAccountingContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rust = RUST.read_text(encoding="utf-8")
        cls.python = PYTHON.read_text(encoding="utf-8")
        start = cls.rust.index(
            "fn ensure_windows_linux_first_start_benchmark("
        )
        end = cls.rust.index("\nfn start_backend_blocking(", start)
        cls.launcher = cls.rust[start:end]

    def test_native_failures_use_the_python_owned_retry_state_path(self):
        self.assertIn(
            'state_name.push(".attempt-state.json")',
            self.rust,
        )
        self.assertIn(
            'profile.with_name(profile.name + ".attempt-state.json")',
            self.python,
        )
        self.assertIn("write_private_atomic(&state_path, &bytes)", self.rust)

    def test_exactly_four_safely_recovered_pre_python_failures_are_counted(self):
        self.assertEqual(
            self.launcher.count(
                "record_first_start_native_launch_failure(&profile_path, &run_token)"
            ),
            4,
        )
        self.assertIn("create_windows_job()", self.launcher)
        self.assertIn("command.spawn()", self.launcher)
        self.assertIn("assign_windows_child_to_job(&child, &windows_job)", self.launcher)
        self.assertIn("resume_windows_suspended_child(&child)", self.launcher)

    def test_job_assignment_and_resume_are_counted_only_after_cleanup_succeeds(self):
        assignment_start = self.launcher.index(
            "if let Err(error) = assign_windows_child_to_job"
        )
        resume_start = self.launcher.index(
            "if let Err(error) = resume_windows_suspended_child"
        )
        assignment = self.launcher[assignment_start:resume_start]
        resume_end = self.launcher.index(
            'if publish_first_start_ui {',
            resume_start,
        )
        resume = self.launcher[resume_start:resume_end]

        for branch in (assignment, resume):
            cleanup = branch.index("match terminate_windows_")
            cleanup_success = branch.index("Ok(()) =>", cleanup)
            account = branch.index("record_first_start_native_launch_failure")
            cleanup_failure = branch.index("Err(cleanup_error)", cleanup)
            self.assertLess(cleanup, cleanup_success)
            self.assertLess(cleanup_success, account)
            self.assertLess(account, cleanup_failure)
            self.assertIn("retain_first_start_windows_process", branch)

    def test_native_state_preserves_python_counters_and_deduplicates_run_ids(self):
        helper_start = self.rust.index(
            "fn record_first_start_native_launch_failure("
        )
        helper_end = self.rust.index("\n#[derive(Serialize)]", helper_start)
        helper = self.rust[helper_start:helper_end]

        for required in (
            '"schema": 1',
            '"interrupted_attempts"',
            '"unqualified_comparisons"',
            '"last_interrupted_run_id"',
            '"last_unqualified_run_id"',
            '"disabled"',
            "last_interrupted.as_str() == Some(run_id)",
            "write_private_atomic(&state_path, &bytes)",
        ):
            self.assertIn(required, helper)

    def test_unconfirmed_cleanup_is_not_counted_as_a_safe_fallback(self):
        assignment_start = self.launcher.index(
            "if let Err(error) = assign_windows_child_to_job"
        )
        resume_start = self.launcher.index(
            "if let Err(error) = resume_windows_suspended_child"
        )
        resume_end = self.launcher.index(
            'if publish_first_start_ui {',
            resume_start,
        )

        assignment = self.launcher[assignment_start:resume_start]
        resume = self.launcher[resume_start:resume_end]

        for branch in (assignment, resume):
            cleanup = branch.index("match terminate_windows_")
            cleanup_success = branch.index("Ok(()) =>", cleanup)
            account = branch.index("record_first_start_native_launch_failure")
            cleanup_failure = branch.index("Err(cleanup_error)", cleanup)
            cleanup_failure_arm = branch[cleanup_failure:]

            self.assertLess(cleanup, cleanup_success)
            self.assertLess(cleanup_success, account)
            self.assertIn("retain_first_start_windows_process(", cleanup_failure_arm)
            self.assertNotIn(
                "record_first_start_native_launch_failure",
                cleanup_failure_arm,
            )
            self.assertIn("cleanup is unconfirmed", cleanup_failure_arm)


if __name__ == "__main__":
    unittest.main()
