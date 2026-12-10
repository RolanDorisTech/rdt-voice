from __future__ import annotations

import os
import unittest
from unittest import mock
from contextlib import contextmanager
from typing import Iterator

from hardware.first_start import (
    CPU_READINESS_TIMEOUT_ENV,
    _configured_cpu_readiness_timeout_seconds,
)


_MISSING = object()


@contextmanager
def without_environment_value(name: str) -> Iterator[None]:
    previous = os.environ.pop(name, _MISSING)
    try:
        yield
    finally:
        if previous is not _MISSING:
            os.environ[name] = str(previous)


class CpuReadinessTimeoutConfigurationTests(unittest.TestCase):
    def test_missing_timeout_remains_unconfigured(self):
        with without_environment_value(CPU_READINESS_TIMEOUT_ENV):
            self.assertIsNone(_configured_cpu_readiness_timeout_seconds())

    def test_empty_or_whitespace_timeout_remains_unconfigured(self):
        for value in ("", " ", "\t\n"):
            with self.subTest(value=repr(value)):
                with mock.patch.dict(
                    os.environ, {CPU_READINESS_TIMEOUT_ENV: value}
                ):
                    self.assertIsNone(
                        _configured_cpu_readiness_timeout_seconds()
                    )

    def test_accepts_finite_positive_values_below_session_limit(self):
        for raw, expected in (
            ("0.5", 0.5),
            ("30", 30.0),
            ("90.25", 90.25),
            ("179.999", 179.999),
        ):
            with self.subTest(raw=raw):
                with mock.patch.dict(
                    os.environ, {CPU_READINESS_TIMEOUT_ENV: raw}
                ):
                    self.assertEqual(
                        _configured_cpu_readiness_timeout_seconds(),
                        expected,
                    )

    def test_rejects_nonpositive_and_session_limit_values(self):
        for raw in ("0", "-0.1", "-30", "180", "180.001"):
            with self.subTest(raw=raw):
                with mock.patch.dict(
                    os.environ, {CPU_READINESS_TIMEOUT_ENV: raw}
                ):
                    with self.assertRaisesRegex(
                        ValueError,
                        "^cpu_readiness_timeout_configuration_invalid$",
                    ):
                        _configured_cpu_readiness_timeout_seconds()

    def test_rejects_nonfinite_values(self):
        for raw in ("nan", "inf", "-inf", "Infinity", "-NaN"):
            with self.subTest(raw=raw):
                with mock.patch.dict(
                    os.environ, {CPU_READINESS_TIMEOUT_ENV: raw}
                ):
                    with self.assertRaisesRegex(
                        ValueError,
                        "^cpu_readiness_timeout_configuration_invalid$",
                    ):
                        _configured_cpu_readiness_timeout_seconds()

    def test_rejects_non_numeric_values(self):
        for raw in ("fast", "30s", "1,5", "0x20"):
            with self.subTest(raw=raw):
                with mock.patch.dict(
                    os.environ, {CPU_READINESS_TIMEOUT_ENV: raw}
                ):
                    with self.assertRaisesRegex(
                        ValueError,
                        "^cpu_readiness_timeout_configuration_invalid$",
                    ):
                        _configured_cpu_readiness_timeout_seconds()


if __name__ == "__main__":
    unittest.main()
