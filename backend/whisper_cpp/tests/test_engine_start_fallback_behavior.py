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
            launch_environments = {}

            def fake_popen(command, **kwargs):
                worker_name = Path(command[0]).name
                launched.append(worker_name)
                launch_environments[worker_name] = kwargs["env"]
                engine._lines.put(b"READY\tvulkan\n")
                return self.mock_process()

            def parse_saved_ready(line):
                ready = self.parse_ready(line)
                ready["identity_kind"] = "pci_bdf"
                return ready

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
                    side_effect=parse_saved_ready,
                ),
                patch.dict(
                    os.environ,
                    {
                        "RDT_WHISPER_DEVICE_SELECTOR": "9",
                        "RDT_WHISPER_DEVICE_INDEX": "8",
                        "CUDA_VISIBLE_DEVICES": "7",
                        "GGML_VK_VISIBLE_DEVICES": "6",
                        "GGML_CUDA_DEVICES": "5",
                        "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_KIND": "",
                        "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_VALUE": "",
                    },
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
            selected_environment = launch_environments[selected_worker.name]
            self.assertEqual(
                selected_environment["RDT_WHISPER_DEVICE_SELECTOR"], "0"
            )
            self.assertEqual(
                selected_environment["GGML_VK_VISIBLE_DEVICES"], "0"
            )
            self.assertNotIn("CUDA_VISIBLE_DEVICES", selected_environment)
            self.assertNotIn("RDT_WHISPER_DEVICE_INDEX", selected_environment)
            self.assertNotIn("GGML_CUDA_DEVICES", selected_environment)

    def test_saved_profile_identity_change_blocks_first_inference_verification(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-profile-post-inference-identity-"
        ) as directory:
            root = Path(directory)
            engine, workers = self.make_engine(root)
            selected_worker = workers[0]
            profile = {
                "worker_path": str(selected_worker.resolve()),
                "worker_sha256": hashlib.sha256(
                    selected_worker.read_bytes()
                ).hexdigest(),
                "provider": "cuda",
                "identity_kind": "pci_bdf",
                "identity_value": "0000:01:00.0",
                "worker_variant": "cuda",
            }
            engine._active_first_start_profile_selection = profile
            engine._active_worker_path = str(selected_worker.resolve())
            engine._active_device_identity_kind = "pci_bdf"
            engine._active_device_identity_value = "0000:02:00.0"
            engine.provider = "CUDA"
            engine.worker_variant = "cuda"
            engine.process = self.mock_process()
            engine._first_start_profile_reverified = False
            engine._inference_verified = False
            engine._successful_transcriptions = 0

            with self.assertRaisesRegex(
                RuntimeError, "first_start_profile_identity_changed"
            ):
                engine._record_successful_inference(12.0)

            self.assertFalse(engine._first_start_profile_reverified)
            self.assertFalse(engine._inference_verified)
            self.assertEqual(engine._successful_transcriptions, 0)
            self.assertIsNone(engine._last_transcription_ms)

    def test_profile_launch_environment_maps_gpu_selectors_and_isolates_cpu(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-profile-selector-environment-"
        ) as directory:
            root = Path(directory)
            _, workers = self.make_engine(root)
            cuda_selector = "GPU-12345678-1234-1234-1234-123456789abc"
            inherited = {
                "RDT_WHISPER_DEVICE_SELECTOR": "9",
                "RDT_WHISPER_DEVICE_INDEX": "8",
                "CUDA_VISIBLE_DEVICES": "7",
                "GGML_VK_VISIBLE_DEVICES": "6",
                "GGML_CUDA_DEVICES": "5",
            }
            with patch.dict(os.environ, inherited):
                cuda_environment = engine_module._worker_launch_environment(
                    workers[0],
                    profile_selection={"runtime_selector": cuda_selector},
                )
                vulkan_environment = engine_module._worker_launch_environment(
                    workers[1],
                    profile_selection={"runtime_selector": "3"},
                )
                dotprod_environment = engine_module._worker_launch_environment(
                    workers[2]
                )
                cpu_environment = engine_module._worker_launch_environment(
                    workers[3]
                )

            self.assertEqual(
                cuda_environment["RDT_WHISPER_DEVICE_SELECTOR"],
                cuda_selector,
            )
            self.assertEqual(
                cuda_environment["CUDA_VISIBLE_DEVICES"], cuda_selector
            )
            self.assertNotIn("GGML_VK_VISIBLE_DEVICES", cuda_environment)
            self.assertNotIn("RDT_WHISPER_DEVICE_INDEX", cuda_environment)
            self.assertNotIn("GGML_CUDA_DEVICES", cuda_environment)

            self.assertEqual(
                vulkan_environment["RDT_WHISPER_DEVICE_SELECTOR"], "3"
            )
            self.assertEqual(
                vulkan_environment["GGML_VK_VISIBLE_DEVICES"], "3"
            )
            self.assertNotIn("CUDA_VISIBLE_DEVICES", vulkan_environment)
            self.assertNotIn("RDT_WHISPER_DEVICE_INDEX", vulkan_environment)
            self.assertNotIn("GGML_CUDA_DEVICES", vulkan_environment)

            forbidden = {
                "RDT_WHISPER_DEVICE_SELECTOR",
                "RDT_WHISPER_DEVICE_INDEX",
                "CUDA_VISIBLE_DEVICES",
                "GGML_VK_VISIBLE_DEVICES",
                "GGML_CUDA_DEVICES",
            }
            for worker_name, environment in (
                (workers[2].name, dotprod_environment),
                (workers[3].name, cpu_environment),
            ):
                self.assertTrue(
                    forbidden.isdisjoint(environment),
                    f"{worker_name} inherited GPU-selection environment",
                )



    def test_saved_profile_wrong_physical_identity_retries_next_candidate(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-saved-profile-identity-retry-"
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
            launch_environments = {}
            parsed_count = 0

            def fake_popen(command, **kwargs):
                worker_name = Path(command[0]).name
                launched.append(worker_name)
                launch_environments[worker_name] = kwargs["env"]
                provider = "vulkan" if worker_name == selected_worker.name else "cuda"
                engine._lines.put(
                    f"READY\t{provider}\n".encode("utf-8")
                )
                return self.mock_process()

            def parse_ready_with_wrong_first_identity(line):
                nonlocal parsed_count
                ready = self.parse_ready(line)
                ready["identity_kind"] = "pci_bdf"
                ready["identity_value"] = (
                    "0000:03:00.0" if parsed_count == 0 else "0000:02:00.0"
                )
                parsed_count += 1
                return ready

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
                    side_effect=parse_ready_with_wrong_first_identity,
                ),
                patch.dict(
                    os.environ,
                    {
                        "RDT_WHISPER_DEVICE_SELECTOR": "",
                        "RDT_WHISPER_DEVICE_INDEX": "",
                        "CUDA_VISIBLE_DEVICES": "",
                        "GGML_VK_VISIBLE_DEVICES": "",
                        "GGML_CUDA_DEVICES": "",
                        "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_KIND": "",
                        "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_VALUE": "",
                    },
                ),
            ):
                thread_class.return_value.start.return_value = None
                engine.start(skip_hardware_probes=True)

            self.assertEqual(
                launched,
                [selected_worker.name, workers[0].name],
            )
            self.assertEqual(engine.worker_variant, "cuda")
            self.assertEqual(engine.provider, "CUDA")
            self.assertEqual(
                engine._active_worker_path, str(workers[0].resolve())
            )
            self.assertEqual(
                engine._active_device_identity_value, "0000:02:00.0"
            )
            self.assertIn(
                str(selected_worker.resolve()), engine._bad_worker_paths
            )
            self.assertIsNone(engine._active_first_start_profile_selection)
            self.assertEqual(
                launch_environments[selected_worker.name][
                    "GGML_VK_VISIBLE_DEVICES"
                ],
                "0",
            )



    def test_start_retries_cuda_vulkan_dotprod_then_portable_cpu(self):
        with tempfile.TemporaryDirectory(
            prefix="rdt-engine-complete-fallback-"
        ) as directory:
            root = Path(directory)
            engine, workers = self.make_engine(root)
            launched = []
            launch_environments = {}
            ready_provider_by_worker = {
                workers[0].name: "vulkan",
                workers[1].name: "cuda",
                workers[2].name: "vulkan",
                workers[3].name: "cpu",
            }

            def fake_popen(command, **kwargs):
                worker_name = Path(command[0]).name
                launched.append(worker_name)
                launch_environments[worker_name] = kwargs["env"]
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
                patch.dict(
                    os.environ,
                    {
                        "RDT_WHISPER_DEVICE_SELECTOR": "1",
                        "RDT_WHISPER_DEVICE_INDEX": "",
                        "CUDA_VISIBLE_DEVICES": "1",
                        "GGML_VK_VISIBLE_DEVICES": "1",
                        "GGML_CUDA_DEVICES": "1",
                        "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_KIND": "",
                        "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_VALUE": "",
                    },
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

            forbidden_gpu_environment = {
                "RDT_WHISPER_DEVICE_SELECTOR",
                "RDT_WHISPER_DEVICE_INDEX",
                "CUDA_VISIBLE_DEVICES",
                "GGML_VK_VISIBLE_DEVICES",
                "GGML_CUDA_DEVICES",
            }
            for worker in workers[2:]:
                self.assertTrue(
                    forbidden_gpu_environment.isdisjoint(
                        launch_environments[worker.name]
                    ),
                    f"{worker.name} inherited GPU-selection environment",
                )


if __name__ == "__main__":
    unittest.main()
