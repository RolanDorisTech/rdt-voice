from __future__ import annotations

import argparse
import ast
import importlib.util
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

import yaml


ROOT = Path(__file__).resolve().parents[3]
CHECKPOINT_SCRIPT = ROOT / "rdt_connect/scripts/native_build_tree_checkpoint.py"
WORKER_SCRIPT = ROOT / ".github/scripts/prepare-linux-worker-component.sh"
WORKFLOW = ROOT / ".github/workflows/linux-native-qualification.yml"


def load_checkpoint_module():
    name = "rdt_linux_checkpoint_identity_fail_closed_test"
    spec = importlib.util.spec_from_file_location(name, CHECKPOINT_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load Linux checkpoint helper.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class LinuxCheckpointIdentityFailClosedTests(unittest.TestCase):
    def test_key_identity_error_returns_nonzero(self):
        module = load_checkpoint_module()

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "github-output"
            with mock.patch.object(
                module,
                "_derive",
                side_effect=RuntimeError("synthetic checkpoint identity failure"),
            ):
                result = module.command_key(
                    argparse.Namespace(
                        output=str(output),
                        worker_cache_dir=Path(temporary) / "worker-cache",
                    )
                )

            self.assertEqual(result, 2)
            self.assertIn('enabled=false', output.read_text(encoding="utf-8"))

    def test_verify_identity_error_returns_nonzero(self):
        module = load_checkpoint_module()

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "github-output"
            with mock.patch.object(
                module,
                "_derive",
                side_effect=RuntimeError("synthetic verifier identity failure"),
            ):
                result = module.command_verify(
                    argparse.Namespace(output=str(output))
                )

            self.assertEqual(result, 2)
            self.assertIn("verified=false", output.read_text(encoding="utf-8"))

    def test_normal_missing_checkpoint_remains_a_successful_cache_miss(self):
        module = load_checkpoint_module()

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "github-output"
            build_dir = Path(temporary) / "build"
            checkpoint_dir = Path(temporary) / "checkpoint"
            identity = {"architecture": "x64", "component": "cpu"}
            derived = ({}, identity, [], build_dir, checkpoint_dir)

            with (
                mock.patch.object(module, "_derive", return_value=derived),
                mock.patch.object(
                    module,
                    "verify_checkpoint",
                    return_value=(False, "no checkpoint exists yet"),
                ),
            ):
                result = module.command_verify(
                    argparse.Namespace(output=str(output))
                )

            self.assertEqual(result, 0)
            self.assertIn("verified=false", output.read_text(encoding="utf-8"))

    def test_stamp_identity_error_returns_nonzero(self):
        module = load_checkpoint_module()

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "github-output"
            with mock.patch.object(
                module,
                "_derive",
                side_effect=RuntimeError("synthetic stamp identity failure"),
            ):
                result = module.command_stamp(
                    argparse.Namespace(output=str(output))
                )

            self.assertEqual(result, 2)
            self.assertIn("saved=false", output.read_text(encoding="utf-8"))

    def test_unsuccessful_stamp_is_not_reported_as_success(self):
        module = load_checkpoint_module()

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "github-output"
            build_dir = Path(temporary) / "build"
            checkpoint_dir = Path(temporary) / "checkpoint"
            identity = {"architecture": "x64", "component": "cpu"}
            derived = ({}, identity, [], build_dir, checkpoint_dir)

            with (
                mock.patch.object(module, "_derive", return_value=derived),
                mock.patch.object(
                    module,
                    "stamp_checkpoint",
                    return_value=(False, "no valid generated build state"),
                ),
            ):
                result = module.command_stamp(
                    argparse.Namespace(output=str(output))
                )

            self.assertEqual(result, 2)
            self.assertIn("saved=false", output.read_text(encoding="utf-8"))

    def test_worker_cache_hit_is_checked_before_checkpoint_build_gate(self):
        source = WORKER_SCRIPT.read_text(encoding="utf-8")

        cache_hit = source.index('if [[ "$cache_hit" == true ]]; then')
        cache_miss = source.index(
            'echo "LINUX_WORKER_COMPONENT_CACHE_MISS=$COMPONENT"'
        )
        key_gate = source.index("RDT_LINUX_BUILD_TREE_KEY_OUTCOME")
        enabled_gate = source.index("RDT_LINUX_BUILD_TREE_ENABLED")
        verify_gate = source.index("RDT_LINUX_BUILD_TREE_VERIFY_OUTCOME")
        cache_delete = source.index('rm -rf -- "$CACHE_DIR"', cache_miss)

        self.assertLess(cache_hit, cache_miss)
        self.assertLess(cache_miss, key_gate)
        self.assertLess(key_gate, enabled_gate)
        self.assertLess(enabled_gate, verify_gate)
        self.assertLess(verify_gate, cache_delete)

        self.assertIn('!= "success"', source[key_gate:])
        self.assertIn('!= "true"', source[enabled_gate:])
        self.assertIn('!= "success"', source[verify_gate:])

    def test_linux_component_steps_pass_exact_checkpoint_outcomes(self):
        workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        steps = workflow["jobs"]["linux-native-qualification"]["steps"]
        by_id = {step.get("id"): step for step in steps if step.get("id")}
        positions = {
            step.get("id"): index
            for index, step in enumerate(steps)
            if step.get("id")
        }

        for component in ("cpu", "cuda", "vulkan", "dotprod"):
            with self.subTest(component=component):
                restore_id = f"cache-linux-{component}-restore"
                key_id = f"linux-{component}-build-tree-key"
                verify_id = f"linux-{component}-build-tree-verify"
                ready_id = f"cache-linux-{component}-ready"

                self.assertTrue(by_id[key_id].get("continue-on-error"))
                self.assertTrue(
                    positions[restore_id] < positions[key_id]
                    < positions[verify_id] < positions[ready_id]
                )

                env = by_id[ready_id].get("env") or {}
                self.assertEqual(
                    env.get("RDT_LINUX_BUILD_TREE_KEY_OUTCOME"),
                    f"${{{{ steps.{key_id}.outcome }}}}",
                )
                self.assertEqual(
                    env.get("RDT_LINUX_BUILD_TREE_ENABLED"),
                    f"${{{{ steps.{key_id}.outputs.enabled }}}}",
                )
                self.assertEqual(
                    env.get("RDT_LINUX_BUILD_TREE_VERIFY_OUTCOME"),
                    f"${{{{ steps.{verify_id}.outcome }}}}",
                )

                expected_if = "steps.backend-bundle-stage.outcome != 'success'"
                if component == "dotprod":
                    expected_if += " && matrix.arch == 'ARM64'"

                self.assertEqual(
                    by_id[ready_id].get("if"),
                    "${{ " + expected_if + " }}",
                )

                verify_condition = by_id[verify_id].get("if", "")
                self.assertIn(
                    f"steps.{key_id}.outputs.enabled == 'true'",
                    verify_condition,
                )

    def test_checkpoint_helper_exception_blocks_have_nonzero_returns(self):
        tree = ast.parse(CHECKPOINT_SCRIPT.read_text(encoding="utf-8"))

        for name in ("command_key", "command_verify", "command_stamp"):
            with self.subTest(function=name):
                function = next(
                    node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == name
                )
                handlers = [
                    handler
                    for node in ast.walk(function)
                    if isinstance(node, ast.Try)
                    for handler in node.handlers
                    if isinstance(handler, ast.ExceptHandler)
                    and isinstance(handler.type, ast.Name)
                    and handler.type.id == "Exception"
                ]
                self.assertEqual(len(handlers), 1)
                self.assertIsInstance(handlers[0].body[-1], ast.Return)
                self.assertEqual(
                    ast.literal_eval(handlers[0].body[-1].value),
                    2,
                )


if __name__ == "__main__":
    unittest.main()
