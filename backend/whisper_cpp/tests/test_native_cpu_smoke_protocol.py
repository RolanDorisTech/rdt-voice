import unittest

from backend.whisper_cpp.scripts.native_cpu_smoke import parse_cpu_worker_ready


class NativeCpuSmokeProtocolTests(unittest.TestCase):
    X64_READY = (
        "READY\t2\tx64\twhisper.cpp/v1.9.5\tcpu\tCPU\tcpu\thost"
    )
    ARM64_READY = (
        "READY\t2\tarm64\twhisper.cpp/v1.9.5\tcpu\tCPU\tcpu\thost"
    )

    def test_accepts_version_two_x64_cpu_handshake(self):
        self.assertEqual(parse_cpu_worker_ready(self.X64_READY), "x64")

    def test_accepts_version_two_arm64_cpu_handshake(self):
        self.assertEqual(parse_cpu_worker_ready(self.ARM64_READY), "arm64")

    def test_rejects_legacy_five_field_handshake(self):
        with self.assertRaisesRegex(RuntimeError, "protocol-v2 required"):
            parse_cpu_worker_ready(
                "READY\tx64\twhisper.cpp/v1.9.5\tcpu\tCPU"
            )

    def test_rejects_wrong_protocol_version(self):
        line = self.X64_READY.replace("READY\t2\t", "READY\t3\t", 1)
        with self.assertRaisesRegex(RuntimeError, "protocol-v2 required"):
            parse_cpu_worker_ready(line)

    def test_rejects_wrong_engine_version(self):
        line = self.X64_READY.replace(
            "whisper.cpp/v1.9.5", "whisper.cpp/v1.9.4", 1
        )
        with self.assertRaisesRegex(RuntimeError, "worker_engine_version_mismatch"):
            parse_cpu_worker_ready(line)

    def test_rejects_non_cpu_provider(self):
        line = self.X64_READY.replace("\tcpu\tCPU\t", "\tcuda\tGPU\t", 1)
        with self.assertRaises(RuntimeError):
            parse_cpu_worker_ready(line)

    def test_rejects_non_cpu_identity(self):
        line = self.X64_READY.replace(
            "\tcpu\thost", "\tpci-bdf\t0000:01:00.0", 1
        )
        with self.assertRaises(RuntimeError):
            parse_cpu_worker_ready(line)

    def test_rejects_incomplete_handshake(self):
        with self.assertRaises(RuntimeError):
            parse_cpu_worker_ready(
                "READY\t2\tx64\twhisper.cpp/v1.9.5\tcpu"
            )


if __name__ == "__main__":
    unittest.main()
