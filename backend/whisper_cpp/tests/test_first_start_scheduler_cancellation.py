import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import sys
from pathlib import Path as _Path

_WHISPER_CPP_ROOT = str(_Path(__file__).resolve().parents[1])
if _WHISPER_CPP_ROOT not in sys.path:
    sys.path.insert(0, _WHISPER_CPP_ROOT)

from hardware.benchmark import run_first_start_benchmark


class CancellationFlag:
    def __init__(self, requested=False):
        self.requested = requested

    def is_set(self):
        return self.requested


class FirstStartSchedulerCancellationTests(unittest.TestCase):
    @staticmethod
    def context():
        return {
            "os": "linux",
            "architecture": "x86_64",
            "runtime_fingerprint": "test-runtime-fingerprint",
            "worker_build": "test-worker-build",
            "model_id": "test-model",
            "model_sha256": "a" * 64,
            "fixture_sha256": "b" * 64,
            "language": "auto",
        }

    @staticmethod
    def candidates(count=3):
        return [
            {
                "candidate_id": f"cuda-test-{index}",
                "provider": "cuda",
                "identity_kind": "pci-bdf",
                "identity_value": f"0000:{index:02x}:00.0",
                "worker_path": f"/test-bundle/cuda-worker-{index}",
                "worker_sha256": f"{index:064x}",
                "hardware_class": "discrete-gpu",
                "device": f"Test GPU {index}",
                "driver": "test-driver",
                "driver_version": "test-driver-version",
                "runtime_version": "test-runtime-version",
                "capability_score": 100 - index,
                "dedicated_memory_bytes": index * 1024**3,
                "eligible": True,
            }
            for index in range(1, count + 1)
        ]

    @staticmethod
    def measurement(candidate, context):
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
            "inference_times_ms": [10.0, 11.0],
            "audio_duration_ms": 12000.0,
            "load_ms": 2.0,
            "warmup_ms": 1.0,
        }

    def test_cancel_after_candidate_preserves_best_result_and_pending_checkpoint(self):
        cancel = CancellationFlag()
        candidates = self.candidates()
        context = self.context()
        seen = []
        progress = []

        def runner(candidate, candidate_context):
            seen.append(candidate["candidate_id"])
            result = self.measurement(candidate, context)
            if len(seen) == 1:
                cancel.requested = True
            return result

        with tempfile.TemporaryDirectory() as directory:
            cache_path = Path(directory) / "first-start-profile.json"
            report = run_first_start_benchmark(
                candidates,
                context,
                runner,
                cache_path=cache_path,
                force=True,
                progress_callback=progress.append,
                cancel_event=cancel,
            )

            ordered_ids = [
                item["candidate_id"] for item in report["candidate_order"]
            ]
            self.assertEqual(seen, ordered_ids[:1])
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(report["selection_kind"], "incomplete")
            self.assertEqual(report["reason"], "first_start_cancelled_by_user")
            self.assertEqual(report["selected_candidate_id"], seen[0])
            self.assertEqual(report["pending_candidate_ids"], ordered_ids[1:])
            self.assertEqual(
                [item["status"] for item in report["candidate_results"]],
                ["qualified", "skipped", "skipped"],
            )

            checkpoint_path = cache_path.with_name(
                cache_path.name + ".checkpoint"
            )
            self.assertTrue(checkpoint_path.is_file())
            checkpoint = json.loads(
                checkpoint_path.read_text(encoding="utf-8")
            )
            self.assertEqual(
                [item["candidate_id"] for item in checkpoint["candidate_results"]],
                seen,
            )
            self.assertEqual(
                checkpoint["pending_candidate_ids"], ordered_ids[1:]
            )
            self.assertTrue(
                any(
                    item.get("phase") == "benchmark-incomplete"
                    and item.get("reason") == "first_start_cancelled_by_user"
                    for item in progress
                )
            )

    def test_cancel_before_first_candidate_runs_nothing_and_keeps_all_pending(self):
        cancel = CancellationFlag(requested=True)
        candidates = self.candidates()
        context = self.context()
        seen = []
        progress = []

        def runner(candidate, candidate_context):
            seen.append(candidate["candidate_id"])
            return self.measurement(candidate, context)

        with tempfile.TemporaryDirectory() as directory:
            cache_path = Path(directory) / "first-start-profile.json"
            report = run_first_start_benchmark(
                candidates,
                context,
                runner,
                cache_path=cache_path,
                force=True,
                progress_callback=progress.append,
                cancel_event=cancel,
            )

            ordered_ids = [
                item["candidate_id"] for item in report["candidate_order"]
            ]
            self.assertEqual(seen, [])
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(report["selected_candidate_id"], None)
            self.assertEqual(report["pending_candidate_ids"], ordered_ids)
            self.assertTrue(
                all(item["status"] == "skipped" for item in report["candidate_results"])
            )

            checkpoint_path = cache_path.with_name(
                cache_path.name + ".checkpoint"
            )
            checkpoint = json.loads(
                checkpoint_path.read_text(encoding="utf-8")
            )
            self.assertEqual(checkpoint["candidate_results"], [])
            self.assertEqual(checkpoint["pending_candidate_ids"], ordered_ids)

    def test_candidate_failure_does_not_prevent_remaining_candidates(self):
        candidates = self.candidates(count=3)
        context = self.context()
        seen = []

        def runner(candidate, candidate_context):
            seen.append(candidate["candidate_id"])
            if len(seen) == 1:
                raise RuntimeError("injected candidate-only failure")
            return self.measurement(candidate, context)

        with tempfile.TemporaryDirectory() as directory:
            report = run_first_start_benchmark(
                candidates,
                context,
                runner,
                cache_path=Path(directory) / "first-start-profile.json",
                force=True,
            )

        self.assertEqual(len(seen), 3)
        self.assertEqual(
            len({item["candidate_id"] for item in report["candidate_results"]}),
            3,
        )
        statuses = [item["status"] for item in report["candidate_results"]]
        self.assertEqual(statuses.count("disqualified"), 1)
        self.assertEqual(statuses.count("qualified"), 2)
        self.assertEqual(report["status"], "measured")
        self.assertEqual(report["selection_kind"], "measured")
        self.assertIsNotNone(report["selected_candidate_id"])

    def test_each_candidate_receives_an_independent_sixty_second_deadline(self):
        candidates = self.candidates(count=2)
        context = self.context()
        observed = []
        clock = [1000.0]

        def fake_monotonic():
            value = clock[0]
            clock[0] += 0.01
            return value

        def runner(candidate, candidate_context):
            deadline = candidate_context.get("_candidate_deadline_monotonic")
            self.assertIsInstance(deadline, (int, float))
            remaining = deadline - time.monotonic()
            observed.append((candidate["candidate_id"], deadline, remaining))
            return self.measurement(candidate, context)

        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "hardware.benchmark.time.monotonic",
                side_effect=fake_monotonic,
            ):
                report = run_first_start_benchmark(
                    candidates,
                    context,
                    runner,
                    cache_path=Path(directory) / "first-start-profile.json",
                    force=True,
                    candidate_timeout_seconds=60.0,
                    session_deadline_enabled=False,
                )

        self.assertEqual(report["status"], "measured")
        self.assertEqual(len(observed), 2)
        self.assertGreater(observed[0][2], 55.0)
        self.assertGreater(observed[1][2], 55.0)
        self.assertLessEqual(observed[0][2], 60.0)
        self.assertLessEqual(observed[1][2], 60.0)
        self.assertGreater(observed[1][1], observed[0][1])

    def test_none_cancellation_event_preserves_normal_comparison(self):
        candidates = self.candidates(count=2)
        context = self.context()
        seen = []

        def runner(candidate, candidate_context):
            seen.append(candidate["candidate_id"])
            return self.measurement(candidate, context)

        with tempfile.TemporaryDirectory() as directory:
            report = run_first_start_benchmark(
                candidates,
                context,
                runner,
                cache_path=Path(directory) / "first-start-profile.json",
                force=True,
                cancel_event=None,
            )

        self.assertEqual(len(seen), 2)
        self.assertEqual(report["status"], "measured")
        self.assertEqual(report["selection_kind"], "measured")
        self.assertIsNotNone(report["selected_candidate_id"])


if __name__ == "__main__":
    unittest.main()
