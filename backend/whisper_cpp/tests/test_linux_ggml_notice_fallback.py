import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend/linux/scripts"))

from collect_third_party_notices import (
    _collect_whisper_notices,
    _resolve_pinned_ggml_license,
)


LICENSE_BYTES = (
    "MIT License\n\n"
    "Copyright (c) 2023-2026 The ggml authors\n\n"
    "Permission is hereby granted, free of charge, to any person obtaining a copy\n"
    "of this software and associated documentation files (the Software), to deal\n"
    "in the Software without restriction, including without limitation the rights\n"
    "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell\n"
    "copies of the Software, and to permit persons to whom the Software is\n"
    "furnished to do so, subject to the following conditions:\n\n"
    "The above copyright notice and this permission notice will be included in all\n"
    "copies or substantial portions of the Software.\n\n"
    'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR\n'
    "IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,\n"
    "FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE\n"
    "AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER\n"
    "LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,\n"
    "OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE\n"
    "SOFTWARE.\n"
).encode("utf-8")


class LinuxGgmlNoticeFallbackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)

        self.repo = base / "repo"
        self.source = base / "whisper.cpp"
        self.ggml = self.source / "ggml"
        self.ggml.mkdir(parents=True)

        (self.source / "LICENSE").write_text(
            "Whisper root license\n", encoding="utf-8"
        )
        (self.ggml / "CMakeLists.txt").write_text(
            "set(GGML_VERSION_MAJOR 0)\n"
            "set(GGML_VERSION_MINOR 26)\n"
            "set(GGML_VERSION_PATCH 0)\n",
            encoding="utf-8",
        )

        self.whisper_commit = "a" * 40
        self.ggml_commit = "b" * 40

        self.license_path = self.repo / "licenses/third-party/ggml/LICENSE"
        self.license_path.parent.mkdir(parents=True)
        self.license_path.write_bytes(LICENSE_BYTES)

        self.provenance_path = self.license_path.with_name("LICENSE-SOURCE.txt")
        self.provenance_path.write_text(
            "Upstream project: ggml-org/ggml\n"
            "Upstream version: 0.26.0\n"
            "Upstream commit: d7cb574\n"
            "Upstream license: https://raw.githubusercontent.com/ggml-org/ggml/d7cb574/LICENSE\n",
            encoding="utf-8",
        )

        pin_file = self.repo / "backend/whisper_cpp/engine-pins.json"
        pin_file.parent.mkdir(parents=True)
        pin_file.write_text(
            json.dumps({"source_commit": self.whisper_commit}),
            encoding="utf-8",
        )

        self.destination = base / "notices"
        self.destination.mkdir()
        (self.destination / "BUILD-NOTICES.md").write_text(
            "# Build notices\n",
            encoding="utf-8",
        )

    def mock_git(self, parent=None, submodule=None, license_blob=LICENSE_BYTES):
        parent = parent or self.ggml_commit
        submodule = submodule or self.ggml_commit

        def run(args, **kwargs):
            if "ls-tree" in args:
                return subprocess.CompletedProcess(
                    args,
                    0,
                    stdout=f"160000 commit {parent}\tggml\n",
                    stderr="",
                )

            if "rev-parse" in args:
                repo_path = Path(args[args.index("-C") + 1]).resolve()
                commit = (
                    self.whisper_commit
                    if repo_path == self.source.resolve()
                    else submodule
                )
                return subprocess.CompletedProcess(
                    args, 0, stdout=commit + "\n", stderr=""
                )

            if "show" in args:
                return subprocess.CompletedProcess(
                    args, 0, stdout=license_blob, stderr=b""
                )

            raise AssertionError(f"Unexpected git command: {args}")

        return run

    def test_accepts_license_matching_the_pinned_submodule_blob(self):
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git(),
        ):
            license_path, provenance_path, commit = _resolve_pinned_ggml_license(
                self.repo, self.source
            )

        self.assertEqual(license_path, self.license_path)
        self.assertEqual(provenance_path, self.provenance_path)
        self.assertEqual(commit, self.ggml_commit)

    def test_rejects_submodule_head_different_from_gitlink(self):
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git(parent="c" * 40, submodule="b" * 40),
        ):
            with self.assertRaisesRegex(RuntimeError, "differs from the pinned"):
                _resolve_pinned_ggml_license(self.repo, self.source)

    def test_rejects_wrong_ggml_version(self):
        (self.ggml / "CMakeLists.txt").write_text(
            "set(GGML_VERSION_MAJOR 0)\n"
            "set(GGML_VERSION_MINOR 27)\n"
            "set(GGML_VERSION_PATCH 0)\n",
            encoding="utf-8",
        )
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git(),
        ):
            with self.assertRaisesRegex(RuntimeError, "reports v0.27.0"):
                _resolve_pinned_ggml_license(self.repo, self.source)

    def test_rejects_license_different_from_pinned_git_blob(self):
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git(license_blob=b"Different license\n"),
        ):
            with self.assertRaisesRegex(RuntimeError, "differs from the exact pinned"):
                _resolve_pinned_ggml_license(self.repo, self.source)

    def test_rejects_missing_root_license_copy(self):
        self.license_path.unlink()
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git(),
        ):
            with self.assertRaisesRegex(
                RuntimeError, "root GGML license copy is missing or unsafe"
            ):
                _resolve_pinned_ggml_license(self.repo, self.source)

    def test_rejects_missing_provenance(self):
        self.provenance_path.unlink()
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git(),
        ):
            with self.assertRaisesRegex(RuntimeError, "provenance record is missing"):
                _resolve_pinned_ggml_license(self.repo, self.source)

    def test_full_collector_copies_license_and_provenance_into_notice_tree(self):
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git(),
        ):
            result = _collect_whisper_notices(
                self.repo, self.source, self.destination
            )

        packaged_license = self.destination / "whisper.cpp/ggml/LICENSE"
        packaged_provenance = (
            self.destination / "whisper.cpp/ggml/LICENSE-SOURCE.txt"
        )

        self.assertEqual(packaged_license.read_bytes(), LICENSE_BYTES)
        self.assertTrue(packaged_provenance.is_file())
        self.assertEqual(result["source_commit"], self.whisper_commit)
        self.assertTrue(
            any(
                item["path"] == "whisper.cpp/ggml/LICENSE"
                for item in result["license_notice_files"]
            )
        )
        self.assertTrue(
            any(
                item["path"] == "whisper.cpp/ggml/LICENSE-SOURCE.txt"
                for item in result["license_notice_files"]
            )
        )


if __name__ == "__main__":
    unittest.main()
