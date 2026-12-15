import hashlib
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


LICENSE_BYTES = (ROOT / "licenses/third-party/ggml/LICENSE").read_bytes().replace(b"\r\n", b"\n")
if hashlib.sha256(LICENSE_BYTES).hexdigest() != "94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d":
    raise RuntimeError("vendored GGML license fixture has an unexpected digest")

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
            "Upstream license: https://raw.githubusercontent.com/ggml-org/ggml/d7cb574/LICENSE\n"
            "Upstream license SHA-256: 94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d\n"
            "Build-time acceptance verifies this exact upstream license digest and GGML_VERSION 0.26.0 from the pinned whisper.cpp source. When GGML is a gitlink, its exact LICENSE blob is additionally compared.\n",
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

        tab = chr(9)
        nl = chr(10)

        def run(args, **kwargs):
            repository = Path(args[args.index("-C") + 1]).resolve()

            if "ls-tree" in args:
                position = args.index("ls-tree")
                treeish, filename = args[position + 1:position + 3]

                if (
                    repository == self.source.resolve()
                    and treeish == "HEAD"
                    and filename == "ggml"
                ):
                    output = f"160000 commit {parent}{tab}ggml{nl}"
                elif (
                    repository == self.ggml.resolve()
                    and filename == "CMakeLists.txt"
                ):
                    output = f"100644 blob {'f' * 40}{tab}CMakeLists.txt{nl}"
                elif (
                    repository == self.ggml.resolve()
                    and filename == "LICENSE"
                ):
                    output = f"100644 blob {'e' * 40}{tab}LICENSE{nl}"
                else:
                    raise AssertionError(f"Unexpected git ls-tree: {args}")

                return subprocess.CompletedProcess(
                    args, 0, stdout=output, stderr=""
                )

            if "rev-parse" in args:
                if args[-1] != "HEAD":
                    raise AssertionError(f"Unexpected git rev-parse: {args}")
                commit = (
                    self.whisper_commit
                    if repository == self.source.resolve()
                    else submodule
                )
                return subprocess.CompletedProcess(
                    args, 0, stdout=commit + nl, stderr=""
                )

            if "show" in args:
                object_path = args[-1]
                if object_path.endswith(":CMakeLists.txt"):
                    output = (self.ggml / "CMakeLists.txt").read_bytes()
                elif object_path.endswith(":LICENSE"):
                    output = license_blob
                else:
                    raise AssertionError(f"Unexpected git show: {args}")

                return subprocess.CompletedProcess(
                    args, 0, stdout=output, stderr=b""
                )

            raise AssertionError(f"Unexpected git command: {args}")

        return run

    def mock_git_tracked_tree(
        self,
        *,
        tree=None,
        actual_tree=None,
        include_license=False,
        license_blob=LICENSE_BYTES,
    ):
        tree = tree or ("c" * 40)
        actual_tree = actual_tree or tree

        tab = chr(9)
        nl = chr(10)

        def run(args, **kwargs):
            repository = Path(args[args.index("-C") + 1]).resolve()

            if "ls-tree" in args:
                position = args.index("ls-tree")
                treeish, filename = args[position + 1:position + 3]

                if (
                    repository == self.source.resolve()
                    and treeish == "HEAD"
                    and filename == "ggml"
                ):
                    output = f"040000 tree {tree}{tab}ggml{nl}"
                elif (
                    repository == self.source.resolve()
                    and treeish == "HEAD"
                    and filename == "ggml/CMakeLists.txt"
                ):
                    output = (
                        f"100644 blob {'f' * 40}{tab}"
                        f"ggml/CMakeLists.txt{nl}"
                    )
                elif (
                    repository == self.source.resolve()
                    and treeish == "HEAD"
                    and filename == "ggml/LICENSE"
                    and include_license
                ):
                    output = (
                        f"100644 blob {'e' * 40}{tab}"
                        f"ggml/LICENSE{nl}"
                    )
                elif (
                    repository == self.source.resolve()
                    and treeish == "HEAD"
                    and filename == "ggml/LICENSE"
                ):
                    output = ""
                else:
                    raise AssertionError(
                        f"Unexpected tracked-tree git ls-tree: {args}"
                    )

                return subprocess.CompletedProcess(
                    args, 0, stdout=output, stderr=""
                )

            if "rev-parse" in args:
                target = args[-1]
                if target == "HEAD":
                    value = self.whisper_commit
                elif target == "HEAD:ggml":
                    value = actual_tree
                else:
                    raise AssertionError(
                        f"Unexpected tracked-tree git rev-parse: {args}"
                    )

                return subprocess.CompletedProcess(
                    args, 0, stdout=value + nl, stderr=""
                )

            if "show" in args:
                object_path = args[-1]
                if object_path == "HEAD:ggml/CMakeLists.txt":
                    output = (self.ggml / "CMakeLists.txt").read_bytes()
                elif object_path == "HEAD:ggml/LICENSE" and include_license:
                    output = license_blob
                else:
                    raise AssertionError(
                        f"Unexpected tracked-tree git show: {args}"
                    )

                return subprocess.CompletedProcess(
                    args, 0, stdout=output, stderr=b""
                )

            raise AssertionError(
                f"Unexpected tracked-tree Git command: {args}"
            )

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

    def test_accepts_license_fallback_for_pinned_tracked_tree(self):
        tree = "c" * 40
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git_tracked_tree(tree=tree),
        ):
            license_path, provenance_path, object_id = _resolve_pinned_ggml_license(
                self.repo, self.source
            )
        self.assertEqual(license_path, self.license_path)
        self.assertEqual(provenance_path, self.provenance_path)
        self.assertEqual(object_id, tree)

    def test_rejects_tracked_tree_pin_mismatch(self):
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git_tracked_tree(
                tree="c" * 40, actual_tree="d" * 40
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "tracked tree differs"):
                _resolve_pinned_ggml_license(self.repo, self.source)

    def test_rejects_tracked_tree_license_blob_mismatch(self):
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git_tracked_tree(
                include_license=True, license_blob=b"Different pinned license\\n"
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "exact pinned source LICENSE blob"):
                _resolve_pinned_ggml_license(self.repo, self.source)

    def test_full_collector_copies_fallback_for_pinned_tracked_tree(self):
        with patch(
            "collect_third_party_notices.subprocess.run",
            side_effect=self.mock_git_tracked_tree(),
        ):
            result = _collect_whisper_notices(
                self.repo, self.source, self.destination
            )
        self.assertEqual(
            (self.destination / "whisper.cpp/ggml/LICENSE").read_bytes(),
            LICENSE_BYTES,
        )
        self.assertEqual(
            (self.destination / "whisper.cpp/ggml/LICENSE-SOURCE.txt").read_bytes(),
            self.provenance_path.read_bytes(),
        )
        self.assertEqual(result["source_commit"], self.whisper_commit)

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
