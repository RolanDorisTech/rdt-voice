import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.whisper_cpp import engine as engine_module


class EngineGpuFirstFallbackOrderTests(unittest.TestCase):
    @staticmethod
    def worker_names(
        os_name, platform_name, *, provider="auto",
        windows_dotprod=False, linux_dotprod=False,
    ):
        with tempfile.TemporaryDirectory(
            prefix="rdt-engine-worker-order-"
        ) as directory:
            fake_engine_file = Path(directory) / "engine.py"
            with (
                patch.object(
                    engine_module, "__file__", str(fake_engine_file)
                ),
                patch.object(
                    engine_module,
                    "os",
                    SimpleNamespace(name=os_name, environ=os.environ),
                ),
                patch.object(
                    engine_module,
                    "sys",
                    SimpleNamespace(platform=platform_name),
                ),
                patch.object(
                    engine_module,
                    "_windows_arm_dotprod_available",
                    return_value=windows_dotprod,
                ),
                patch.object(
                    engine_module,
                    "_linux_arm_dotprod_available",
                    return_value=linux_dotprod,
                ),
                patch.dict(
                    os.environ,
                    {
                        "RDT_WHISPER_PROVIDER": provider,
                        "RDT_WHISPER_WORKER_EXE": "",
                    },
                ),
            ):
                return [
                    path.name
                    for path in (
                        engine_module.PersistentWhisperEngine.worker_candidates()
                    )
                ]

    def test_linux_arm64_uses_cuda_vulkan_dotprod_then_portable_cpu(self):
        self.assertEqual(
            self.worker_names(
                "posix", "linux", linux_dotprod=True
            ),
            [
                "rdt_whisper_worker_cuda",
                "rdt_whisper_worker_vulkan",
                "rdt_whisper_worker_dotprod",
                "rdt_whisper_worker",
            ],
        )

    def test_windows_arm64_uses_cuda_vulkan_dotprod_then_portable_cpu(self):
        self.assertEqual(
            self.worker_names(
                "nt", "win32", windows_dotprod=True
            ),
            [
                "rdt_whisper_worker_cuda.exe",
                "rdt_whisper_worker_vulkan.exe",
                "rdt_whisper_worker_dotprod.exe",
                "rdt_whisper_worker.exe",
            ],
        )

    def test_linux_x64_omits_arm_dotprod_worker(self):
        self.assertEqual(
            self.worker_names("posix", "linux", linux_dotprod=False),
            [
                "rdt_whisper_worker_cuda",
                "rdt_whisper_worker_vulkan",
                "rdt_whisper_worker",
            ],
        )

    def test_manual_provider_remains_a_single_worker_constraint(self):
        self.assertEqual(
            self.worker_names(
                "posix", "linux", provider="vulkan", linux_dotprod=True
            ),
            ["rdt_whisper_worker_vulkan"],
        )


if __name__ == "__main__":
    unittest.main()
