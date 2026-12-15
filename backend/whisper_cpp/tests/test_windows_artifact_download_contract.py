from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[3]

CASES = (
    {
        "workflow": ".github/workflows/windows-x64-installer.yml",
        "download_name": "Download reusable Windows x64 backend bundle",
        "download_id": "backend-bundle-download",
        "extract_id": "extract-x64-backend-bundle-artifact",
        "extract_name": "Extract digest-verified Windows x64 backend bundle archive",
        "destination": "rdt-backend-bundle/candidate",
        "raw": "rdt-backend-bundle/candidate-raw",
        "fallback": True,
        "validator": "Verify and stage reusable Windows x64 backend bundle",
    },
    {
        "workflow": ".github/workflows/windows-arm64-installer.yml",
        "download_name": "Download candidate ARM64 CUDA worker artifact",
        "download_id": "download-cuda-worker",
        "extract_id": "extract-arm64-cuda-candidate-artifact",
        "extract_name": "Extract digest-verified ARM64 CUDA candidate archive",
        "destination": "rdt-windows-arm64-cuda-candidate",
        "raw": "rdt-windows-arm64-cuda-candidate-raw",
        "fallback": True,
        "validator": "Verify candidate ARM64 CUDA worker against exact inputs",
    },
    {
        "workflow": ".github/workflows/windows-arm64-installer.yml",
        "download_name": "Download verified ARM64 CUDA worker artifact",
        "download_id": "download-prebuilt-arm64-cuda",
        "extract_id": "extract-arm64-prebuilt-cuda-artifact",
        "extract_name": "Extract digest-verified prebuilt ARM64 CUDA worker archive",
        "destination": "rdt-prebuilt-arm64-cuda",
        "raw": "rdt-prebuilt-arm64-cuda-raw",
        "fallback": False,
        "validator": "Validate downloaded ARM64 CUDA worker artifact",
    },
    {
        "workflow": ".github/workflows/windows-arm64-installer.yml",
        "download_name": "Download reusable Windows ARM64 backend bundle",
        "download_id": "backend-bundle-download",
        "extract_id": "extract-arm64-backend-bundle-artifact",
        "extract_name": "Extract digest-verified Windows ARM64 backend bundle archive",
        "destination": "rdt-backend-bundle/candidate",
        "raw": "rdt-backend-bundle/candidate-raw",
        "fallback": True,
        "validator": "Verify and stage reusable Windows ARM64 backend bundle",
    },
)


def steps_for(document, step_name):
    matches = []
    for job in document.get("jobs", {}).values():
        steps = job.get("steps", [])
        for index, step in enumerate(steps):
            if step.get("name") == step_name:
                matches.append((steps, index, step))
    if len(matches) != 1:
        raise AssertionError(
            f"Expected one step named {step_name!r}; found {len(matches)}"
        )
    return matches[0]


class WindowsArtifactDownloadContractTests(unittest.TestCase):
    def test_all_four_downloads_use_raw_archives_with_fatal_digest_mismatch(self):
        documents = {}
        for case in CASES:
            workflow = case["workflow"]
            if workflow not in documents:
                documents[workflow] = yaml.safe_load(
                    (ROOT / workflow).read_text(encoding="utf-8")
                )

            _, _, download = steps_for(
                documents[workflow], case["download_name"]
            )
            with self.subTest(download=case["download_name"]):
                self.assertEqual(
                    "actions/download-artifact@v8.0.2",
                    download.get("uses"),
                )
                self.assertEqual(case["download_id"], download.get("id"))
                inputs = download.get("with", {})
                self.assertIs(inputs.get("skip-decompress"), True)
                self.assertEqual("error", inputs.get("digest-mismatch"))
                self.assertTrue(inputs.get("path", "").endswith(case["raw"]))
                self.assertEqual(
                    case["fallback"],
                    download.get("continue-on-error") is True,
                )

    def test_each_download_is_followed_by_its_digest_gated_extraction(self):
        documents = {}
        for case in CASES:
            workflow = case["workflow"]
            if workflow not in documents:
                documents[workflow] = yaml.safe_load(
                    (ROOT / workflow).read_text(encoding="utf-8")
                )

            download_steps, download_index, download = steps_for(
                documents[workflow], case["download_name"]
            )
            with self.subTest(download=case["download_name"]):
                self.assertEqual(case["download_id"], download.get("id"))
                extract = download_steps[download_index + 1]
                self.assertEqual(case["extract_name"], extract.get("name"))
                self.assertEqual(case["extract_id"], extract.get("id"))
                self.assertEqual("pwsh", extract.get("shell"))
                self.assertIn(
                    f"steps.{case['download_id']}.outcome == 'success'",
                    str(extract.get("if", "")),
                )
                self.assertEqual(
                    case["fallback"],
                    extract.get("continue-on-error") is True,
                )
                self.assertIn(
                    ".github/scripts/extract-verified-actions-artifact.ps1",
                    extract.get("run", ""),
                )
                self.assertIn(case["raw"], extract.get("run", ""))
                self.assertIn(case["destination"], extract.get("run", ""))

    def test_existing_binary_and_bundle_validators_follow_extraction(self):
        documents = {}
        for case in CASES:
            workflow = case["workflow"]
            if workflow not in documents:
                documents[workflow] = yaml.safe_load(
                    (ROOT / workflow).read_text(encoding="utf-8")
                )

            steps, extract_index, _ = steps_for(
                documents[workflow], case["extract_name"]
            )
            _, validator_index, validator = steps_for(
                documents[workflow], case["validator"]
            )
            with self.subTest(download=case["download_name"]):
                self.assertGreater(validator_index, extract_index)
                if case["download_id"] in (
                    "download-cuda-worker",
                    "backend-bundle-download",
                ):
                    self.assertIn(
                        f"steps.{case['extract_id']}.outcome == 'success'",
                        str(validator.get("if", "")),
                    )
                else:
                    self.assertIn(
                        "rdt_whisper_worker_cuda.exe",
                        validator.get("run", ""),
                    )
                    self.assertIn(
                        "rdt_whisper_worker_cuda.manifest.json",
                        validator.get("run", ""),
                    )

    def test_shared_extractor_uses_bounded_streaming_and_never_expand_archive(self):
        helper = (
            ROOT / ".github/scripts/extract-verified-actions-artifact.ps1"
        ).read_text(encoding="utf-8")
        for marker in (
            "ZipFile]::OpenRead",
            "Unsafe ZIP entry path",
            "Duplicate or case-colliding ZIP entry",
            "Symbolic links are not accepted",
            "Reparse-point ZIP entries are not accepted",
            "MaximumExpandedBytes",
            "MaximumEntries",
            "MaximumPathDepth",
            "$archiveEntry.Open()",
            "FileMode]::CreateNew",
            "ARTIFACT_EXTRACTION_PARTIAL_EVIDENCE",
            "OUTER_GITHUB_ARTIFACT_RAW_FILE=preserved",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, helper)

        self.assertNotIn("Expand-Archive", helper)
        self.assertLess(
            helper.index("OpenRead"),
            helper.index("$archiveEntry.Open()"),
        )
        self.assertLess(
            helper.index("$archiveEntry.Open()"),
            helper.index("OUTER_GITHUB_ARTIFACT_RAW_FILE=preserved"),
        )

    def test_adversarial_powershell_tests_are_wired_before_every_download_job(self):
        test_script = (
            ROOT / ".github/scripts/test-extract-verified-actions-artifact.ps1"
        ).read_text(encoding="utf-8")
        for marker in (
            "path-traversal",
            "case-collision",
            "symlink",
            "expanded-size-limit",
            "entry-count-limit",
            "existing-destination",
            "ARTIFACT_EXTRACTOR_ADVERSARIAL_TESTS=PASSED",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, test_script)

        for workflow in (
            ".github/workflows/windows-x64-installer.yml",
            ".github/workflows/windows-arm64-installer.yml",
        ):
            document = yaml.safe_load(
                (ROOT / workflow).read_text(encoding="utf-8")
            )
            for job_name, job in document.get("jobs", {}).items():
                steps = job.get("steps", [])
                downloads = [
                    index for index, step in enumerate(steps)
                    if "actions/download-artifact@" in step.get("uses", "")
                ]
                if not downloads:
                    continue

                tests = [
                    index for index, step in enumerate(steps)
                    if step.get("name") == "Test bounded artifact ZIP extraction"
                ]
                with self.subTest(workflow=workflow, job=job_name):
                    self.assertEqual(1, len(tests))
                    self.assertEqual("pwsh", steps[tests[0]].get("shell"))
                    self.assertIn(
                        "test-extract-verified-actions-artifact.ps1",
                        steps[tests[0]].get("run", ""),
                    )
                    self.assertLess(tests[0], min(downloads))


if __name__ == "__main__":
    unittest.main()


def test_extractor_braces_variable_before_colon():
    from pathlib import Path

    source = Path(
        ".github/scripts/extract-verified-actions-artifact.ps1"
    ).read_text(encoding="utf-8")

    assert "${MaximumPathDepth}:" in source
    assert "$MaximumPathDepth:" not in source


def test_extractor_uses_plain_script_parameters_with_explicit_bounds():
    from pathlib import Path

    helper = (
        Path(__file__).resolve().parents[3]
        / ".github/scripts/extract-verified-actions-artifact.ps1"
    )
    source = helper.read_text(encoding="utf-8")
    parameter_block = source.split("param(", 1)[1].split("\n)", 1)[0]

    assert "[CmdletBinding(" not in source
    assert "[Parameter(" not in parameter_block
    for declaration in (
        "[string]$ArchiveDirectory",
        "[string]$DestinationDirectory",
        "[int]$MaximumEntries = 100000",
        "[int]$MaximumPathDepth = 64",
        "[long]$MaximumExpandedBytes = 8589934592",
    ):
        assert declaration in parameter_block

    for validation in (
        "ArchiveDirectory is required.",
        "DestinationDirectory is required.",
        "MaximumEntries must be between 1 and 1000000.",
        "MaximumPathDepth must be between 1 and 256.",
        "MaximumExpandedBytes must be between 1 and 1099511627776.",
    ):
        assert validation in source


def test_extractor_uses_dotnet_parent_path_resolution():
    from pathlib import Path

    helper = (
        Path(__file__).resolve().parents[3]
        / ".github/scripts/extract-verified-actions-artifact.ps1"
    )
    source = helper.read_text(encoding="utf-8")

    assert (
        "$destinationParent = "
        "[System.IO.Path]::GetDirectoryName($destinationRoot)"
    ) in source
    assert "Split-Path -LiteralPath" not in source
    assert (
        "$checkPath = [System.IO.Path]::GetDirectoryName($checkPath)"
    ) in source
    assert (
        "$targetParent = [System.IO.Path]::GetDirectoryName($target)"
    ) in source
