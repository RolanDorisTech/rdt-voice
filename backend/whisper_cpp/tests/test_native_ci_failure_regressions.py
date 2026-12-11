from __future__ import annotations

import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[3]


class NativeCiFailureRegressionTests(unittest.TestCase):
    def test_first_start_initializer_defaults_new_confirmation_fields(self):
        source = (ROOT / "rdt_connect/src-tauri/src/main.rs").read_text(encoding="utf-8")
        self.assertIn(
            "#[derive(Default)]\nstruct FirstStartControl {",
            source,
        )

        struct_body = source.split("struct FirstStartControl {", 1)[1].split("}", 1)[0]
        for field in (
            "confirmation_accepted",
            "confirmation_model",
            "confirmation_pending",
        ):
            self.assertIn(field, struct_body)

        initializer = source.split("*control = FirstStartControl {", 1)[1].split("};", 1)[0]
        self.assertIn("..FirstStartControl::default(),", initializer)

    def test_backend_configuration_omits_none_and_preserves_false_and_empty(self):
        path = ROOT / "rdt_connect/scripts/native_backend_bundle_environment.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        helper_nodes = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_omit_none_fields"
        ]
        self.assertEqual(len(helper_nodes), 1)
        helper_module = ast.Module(body=helper_nodes, type_ignores=[])
        helper_namespace = {}
        exec(
            compile(ast.fix_missing_locations(helper_module), str(path), "exec"),
            helper_namespace,
        )
        omit_none = helper_namespace["_omit_none_fields"]

        self.assertEqual(
            omit_none({
                "ffmpeg_external_tree": None,
                "cuda_runtime_tree": None,
                "prebuilt_cuda_worker": None,
                "vulkan_required": True,
                "cpu_fallback": False,
                "cuda_architectures": "",
            }),
            {
                "vulkan_required": True,
                "cpu_fallback": False,
                "cuda_architectures": "",
            },
        )

        source = path.read_text(encoding="utf-8")
        self.assertIn("configuration = _omit_none_fields(configuration)", source)

        validator = (
            ROOT / "rdt_connect/scripts/native_backend_bundle_artifact.py"
        ).read_text(encoding="utf-8")
        self.assertIn("backend configuration contract contains an invalid field", validator)
        self.assertIn("(str, int, bool, list, dict)", validator)

    def test_arm64_nvcc_path_and_ccbin_use_identical_normalized_compiler(self):
        source = (
            ROOT / ".github/scripts/build-windows-arm64-cuda-worker.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn("GetShortPathName", source)
        self.assertIn("$remainingPathEntries = [System.Collections.Generic.List[string]]::new()", source)
        self.assertIn("Get-RdtShortPath $candidateFullPath", source)
        self.assertIn("if ($candidateShortPath -ieq $clDirectory)", source)
        self.assertIn('$env:PATH = "$clDirectory;', source)
        self.assertIn("$pathCompilerOutput = @(& where.exe cl.exe)", source)
        self.assertIn("if ($pathCompilerShortPath -ine $clShortPath.TrimEnd", source)
        self.assertIn("-ine $clShortPath.TrimEnd", source)
        self.assertIn('$clPath = $clShortPath.Replace', source)
        self.assertIn('"-DCMAKE_CUDA_HOST_COMPILER:FILEPATH=$clPath"', source)
        self.assertIn("-DCMAKE_CUDA_FLAGS:STRING=--use-local-env", source)


if __name__ == "__main__":
    unittest.main()
