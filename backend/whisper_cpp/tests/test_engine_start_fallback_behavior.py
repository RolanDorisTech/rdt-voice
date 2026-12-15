import hashlib
import os
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from backend.whisper_cpp import engine as engine_module


class EngineStartFallbackBehaviorTests(unittest.TestCase):
    @staticmethod
    def make_engine(root):
        worker_names = (
            "rdt_whisper_worker_cuda",
            "rdt_whisper_worker_vulkan",
            "rdt_whisper_worker_dotprod",
            "rdt_whisper_worker",
        )
        workers = []
        for index, name in enumerate(worker_names):
            worker = root / name
            worker.write_bytes(f"mock worker {index}".encode("ascii"))
            worker.chmod(0o755)
            workers.append(worker)

        model = root / "model.bin"
        model.write_bytes(b"mock model")

        engine = engine_module.PersistentWhisperEngine.__new__(
            engine_module.PersistentWhisperEngine
        )
        engine.model_path = model
        engine.model_id = "test-model"
        engine.provider_preference = "auto"
        engine._worker_override = ""
        engine.selection_mode = "automatic"
        engine.requested_provider = "auto"
        engine.process = None
        engine._lines = queue.Queue(maxsize=16)
        engine._reader = None
        engine.architecture = "unknown"
        engine.engine_version = "unknown"
        engine.provider = "unknown"
        engine.worker_variant = "unknown"
        engine.provider_reason = "not started"
        engine._active_device = "unknown"
        engine._active_device_identity_kind = "unknown"
        engine._active_device_identity_value = "-"
        engine._inference_verified = False
        engine._last_transcription_ms = None
        engine._successful_transcriptions = 0
        engine._performance_samples = {}
        engine._fallback_reason = None
        engine._first_start_profile_selection = None
        engine._first_start_profile_rejection = None
        engine._active_first_start_profile_selection = None
        engine._first_start_profile_reverified = False
        engine._active_hardware_breaker_context = None
        engine._recovery_probe_context = None
        engine._startup_recovery_probes_completed = False
        engine._hardware_breaker = None
        engine._bad_worker_paths = set()
        engine._active_worker_path = None
        engine.stop = lambda: setattr(engine, "process", None)
        return engine, workers

    @staticmethod
    def mock_process():
        process = Mock()
        process.poll.return_value = None
        process.stdin = object()
        process.stdout = object()
        return process

    @staticmethod
    def parse_ready(line):
        fields = line.decode("utf-8").rstrip("\r\n").split("\t")
        if len(fields) != 2 or fields[0] != "READY":
            raise RuntimeError("test_ready_record_invalid")
        provider = fields[1]
        return {
            "architecture": "x64",
            "engine_version": "test-engine",
            "provider": provider,
            "device": f"Mock {provider} device",
            "identity_kind": "cpu" if provider == "cpu" else "pci-bdf",
            "identity_value": (
                "host" if provider == "cpu" else "0000:02:00.0"
            ),
        }

    def test_valid_saved_vulkan_profile_is_attempted_before_default_order(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-engine-saved-profile-start-"
        ) as directory:
            root = Path(directory)
            engine, workers = self.make_engine(root)
            selected_worker = workers[1]
            profile = {
                "worker_path": str(selected_worker.resolve()),
                "worker_sha256": hashlib.sha256(
                    selected_worker.read_bytes()
                ).hexdigest(),
                "provider": "vulkan",
                "identity_kind": "pci_bdf",
                "identity_value": "0000:02:00.0",
                "worker_variant": "vulkan",
                "runtime_selector": "0",
                "runtime_selector_kind": "vulkan-ordinal",
            }
            engine._first_start_profile_selection = profile

            launched = []
            launch_environment = Mock(return_value={})

            def fake_popen(command, **kwargs):
                launched.append(Path(command[0]).name)
                engine._lines.put(b"READY\tvulkan\n")
                return self.mock_process()

            with (
                patch.object(
                    engine, "worker_candidates", return_value=workers
                ),
                patch.object(
                    engine_module.subprocess, "Popen",
                    side_effect=fake_popen,
                ),
                patch.object(
                    engine_module.threading, "Thread"
                ) as thread_class,
                patch.object(
                    engine_module.platform, "machine",
                    return_value="x86_64",
                ),
                patch.object(
                    engine_module, "_parse_worker_ready",
                    side_effect=self.parse_ready,
                ),
                patch.object(
                    engine_module, "_validate_expected_worker_identity"
                ),
                patch.object(
                    engine_module, "_validate_first_start_ready"
                ) as validate_profile,
                patch.object(
                    engine_module, "_worker_launch_environment",
                    launch_environment,
                ),
            ):
                thread_class.return_value.start.return_value = None
                engine.start(skip_hardware_probes=True)

            self.assertEqual(launched, [selected_worker.name])
            self.assertEqual(engine.worker_variant, "vulkan")
            self.assertEqual(engine.provider, "Vulkan")
            self.assertEqual(
                engine._active_worker_path, str(selected_worker.resolve())
            )
            self.assertIs(
                engine._active_first_start_profile_selection, profile
            )
            validate_profile.assert_called_once()
            launch_environment.assert_called_once_with(
                selected_worker.resolve(), profile_selection=profile
            )

    def test_start_retries_cuda_vulkan_dotprod_then_portable_cpu(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-engine-complete-fallback-"
        ) as directory:
            root = Path(directory)
            engine, workers = self.make_engine(root)
            launched = []
            ready_provider_by_worker = {
                workers[0].name: "vulkan",
                workers[1].name: "cuda",
                workers[2].name: "vulkan",
                workers[3].name: "cpu",
            }

            def fake_popen(command, **kwargs):
                worker_name = Path(command[0]).name
                launched.append(worker_name)
                reported_provider = ready_provider_by_worker[worker_name]
                engine._lines.put(
                    f"READY\t{reported_provider}\n".encode("utf-8")
                )
                return self.mock_process()

            with (
                patch.object(
                    engine, "worker_candidates", return_value=workers
                ),
                patch.object(
                    engine_module.subprocess, "Popen",
                    side_effect=fake_popen,
                ),
                patch.object(
                    engine_module.threading, "Thread"
                ) as thread_class,
                patch.object(
                    engine_module.platform, "machine",
                    return_value="x86_64",
                ),
                patch.object(
                    engine_module, "_parse_worker_ready",
                    side_effect=self.parse_ready,
                ),
                patch.object(
                    engine_module, "_validate_expected_worker_identity"
                ),
                patch.object(
                    engine_module, "_worker_launch_environment",
                    return_value={},
                ),
            ):
                thread_class.return_value.start.return_value = None
                engine.start(skip_hardware_probes=True)

            self.assertEqual(
                launched,
                [
                    "rdt_whisper_worker_cuda",
                    "rdt_whisper_worker_vulkan",
                    "rdt_whisper_worker_dotprod",
                    "rdt_whisper_worker",
                ],
            )
            self.assertEqual(engine.worker_variant, "cpu")
            self.assertEqual(engine.provider, "CPU")
            self.assertEqual(
                engine._active_worker_path, str(workers[3].resolve())
            )
            self.assertTrue(engine._fallback_reason)
            self.assertEqual(
                engine._bad_worker_paths,
                {str(worker.resolve()) for worker in workers[:3]},
            )


if __name__ == "__main__":
    unittest.main()
