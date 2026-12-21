#!/usr/bin/env python3
"""Regression tests for deterministic macOS backend resource provenance."""

from pathlib import Path
import pathlib
import json
import os
import hashlib
import stat
import subprocess
import sys
import tempfile
import unittest

HELPER = Path(__file__).with_name("verify-macos-backend-provenance.py")


class BackendProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rdt-provenance-test-")
        self.root = Path(self.temp.name)
        self.source = self.root / "backend-source.py"
        self.patcher = self.root / "patcher.py"
        self.staged = self.root / "staged-server.py"
        self.resource = self.root / "rdt_voice_backend"
        self.resource.mkdir()
        self.source.write_text("print('Connect Apple backend')\n", encoding="utf-8")
        self.patcher.write_text(
            "import shutil, sys\nshutil.copyfile(sys.argv[1], sys.argv[2])\n",
            encoding="utf-8",
        )
        self.staged.write_bytes(self.source.read_bytes())
        executable = self.resource / "rdt_voice_backend"
        executable.write_bytes(b"fixture frozen backend executable")
        executable.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def run_tool(self, action, expected=0, build_id="1D48"):
        command = [
            sys.executable, str(HELPER), action,
            "--resource-dir", str(self.resource),
            "--source", str(self.source),
            "--patcher", str(self.patcher),
        ]
        if action == "create":
            command.extend(["--staged", str(self.staged)])
        env = os.environ.copy()
        env["RDT_BUILD_ID"] = build_id
        result = subprocess.run(
            command, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env=env,
        )
        self.assertEqual(
            result.returncode, expected,
            f"Unexpected provenance exit status:\n{result.stdout}",
        )
        return result.stdout

    def create_manifest(self):
        self.run_tool("create")
        self.assertTrue((self.resource / "rdt_connect_backend_provenance.json").is_file())

    def test_create_and_verify_matching_backend(self):
        self.create_manifest()
        output = self.run_tool("verify")
        self.assertIn("PASS: backend provenance verified.", output)

    def test_stale_source_is_rejected(self):
        self.create_manifest()
        self.source.write_text("print('changed source')\n", encoding="utf-8")
        self.run_tool("verify", expected=1)

    def test_changed_frozen_executable_is_rejected(self):
        self.create_manifest()
        executable = self.resource / "rdt_voice_backend"
        executable.write_bytes(b"mutated executable")
        self.run_tool("verify", expected=1)

    def test_unexpected_resource_file_is_rejected(self):
        self.create_manifest()
        (self.resource / "unexpected-runtime-file").write_bytes(b"unexpected")
        self.run_tool("verify", expected=1)

    def test_changed_staged_transformation_is_rejected(self):
        self.staged.write_text("print('wrong staged source')\n", encoding="utf-8")
        self.run_tool("create", expected=1)
        self.assertFalse((self.resource / "rdt_connect_backend_provenance.json").exists())

    def test_different_build_identity_is_rejected(self):
        self.create_manifest()
        self.run_tool("verify", expected=1, build_id="1D49")


    def test_rebind_updates_only_build_identity_after_integrity_validation(self):
        self.create_manifest()
        manifest = self.resource / "rdt_connect_backend_provenance.json"
        before = json.loads(manifest.read_text(encoding="utf-8"))

        output = self.run_tool("rebind", build_id="1D49")
        after = json.loads(manifest.read_text(encoding="utf-8"))

        self.assertEqual(after["build_id"], "1D49")
        self.assertEqual(
            {key: value for key, value in before.items() if key != "build_id"},
            {key: value for key, value in after.items() if key != "build_id"},
        )
        self.assertIn("PASS: backend provenance verified.", output)
        self.run_tool("verify", build_id="1D49")

    def test_rebind_normalizes_volatile_finder_metadata(self):
        self.create_manifest()
        manifest = self.resource / "rdt_connect_backend_provenance.json"
        finder_file = self.resource / ".DS_Store"
        old_bytes = b"original Finder metadata"
        finder_file.write_bytes(old_bytes)

        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["resource_files"].append({
            "path": ".DS_Store",
            "type": "file",
            "bytes": len(old_bytes),
            "sha256": hashlib.sha256(old_bytes).hexdigest(),
            "mode": stat.S_IMODE(finder_file.stat().st_mode),
        })
        data["resource_files"].sort(key=lambda item: item["path"])
        manifest.write_text(
            json.dumps(data, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        finder_file.write_bytes(b"Finder rewrote its metadata")

        output = self.run_tool("rebind", build_id="1D49")
        normalized = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(normalized["build_id"], "1D49")
        self.assertFalse(any(
            item.get("path", "").rsplit("/", 1)[-1] == ".DS_Store"
            for item in normalized["resource_files"]
        ))
        self.assertIn("PASS: backend provenance verified.", output)
        self.run_tool("verify", build_id="1D49")

    def test_rebind_rejects_changed_runtime_file_without_rewriting_manifest(self):
        runtime_file = self.resource / "runtime-worker.dat"
        runtime_file.write_bytes(b"original runtime bytes")
        self.create_manifest()
        manifest = self.resource / "rdt_connect_backend_provenance.json"
        original_manifest = manifest.read_bytes()
        runtime_file.write_bytes(b"changed runtime bytes")

        self.run_tool("rebind", expected=1, build_id="1D49")
        self.assertEqual(manifest.read_bytes(), original_manifest)


    def test_rebind_refuses_tampered_resources_without_rewriting_manifest(self):
        self.create_manifest()
        manifest = self.resource / "rdt_connect_backend_provenance.json"
        original_manifest = manifest.read_bytes()
        executable = self.resource / "rdt_voice_backend"
        executable.write_bytes(b"tampered executable")

        self.run_tool("rebind", expected=1, build_id="1D49")
        self.assertEqual(manifest.read_bytes(), original_manifest)



if __name__ == "__main__":
    unittest.main(verbosity=2)
