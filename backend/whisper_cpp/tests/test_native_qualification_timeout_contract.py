from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]

LONG_JOBS = {
    ".github/workflows/linux-native-qualification.yml": {
        "linux-native-qualification": 360,
    },
    ".github/workflows/windows-x64-installer.yml": {
        "package": 360,
    },
    ".github/workflows/windows-arm64-installer.yml": {
        "build-cuda-arm64-worker": 360,
        "package": 360,
    },
}

SHORT_JOBS = {
    ".github/workflows/linux-native-qualification.yml": {
        "updater-contract": 2,
        "signing-preflight": 15,
    },
    ".github/workflows/windows-x64-installer.yml": {
        "updater-contract": 10,
        "signing-preflight": 15,
    },
    ".github/workflows/windows-arm64-installer.yml": {
        "updater-contract": 2,
        "signing-preflight": 15,
    },
}


def job_body(source: str, job_id: str, workflow: str) -> list[str]:
    lines = source.splitlines()
    header = f"  {job_id}:"
    starts = [index for index, line in enumerate(lines) if line == header]
    if len(starts) != 1:
        raise AssertionError(
            f"{workflow}: expected one job {job_id!r}; found {len(starts)}"
        )

    start = starts[0]
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if re.fullmatch(r"  [A-Za-z0-9_-]+:\s*", lines[index]):
            end = index
            break
    return lines[start + 1:end]


def job_timeout(source: str, job_id: str, workflow: str) -> int:
    body = job_body(source, job_id, workflow)
    values = [
        int(match.group(1))
        for line in body
        if (match := re.fullmatch(r"    timeout-minutes:\s*(\d+)", line))
    ]
    if len(values) != 1:
        raise AssertionError(
            f"{workflow} job {job_id}: expected one job-level timeout; found {values}"
        )
    return values[0]


class NativeQualificationTimeoutContractTests(unittest.TestCase):
    def test_all_long_native_build_and_package_jobs_use_six_hours(self):
        for workflow, jobs in LONG_JOBS.items():
            source = (ROOT / workflow).read_text(encoding="utf-8")
            for job_id, expected in jobs.items():
                with self.subTest(workflow=workflow, job=job_id):
                    self.assertEqual(
                        job_timeout(source, job_id, workflow),
                        expected,
                    )

    def test_contract_and_signing_preflights_use_bounded_timeouts(self):
        for workflow, jobs in SHORT_JOBS.items():
            source = (ROOT / workflow).read_text(encoding="utf-8")
            for job_id, expected in jobs.items():
                with self.subTest(workflow=workflow, job=job_id):
                    self.assertEqual(
                        job_timeout(source, job_id, workflow),
                        expected,
                    )

    def test_linux_matrix_keeps_fail_fast_disabled(self):
        workflow_path = ".github/workflows/linux-native-qualification.yml"
        source = (ROOT / workflow_path).read_text(encoding="utf-8")
        body = job_body(source, "linux-native-qualification", workflow_path)
        self.assertIn("      fail-fast: false", body)
        self.assertIn(
            "    needs: [signing-preflight, select_linux_matrix, verify-private-ffmpeg-rpath]",
            body,
        )
        self.assertIn(
            "      matrix: ${{ fromJSON(needs.select_linux_matrix.outputs.matrix) }}",
            body,
        )

        selector_body = job_body(source, "select_linux_matrix", workflow_path)
        self.assertTrue(
            any("outputs.matrix" in line for line in selector_body),
            "Linux architecture selector must expose its selected matrix as a job output",
        )


if __name__ == "__main__":
    unittest.main()
