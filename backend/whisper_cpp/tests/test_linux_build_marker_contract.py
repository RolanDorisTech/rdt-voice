from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/linux-native-qualification.yml"


class TestLinuxBuildMarkerContract(unittest.TestCase):
    def test_linux_matrix_markers_match_next_unconsumed_builds(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        payloads = re.findall(r"matrix='([^']+)'", source)
        self.assertEqual(len(payloads), 3)

        values = {"x64": [], "ARM64": []}
        for payload in payloads:
            matrix = json.loads(payload)
            for entry in matrix["include"]:
                values[entry["arch"]].append(entry["marker"])

        self.assertEqual(values["x64"], ["5L003", "5L003"])
        self.assertEqual(values["ARM64"], ["4L003", "4L003"])


if __name__ == "__main__":
    unittest.main()
