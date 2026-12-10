import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.whisper_cpp.hardware.runner import (
    _restore_environment,
    _set_candidate_environment,
)


class HardwareRunnerEnvironmentIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            prefix="rdt-runner-environment-"
        )
        self.root = Path(self.temp.name)
        self.worker = self.root / "rdt_whisper_worker"
        self.worker.write_bytes(b"test worker executable")
        self.worker.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def _candidate(self, provider):
        if provider == "cpu":
            return {
                "candidate_id": "cpu-host",
                "provider": "cpu",
                "identity_kind": "cpu",
                "identity_value": "host",
                "worker_path": str(self.worker),
            }

        return {
            "candidate_id": f"{provider}-device-1",
            "provider": provider,
            "identity_kind": "pci-bdf",
            "identity_value": "0000:02:00.0",
            "worker_path": str(self.worker),
            "runtime_selector": "1",
            "runtime_selector_kind": (
                "cuda-ordinal" if provider == "cuda" else "vulkan-ordinal"
            ),
        }

    def test_gpu_candidates_start_without_inherited_visibility_filters(self):
        inherited = {
            "RDT_WHISPER_PROVIDER": "stale-provider",
            "RDT_WHISPER_DEVICE_SELECTOR": "99",
            "RDT_WHISPER_DEVICE_INDEX": "98",
            "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_KIND": "stale-kind",
            "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_VALUE": "stale-device",
            "GGML_CUDA_DEVICES": "stale-cuda",
            "GGML_VK_VISIBLE_DEVICES": "99",
            "CUDA_VISIBLE_DEVICES": "GPU-STALE",
        }

        for provider in ("cuda", "vulkan"):
            with self.subTest(provider=provider):
                with patch.dict(os.environ, inherited, clear=False):
                    previous = _set_candidate_environment(
                        self._candidate(provider)
                    )
                    try:
                        self.assertEqual(
                            os.environ["RDT_WHISPER_PROVIDER"], "auto"
                        )
                        self.assertEqual(
                            os.environ["RDT_WHISPER_DEVICE_SELECTOR"], "1"
                        )
                        self.assertEqual(
                            os.environ[
                                "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_KIND"
                            ],
                            "pci-bdf",
                        )
                        self.assertEqual(
                            os.environ[
                                "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_VALUE"
                            ],
                            "0000:02:00.0",
                        )
                        for key in (
                            "GGML_CUDA_DEVICES",
                            "GGML_VK_VISIBLE_DEVICES",
                            "CUDA_VISIBLE_DEVICES",
                        ):
                            self.assertNotIn(key, os.environ)
                    finally:
                        _restore_environment(previous)

                    for key, value in inherited.items():
                        self.assertEqual(os.environ.get(key), value)

    def test_cpu_fallback_cannot_inherit_gpu_visibility_filters(self):
        inherited = {
            "RDT_WHISPER_PROVIDER": "cuda",
            "RDT_WHISPER_DEVICE_SELECTOR": "1",
            "RDT_WHISPER_DEVICE_INDEX": "1",
            "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_KIND": "pci-bdf",
            "RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_VALUE": "0000:02:00.0",
            "GGML_CUDA_DEVICES": "1",
            "GGML_VK_VISIBLE_DEVICES": "1",
            "CUDA_VISIBLE_DEVICES": "GPU-STALE",
        }

        with patch.dict(os.environ, inherited, clear=False):
            previous = _set_candidate_environment(self._candidate("cpu"))
            try:
                self.assertEqual(os.environ["RDT_WHISPER_PROVIDER"], "auto")
                self.assertEqual(
                    os.environ["RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_KIND"],
                    "cpu",
                )
                self.assertEqual(
                    os.environ["RDT_WHISPER_EXPECTED_DEVICE_IDENTITY_VALUE"],
                    "host",
                )
                for key in (
                    "RDT_WHISPER_DEVICE_SELECTOR",
                    "RDT_WHISPER_DEVICE_INDEX",
                    "GGML_CUDA_DEVICES",
                    "GGML_VK_VISIBLE_DEVICES",
                    "CUDA_VISIBLE_DEVICES",
                ):
                    self.assertNotIn(key, os.environ)
            finally:
                _restore_environment(previous)

            for key, value in inherited.items():
                self.assertEqual(os.environ.get(key), value)


if __name__ == "__main__":
    unittest.main()
