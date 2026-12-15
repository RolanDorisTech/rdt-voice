import base64
import hashlib
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "rdt_connect" / "scripts"))
verifier = importlib.import_module("verify_existing_windows_installer")


class ExistingWindowsInstallerVerifierTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.name = "RDT Connect_test_x64-setup.exe"
        self.installer = self.root / self.name
        self.payload = b"immutable installer test payload"
        self.installer.write_bytes(self.payload)
        self.digest = hashlib.sha256(self.payload).hexdigest()
        Path(str(self.installer) + ".sha256").write_text(
            f"{self.digest}  {self.name}\n", encoding="ascii"
        )
        Path(str(self.installer) + ".sig").write_text(
            base64.b64encode(b"untrusted comment: signature\nsignature-data").decode("ascii"),
            encoding="ascii",
        )
        self.config = self.root / "tauri.conf.json"
        public_key = base64.b64encode(
            b"untrusted comment: minisign public key: test\npublic-key-data"
        ).decode("ascii")
        self.config.write_text(
            '{"plugins":{"updater":{"pubkey":"' + public_key + '"}}}',
            encoding="utf-8",
        )

    @patch.object(verifier.subprocess, "run")
    def test_checks_exact_bytes_and_verifies_signature_with_configured_key(self, run):
        result = verifier.verify_artifact(
            self.root, self.name, len(self.payload), self.digest,
            self.config, "minisign",
        )
        self.assertEqual(result, self.installer)
        command = run.call_args.args[0]
        self.assertEqual(command[0:2], ["minisign", "-V"])
        self.assertIn(str(self.installer), command)
        self.assertEqual(command[command.index("-p") + 1].endswith("updater.pub"), True)
        run.assert_called_once_with(command, check=True)

    @patch.object(verifier.subprocess, "run")
    def test_rejects_wrong_installer_size(self, run):
        with self.assertRaisesRegex(ValueError, "byte count"):
            verifier.verify_artifact(
                self.root, self.name, len(self.payload) + 1, self.digest,
                self.config, "minisign",
            )
        run.assert_not_called()

    @patch.object(verifier.subprocess, "run")
    def test_rejects_wrong_installer_digest(self, run):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            verifier.verify_artifact(
                self.root, self.name, len(self.payload), "0" * 64,
                self.config, "minisign",
            )
        run.assert_not_called()

    @patch.object(verifier.subprocess, "run")
    def test_rejects_mismatched_checksum_sidecar(self, run):
        Path(str(self.installer) + ".sha256").write_text(
            ("0" * 64) + "  " + self.name + "\\n", encoding="ascii"
        )
        with self.assertRaisesRegex(ValueError, "sidecar"):
            verifier.verify_artifact(
                self.root, self.name, len(self.payload), self.digest,
                self.config, "minisign",
            )
        run.assert_not_called()

    @patch.object(verifier.subprocess, "run")
    def test_rejects_duplicate_installer_members(self, run):
        duplicate = self.root / "nested" / self.name
        duplicate.parent.mkdir()
        duplicate.write_bytes(self.payload)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            verifier.verify_artifact(
                self.root, self.name, len(self.payload), self.digest,
                self.config, "minisign",
            )
        run.assert_not_called()

    @patch.object(verifier.subprocess, "run")
    def test_rejects_checksum_sidecar_for_wrong_filename(self, run):
        Path(str(self.installer) + ".sha256").write_text(
            f"{self.digest}  another-installer.exe\n", encoding="ascii"
        )
        with self.assertRaisesRegex(ValueError, "filename mismatch"):
            verifier.verify_artifact(
                self.root, self.name, len(self.payload), self.digest,
                self.config, "minisign",
            )
        run.assert_not_called()

    @patch.object(verifier.subprocess, "run")
    def test_rejects_invalid_signature_encoding(self, run):
        Path(str(self.installer) + ".sig").write_text("not-base64!", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "base64"):
            verifier.verify_artifact(
                self.root, self.name, len(self.payload), self.digest,
                self.config, "minisign",
            )
        run.assert_not_called()


class ExistingWindowsInstallerWorkflowContractTests(unittest.TestCase):
    def test_workflow_uses_only_allowlisted_existing_artifacts(self):
        workflow = (
            ROOT / ".github/workflows/windows-existing-installer-qualification.yml"
        ).read_text(encoding="utf-8")
        for required in (
            "16839373339", "49450184866", "16838094849", "49450190094",
            "727f6a098487fa15f032a1d5cc17a6549c53c374c044478475925454f08ee73d",
            "3c404a9e88963be3e4493f1a6d9c5e4b2cee35f44b8dc23f73e378a44399cbb9",
            "minisign", "needs: verify-original-installers",
            "runs-on: windows-2022", "runs-on: windows-11-arm",
            "qualify-windows-installed-package.ps1",
            "actions/download-artifact@v8.0.2",
            "actions/upload-artifact@v7.0.2", "retention-days: 7",
        ):
            self.assertIn(required, workflow)

    def test_producer_and_artifact_metadata_are_pinned_before_native_jobs(self):
        workflow = (
            ROOT / ".github/workflows/windows-existing-installer-qualification.yml"
        ).read_text(encoding="utf-8")

        provenance_start = workflow.index(
            "      - name: Verify original artifact provenance"
        )
        provenance_end = workflow.index(
            "      - name: Install Minisign verifier",
            provenance_start,
        )
        provenance = workflow[provenance_start:provenance_end]

        def run_check(run_id, field, expected):
            return (
                'test "$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/'
                + run_id
                + '" --jq '
                + "'" + "." + field + "'"
                + ')" = "' + expected + '"'
            )

        def artifact_check(artifact_id, field, expected):
            return (
                'test "$(gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/'
                + artifact_id
                + '" --jq '
                + "'" + "." + field + "'"
                + ')" = "' + expected + '"'
            )

        assert "SOURCE_SHA: f39e78e4251c81b289310e475c955f8c105958ad" in provenance

        producer_runs = (
            (
                "49450184866",
                {
                    "head_sha": "$SOURCE_SHA",
                    "head_branch": "codex/r99-lf-linux-component-cache-20261211",
                    "path": ".github/workflows/windows-x64-installer.yml",
                    "event": "workflow_dispatch",
                    "run_attempt": "1",
                    "status": "completed",
                    "conclusion": "failure",
                },
            ),
            (
                "49450190094",
                {
                    "head_sha": "$SOURCE_SHA",
                    "head_branch": "codex/r99-lf-linux-component-cache-20261211",
                    "path": ".github/workflows/windows-arm64-installer.yml",
                    "event": "workflow_dispatch",
                    "run_attempt": "1",
                    "status": "completed",
                    "conclusion": "failure",
                },
            ),
        )

        for run_id, fields in producer_runs:
            for field, expected in fields.items():
                assert run_check(run_id, field, expected) in provenance

        artifacts = (
            (
                "16839373339",
                {
                    "workflow_run.id": "49450184866",
                    "name": "windows-x64-failure-diagnostics-49450184866",
                    "size_in_bytes": "722771308",
                    "expired": "false",
                },
            ),
            (
                "16838094849",
                {
                    "workflow_run.id": "49450190094",
                    "name": "windows-arm64-failure-diagnostics-49450190094",
                    "size_in_bytes": "556083806",
                    "expired": "false",
                },
            ),
        )

        for artifact_id, fields in artifacts:
            for field, expected in fields.items():
                assert artifact_check(artifact_id, field, expected) in provenance

        x64_download = workflow.index(
            "- name: Download original Windows x64 installer artifact"
        )
        arm64_download = workflow.index(
            "- name: Download original Windows ARM64 installer artifact"
        )
        x64_job = workflow.index("  qualify-windows-x64:")
        arm64_job = workflow.index("  qualify-windows-arm64:")
        assert provenance_start < x64_download < arm64_download < x64_job < arm64_job
        assert "needs: verify-original-installers" in workflow

    def test_native_jobs_parse_powershell_qualifier_before_download_or_install(self):
        workflow = (
            ROOT / ".github/workflows/windows-existing-installer-qualification.yml"
        ).read_text(encoding="utf-8")

        cases = (
            (
                "qualify-windows-x64",
                "  qualify-windows-arm64:",
                "Download exact existing x64 installer artifact",
                "Install, launch, infer, and uninstall existing x64 installer",
            ),
            (
                "qualify-windows-arm64",
                None,
                "Download exact existing ARM64 installer artifact",
                "Install, launch, infer, and uninstall existing ARM64 installer",
            ),
        )

        for job_id, next_job, download_name, install_name in cases:
            start = workflow.index("  " + job_id + ":")
            end = workflow.index(next_job, start) if next_job else len(workflow)
            block = workflow[start:end]

            checkout_name = "      - name: Check out patched qualification source"
            parser_name = "      - name: Parse installed qualification script before installation"
            download_marker = "      - name: " + download_name
            install_marker = "      - name: " + install_name

            checkout_at = block.index(checkout_name)
            parser_at = block.index(parser_name)
            download_at = block.index(download_marker)
            install_at = block.index(install_marker)

            assert checkout_at < parser_at < download_at < install_at

            parser_end = block.find("      - name:", parser_at + len(parser_name))
            parser_block = block[parser_at:parser_end] if parser_end >= 0 else block[parser_at:]

            assert "shell: pwsh" in parser_block
            assert "Parser]::ParseFile(" in parser_block
            assert "$parseErrors.Count -gt 0" in parser_block
            assert "QUALIFIER_POWERSHELL_PARSE_FAILED" in parser_block

    def test_qualification_workflow_contains_no_build_or_release_path(self):
        workflow = (
            ROOT / ".github/workflows/windows-existing-installer-qualification.yml"
        ).read_text(encoding="utf-8").lower()
        for forbidden in (
            "tauri build", "cargo build", "cmake --build",
            "npm run build", "build-windows", "build-backend",
            "create-release", "publish-release", "updater-feed",
        ):
            self.assertNotIn(forbidden, workflow)


if __name__ == "__main__":
    unittest.main()
