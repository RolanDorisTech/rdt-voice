import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rdt_connect/scripts/test_model_localization_build.py"

SPEC = importlib.util.spec_from_file_location(
    "model_localization_build", SCRIPT
)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Could not load compiled localization verifier.")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class CompiledModelLocalizationBuildTests(unittest.TestCase):
    def _fixture(self, root: Path) -> None:
        source = root / "rdt_connect/src/main.ts"
        source.parent.mkdir(parents=True)
        source.write_text(
            'function modelNameLocaleKey(model: string): string | null {\n'
            '  switch (model) {\n'
            '    case "tiny": return "msg.whisper_tiny.test";\n'
            '    case "base": return "msg.whisper_base.test";\n'
            '    default: return null;\n'
            '  }\n'
            '}\n',
            encoding="utf-8",
        )

        locales = root / "rdt_connect/src/locales"
        locales.mkdir(parents=True)
        catalogs = {
            "en": {
                "msg.whisper_tiny.test": "Tiny",
                "msg.whisper_base.test": "Base",
            },
            "fr": {
                "msg.whisper_tiny.test": "Minuscule",
                "msg.whisper_base.test": "Base française",
            },
        }
        for code, messages in catalogs.items():
            (locales / f"{code}.json").write_text(
                json.dumps({"messages": messages}, ensure_ascii=False),
                encoding="utf-8",
            )

        assets = root / "rdt_connect/dist/assets"
        assets.mkdir(parents=True)
        (assets / "index-TEST.js").write_text(
            'export default {"msg.whisper_tiny.test":"Tiny",'
            '"msg.whisper_base.test":"Base"};',
            encoding="utf-8",
        )
        (assets / "fr-TEST.js").write_text(
            'export default {"msg.whisper_tiny.test":"Minuscule",'
            '"msg.whisper_base.test":"Base française"};',
            encoding="utf-8",
        )

    def test_extracts_all_five_model_name_keys_from_frontend_source(self):
        source = (
            ROOT / "rdt_connect/src/main.ts"
        ).read_text(encoding="utf-8")
        keys = MODULE.extract_model_name_keys(source)
        self.assertEqual(len(keys), 5)
        self.assertEqual(len(keys), len(set(keys)))

    def test_checks_each_translation_in_its_compiled_locale_asset(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._fixture(root)
            result = MODULE.verify_compiled_model_names(
                root, expected_locale_count=2
            )
            self.assertEqual(result["locale_count"], 2)
            self.assertEqual(result["model_name_key_count"], 2)
            self.assertEqual(result["compiled_mapping_count"], 4)

    def test_missing_compiled_model_name_fails_the_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._fixture(root)
            chunk = root / "rdt_connect/dist/assets/fr-TEST.js"
            chunk.write_text(
                'export default {"msg.whisper_tiny.test":"Minuscule"};',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                MODULE.VerificationError,
                "fr: compiled asset lacks model-name mapping "
                "msg.whisper_base.test",
            ):
                MODULE.verify_compiled_model_names(
                    root, expected_locale_count=2
                )

    def test_missing_lazy_locale_chunk_fails_the_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._fixture(root)
            (root / "rdt_connect/dist/assets/fr-TEST.js").unlink()
            with self.assertRaisesRegex(
                MODULE.VerificationError,
                "fr: compiled lazy-loaded locale chunk is missing",
            ):
                MODULE.verify_compiled_model_names(
                    root, expected_locale_count=2
                )

    def test_all_three_workflows_run_verifier_after_frontend_build(self):
        workflows = (
            (
                ".github/workflows/windows-arm64-installer.yml",
                "Build frontend",
                "npm run build",
            ),
            (
                ".github/workflows/windows-x64-installer.yml",
                "Build frontend",
                "npm run build",
            ),
            (
                ".github/workflows/linux-native-qualification.yml",
                "Build Linux Debian and signed AppImage artifacts (no publish)",
                "npx --no-install tauri build",
            ),
        )
        relative = "rdt_connect/scripts/test_model_localization_build.py"
        self.assertTrue((ROOT / relative).is_file())

        for workflow_path, build_step_name, build_command in workflows:
            with self.subTest(workflow=workflow_path):
                workflow = (ROOT / workflow_path).read_text(
                    encoding="utf-8"
                )
                lines = workflow.splitlines()
                build_index = next(
                    (
                        index for index, line in enumerate(lines)
                        if line.strip() == f"- name: {build_step_name}"
                    ),
                    None,
                )
                verifier_index = next(
                    (
                        index for index, line in enumerate(lines)
                        if relative in line
                    ),
                    None,
                )

                self.assertIsNotNone(build_index, "build step is missing")
                self.assertIsNotNone(
                    verifier_index, "compiled localization verifier is missing"
                )
                self.assertEqual(workflow.count(relative), 1)
                self.assertGreater(verifier_index, build_index)

                build_step = "\n".join(lines[build_index:verifier_index])
                self.assertIn(build_command, build_step)
                self.assertIn("VITE_RDT_LAZY_LOCALES", build_step)
                self.assertIn('"true"', build_step)

                verify_line = lines[verifier_index].strip()
                self.assertIn(
                    verify_line,
                    (
                        f"run: python {relative}",
                        f"run: python3 {relative}",
                    ),
                )

        tauri_config = json.loads(
            (
                ROOT / "rdt_connect/src-tauri/tauri.conf.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(
            tauri_config.get("build", {}).get("beforeBuildCommand"),
            "npm run build",
            "Linux Tauri packaging must invoke the frontend build.",
        )


if __name__ == "__main__":
    unittest.main()
