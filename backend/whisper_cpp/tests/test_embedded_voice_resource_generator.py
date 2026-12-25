import hashlib
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONNECT = ROOT / "rdt_connect"
GENERATOR = CONNECT / "scripts/generate-embedded-rdt-voice.py"
VENDOR = CONNECT / "vendor/rdt-voice-embedded-source"
MANIFEST = CONNECT / "src-tauri/resources/rdt_voice_web_manifest.json"


class EmbeddedVoiceResourceGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = GENERATOR.read_text(encoding="utf-8")
        cls.manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))

    def test_pinned_r99_site_matches_all_65_manifest_hashes(self):
        expected = self.manifest["alpha_source_files"]
        self.assertEqual(len(expected), 65)
        source = VENDOR
        actual = {
            path.relative_to(source).as_posix()
            for path in source.rglob("*")
            if path.is_file() and path.name != ".DS_Store"
        }
        self.assertEqual(actual, set(expected))
        for name, digest in expected.items():
            path = source / name
            self.assertEqual(
                hashlib.sha256(path.read_bytes()).hexdigest(),
                digest,
                name,
            )

    def test_windows_checkout_preserves_lf_for_pinned_r99_text_sources(self):
        text_sources = sorted(
            name
            for name in self.manifest["alpha_source_files"]
            if name == "_headers" or Path(name).suffix.lower() in {".html", ".js", ".json"}
        )
        self.assertEqual(len(text_sources), 64)

        vendor_root = VENDOR.relative_to(ROOT).as_posix()
        paths = [
            f"{vendor_root}/{name}"
            for name in self.manifest["alpha_source_files"]
        ]
        result = subprocess.run(
            ["git", "check-attr", "-z", "text", "eol", "--", *paths],
            cwd=ROOT,
            check=True,
            capture_output=True,
        )
        fields = result.stdout.split(b"\0")
        self.assertEqual(fields[-1], b"")
        attributes = {}
        for index in range(0, len(fields) - 1, 3):
            path, attribute, value = (part.decode("utf-8") for part in fields[index:index + 3])
            attributes[(path, attribute)] = value

        for path in paths:
            self.assertEqual(attributes[(path, "text")], "unset", path)
            self.assertEqual(attributes[(path, "eol")], "unspecified", path)

    def test_final_embedded_inventory_excludes_source_metadata_and_backups(self):
        import json
        from pathlib import Path

        repo = Path(__file__).resolve().parents[3]
        manifest_path = (
            repo / "rdt_connect/src-tauri/resources/rdt_voice_web_manifest.json"
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        files = manifest["files"]

        self.assertEqual(manifest["file_count"], 81)
        self.assertEqual(len(files), 81)
        self.assertNotIn(".assetsignore", files)
        self.assertNotIn("index.html.orig", files)
        self.assertNotIn("runtime-assets.manifest.json", files)

        alpha = manifest["alpha_source_files"]
        support = manifest["connect_support_files"]
        self.assertEqual(len(alpha), 65)
        self.assertEqual(len(support), 7)
        self.assertEqual(
            sum(
                name.startswith("locales/") and name.lower().endswith(".json")
                for name in alpha
            ),
            52,
        )

    def test_generator_excludes_only_the_windows_platform_badge(self):
        import importlib.util
        import tempfile
        from pathlib import Path

        repo = Path(__file__).resolve().parents[3]
        generator_path = repo / "rdt_connect/scripts/generate-embedded-rdt-voice.py"
        spec = importlib.util.spec_from_file_location(
            "rdt_connect_resource_generator_test", generator_path
        )
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generator)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "assets"
            destination = Path(temporary) / "embedded-assets"
            badges = root / "badges"
            badges.mkdir(parents=True)

            (root / "logo.png").write_bytes(b"logo-fixture")
            (badges / "windows.svg").write_text("<svg>windows</svg>", encoding="utf-8")
            (badges / "macos.svg").write_text("<svg>macos</svg>", encoding="utf-8")

            generator.copy_repository_assets(root, destination)

            self.assertEqual((destination / "logo.png").read_bytes(), b"logo-fixture")
            self.assertTrue((destination / "badges/macos.svg").is_file())
            self.assertFalse((destination / "badges/windows.svg").exists())
    def test_generator_uses_root_assets_and_pinned_support_map(self):
        self.assertIn('root_assets = repo / "assets"', self.source)
        self.assertIn("connect_support_files", self.source)
        self.assertIn("alpha_source_files", self.source)
        self.assertIn("copy_file_verified", self.source)

    def test_generator_runs_runtime_preparer_and_r99_verifier(self):
        self.assertIn("prepare-offline-runtime.py", self.source)
        self.assertIn("verify-alpha-r99-staging.py", self.source)
        self.assertIn(
            "validate_generated_manifest(expected_manifest, generated_manifest, web)",
            self.source,
        )
        self.assertIn("actual_files != recorded_files", self.source)

        windows = (ROOT / ".github/workflows/windows-port-check.yml").read_text()
        self.assertIn("cat-file", windows)
        self.assertNotIn("git checkout-index --force", windows)
        self.assertIn("records.split(bytes([0]))", windows)
        self.assertIn("record.split(bytes([9]), 1)", windows)

        linux = (ROOT / ".github/workflows/linux-port-check.yml").read_text()
        self.assertLess(
            linux.index("Generate and verify embedded RDT Voice Dev13/R99 resources"),
            linux.index("Compile Linux desktop application"),
        )
        self.assertNotIn("Test shared GGML and backend contracts", linux)

    def test_generator_checks_csp_oom_contract_and_promotes_transactionally(self):
        self.assertIn("check-embedded-rdt-voice.mjs", self.source)
        self.assertIn("prepare-embedded-rdt-voice.mjs", self.source)
        self.assertIn("previous-web", self.source)
        self.assertIn("previous-notices", self.source)
        self.assertIn("os.replace", self.source)

    def test_generator_is_not_tied_to_macos_packager(self):
        self.assertNotIn("prepare-macos-bundle.sh", self.source)
        self.assertNotIn("MLX", self.source)

    def test_platform_contract_workflow_generates_current_dev13_r99_not_r82(self):
        workflow = (ROOT / ".github/workflows/platform-contracts.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "Generate and verify canonical Dev13/R99 resources before saved validation",
            workflow,
        )
        self.assertIn("generate-embedded-rdt-voice.py --repo-root", workflow)
        self.assertNotIn("R82", workflow)

    def test_contract_validation_generates_resources_before_whisper_tests(self):
        script = (ROOT / ".github/scripts/validate-platform-contracts.sh").read_text()
        self.assertLess(
            script.index("generate-embedded-rdt-voice.py"),
            script.index('run_suite "Whisper / hardware / release contracts"'),
        )

    def test_linux_generates_dev13_r99_before_rust_resource_tests(self):
        workflow = (ROOT / ".github/workflows/linux-native-qualification.yml").read_text()
        generator = workflow.index("Generate and verify embedded Dev13/R99 resources before Rust tests")
        rust_tests = workflow.index("Run shared Rust Linux TLS tests")
        package = workflow.index("Build Linux Debian and signed AppImage artifacts")
        self.assertLess(generator, rust_tests)
        self.assertLess(rust_tests, package)
        self.assertEqual(workflow.count("generate-embedded-rdt-voice.py"), 1)
        self.assertNotIn("Prepare OpenCC license notices for Rust tests", workflow)
    def test_generator_prepares_shared_opencc_and_runtime_notices_for_all_platforms(self):
        self.assertIn('repo / "licenses/third-party/opencc-js"', self.source)
        self.assertIn('staged_notices / "opencc-js"', self.source)
        self.assertIn('staged_notices / "rdt-offline-runtime"', self.source)
        self.assertIn('staged_notices / "BUILD-NOTICES.md"', self.source)
        self.assertIn("previous-opencc-notices", self.source)
        self.assertIn("previous-build-notices", self.source)
        linux = (ROOT / ".github/workflows/linux-native-qualification.yml").read_text()
        self.assertNotIn('cp -R licenses/third-party/opencc-js/.', linux)
        self.assertNotIn('cp index.html worker.js pcm-worklet.js models.manifest.json "$WEB/"', linux)
        self.assertNotIn('cp -R locales assets "$WEB/"', linux)
    def test_native_build_workflows_generate_resources_before_packaging(self):
        linux = (ROOT / ".github/workflows/linux-native-qualification.yml").read_text()
        x64 = (ROOT / ".github/workflows/windows-x64-installer.yml").read_text()
        arm64 = (ROOT / ".github/workflows/windows-arm64-installer.yml").read_text()
        self.assertLess(linux.index("generate-embedded-rdt-voice.py"),
                        linux.index("Build Linux Debian and signed AppImage artifacts"))
        self.assertLess(
            x64.index("generate-embedded-rdt-voice.py"),
            x64.index("prepare-windows-bundle.ps1"),
        )
        self.assertLess(
            arm64.index("generate-embedded-rdt-voice.py"),
            arm64.index("prepare-windows-bundle.ps1"),
        )
        self.assertLess(x64.index("generate-embedded-rdt-voice.py"), x64.index("Build frontend"))
        self.assertLess(arm64.index("generate-embedded-rdt-voice.py"), arm64.index("Build frontend"))

    def test_windows_bundle_rechecks_embedded_resources_from_connect_root(self):
        bundle = (CONNECT / "scripts/prepare-windows-bundle.ps1").read_text(
            encoding="utf-8"
        )
        start = bundle.index("$embeddedWeb = Join-Path $ResourceRoot 'rdt_voice_web'")
        end = bundle.index(
            "# Include the complete Windows installation guide",
            start,
        )
        verification = bundle[start:end]
        invocation = (
            "& node (Join-Path $RdtConnectScriptDir "
            "'check-embedded-rdt-voice.mjs')"
        )

        self.assertIn("Push-Location $ProjectDir", verification)
        self.assertIn("try {", verification)
        self.assertIn(invocation, verification)
        self.assertIn("} finally {\n  Pop-Location\n}", verification)
        self.assertLess(
            verification.index("Push-Location"),
            verification.index(invocation),
        )
        self.assertLess(
            verification.index(invocation),
            verification.index("Pop-Location"),
        )

    def test_linux_generates_dev13_r99_before_python_resource_dependent_tests(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[3]
        workflow = (root / ".github/workflows/linux-native-qualification.yml").read_text(
            encoding="utf-8"
        )
        generator = "- name: Generate and verify embedded Dev13/R99 resources before Rust tests"
        regression = "- name: Run Linux server regression suite"

        self.assertEqual(workflow.count(generator), 1, "Dev13/R99 generator step must exist exactly once")
        self.assertEqual(regression.count("- name:"), 1)
        self.assertEqual(workflow.count(regression), 1, "Linux regression step must exist exactly once")
        self.assertLess(
            workflow.index(generator),
            workflow.index(regression),
            "Dev13/R99 resources must be generated before Python tests inspect embedded resources",
        )

    def test_node_syntax_check_uses_utf8_and_bounded_child_process(self):
        preparer = (CONNECT / "scripts/prepare-offline-runtime.py").read_text(
            encoding="utf-8"
        )
        start = preparer.index("def syntax_check(")
        end = preparer.index("\ndef ", start + len("def syntax_check("))
        syntax_check = preparer[start:end]
        self.assertIn(
            'input=path.read_text(encoding="utf-8")',
            syntax_check,
        )
        self.assertEqual(syntax_check.count('encoding="utf-8"'), 2)
        self.assertIn("timeout=60", syntax_check)

    def test_transformed_index_write_preserves_csp_hash_bytes(self):
        preparer = (CONNECT / "scripts/prepare-offline-runtime.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            'index_path.write_bytes(index_html.encode("utf-8"))',
            preparer,
        )
        self.assertNotIn(
            'index_path.write_text(index_html, encoding="utf-8")',
            preparer,
        )



    def test_hash_pinned_offline_runtime_javascript_uses_lf_checkout(self):
        runtime_manifest_path = (
            ROOT / "rdt_connect/vendor/rdt-offline-runtime/runtime-assets-v1/runtime-manifest.json"
        )
        runtime_manifest = json.loads(
            runtime_manifest_path.read_text(encoding="utf-8")
        )
        vendor = ROOT / "rdt_connect/vendor/rdt-offline-runtime"
        targets = [
            (
                vendor / "rdt-easywhisper-compat-sequential-r71.min.js",
                runtime_manifest["compatibility_module_sha256"],
            )
        ]
        for entry in runtime_manifest["runtime_files"]:
            relative = Path(entry["path"])
            if relative.suffix.lower() in (".js", ".mjs"):
                targets.append((
                    vendor / "runtime-assets-v1" / relative,
                    entry["sha256"],
                ))

        self.assertEqual(len(targets), 6)
        for path, expected_sha256 in targets:
            relative = path.relative_to(ROOT).as_posix()
            result = subprocess.run(
                ["git", "check-attr", "text", "eol", "--", relative],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            attributes = {}
            for line in result.stdout.splitlines():
                fields = line.split(": ", 2)
                if len(fields) == 3:
                    attributes[fields[1]] = fields[2]
            self.assertEqual(attributes.get("text"), "set", relative)
            self.assertEqual(attributes.get("eol"), "lf", relative)
            self.assertEqual(
                hashlib.sha256(path.read_bytes()).hexdigest(),
                expected_sha256,
                relative,
            )


if __name__ == "__main__":
    unittest.main()
