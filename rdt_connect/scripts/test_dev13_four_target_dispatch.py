from __future__ import annotations

import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev13_four_target_dispatch as dispatch


class FourTargetDispatcherContractTests(unittest.TestCase):
    def test_linux_choice_selector_distinguishes_both_architectures(self):
        schema = {
            "linux_architecture": {
                "type": "choice",
                "options": ["linux-arm64-sbsa", "linux-x86_64"],
            }
        }
        selector = dispatch.find_linux_arch_selector(schema)
        self.assertEqual(selector["kind"], "choice")
        self.assertEqual(
            dispatch.choose_arch_option(selector["options"], "arm64"),
            "linux-arm64-sbsa",
        )
        self.assertEqual(
            dispatch.choose_arch_option(selector["options"], "x64"),
            "linux-x86_64",
        )

    def test_linux_boolean_pair_runs_only_selected_architecture(self):
        schema = {
            "run_linux_arm64": {"type": "boolean"},
            "run_linux_x64": {"type": "boolean"},
        }
        selector = dispatch.find_linux_arch_selector(schema)
        arm = dispatch.build_dispatch_values(
            schema, "linux-arm64", "arm64", selector
        )
        x64 = dispatch.build_dispatch_values(
            schema, "linux-x64", "x64", selector
        )
        self.assertEqual(arm, {
            "run_linux_arm64": "true",
            "run_linux_x64": "false",
        })
        self.assertEqual(x64, {
            "run_linux_arm64": "false",
            "run_linux_x64": "true",
        })

    def test_reuse_policy_overrides_unsafe_defaults(self):
        schema = {
            "reuse_only": {"type": "boolean", "default": "false"},
            "allow_arm64_cuda_worker_build": {
                "type": "boolean", "default": "true"
            },
            "require_worker_component_cache_hits": {
                "type": "boolean", "default": "false"
            },
        }
        values = dispatch.build_dispatch_values(
            schema, "windows-arm64", None, None
        )
        self.assertEqual(values["reuse_only"], "true")
        self.assertEqual(values["allow_arm64_cuda_worker_build"], "false")
        self.assertEqual(values["require_worker_component_cache_hits"], "true")

    def test_explicit_fresh_build_mode_enables_missing_worker_builds(self):
        schema = {
            "reuse_only": {"type": "boolean", "default": "true"},
            "allow_arm64_cuda_worker_build": {
                "type": "boolean", "default": "false"
            },
            "require_worker_component_cache_hits": {
                "type": "boolean", "default": "true"
            },
        }
        values = dispatch.build_dispatch_values(
            schema,
            "windows-arm64",
            None,
            None,
            fresh_builds_authorized=True,
        )
        self.assertEqual(values["reuse_only"], "false")
        self.assertEqual(values["allow_arm64_cuda_worker_build"], "true")
        self.assertEqual(
            values["require_worker_component_cache_hits"], "false"
        )
        dispatch.validate_policy(
            "windows-arm64",
            values,
            schema,
            {},
            {"jobs": {}},
            fresh_builds_authorized=True,
        )

    def test_fresh_build_policy_rejects_a_reuse_only_plan(self):
        schema = {
            "reuse_only": {"type": "boolean", "default": "true"},
            "require_worker_component_cache_hits": {
                "type": "boolean", "default": "true"
            },
            "allow_arm64_cuda_worker_build": {
                "type": "boolean", "default": "false"
            },
        }
        values = {
            "reuse_only": "true",
            "require_worker_component_cache_hits": "true",
            "allow_arm64_cuda_worker_build": "false",
        }
        with self.assertRaises(dispatch.DispatchError):
            dispatch.validate_policy(
                "windows-arm64",
                values,
                schema,
                {},
                {"jobs": {}},
                fresh_builds_authorized=True,
            )

    def test_github_cli_child_environment_disables_terminal_forcing(self):
        parent_values = {
            "PATH": "/usr/bin:/bin",
            "FORCE_COLOR": "1",
            "CLICOLOR_FORCE": "1",
            "CLICOLOR": "1",
            "GH_FORCE_TTY": "1",
            "KEEP_ME": "present",
        }
        with unittest.mock.patch.dict(dispatch.os.environ, parent_values, clear=True):
            child_env = dispatch._gh_env()
            self.assertEqual(child_env["NO_COLOR"], "1")
            self.assertEqual(child_env["KEEP_ME"], "present")
            for name in (
                "FORCE_COLOR", "CLICOLOR_FORCE", "CLICOLOR", "GH_FORCE_TTY"
            ):
                self.assertNotIn(name, child_env)
            self.assertNotIn("NO_COLOR", dispatch.os.environ)

    def test_github_expression_resolves_input_before_fallback(self):
        schemas = {
            "allow_arm64_cuda_worker_build": {"default": "true"}
        }
        result = dispatch.resolve_expression(
            "${{ inputs.allow_arm64_cuda_worker_build || 'false' }}",
            {"allow_arm64_cuda_worker_build": "false"},
            schemas,
        )
        self.assertEqual(result, "false")

    def test_github_expression_uses_false_fallback_when_input_absent(self):
        result = dispatch.resolve_expression(
            "${{ inputs.allow_arm64_cuda_worker_build || false }}",
            {},
            {},
        )
        self.assertEqual(result, "false")

    def test_arch_class_recognizes_prefixed_input_names(self):
        self.assertEqual(
            dispatch.arch_class("run_linux_arm64"),
            "arm64",
        )
        self.assertEqual(
            dispatch.arch_class("run_linux_x64"),
            "x64",
        )
        self.assertEqual(
            dispatch.arch_class("build_target_linux_aarch64"),
            "arm64",
        )
        self.assertEqual(
            dispatch.arch_class("build_target_linux_amd64"),
            "x64",
        )

    def test_actions_api_filters_exact_workflow_branch_and_event(self):
        payload = {
            "workflow_runs": [
                {
                    "id": 101,
                    "path": ".github/workflows/linux-native-qualification.yml",
                    "head_branch": "feature/dev13",
                    "event": "workflow_dispatch",
                },
                {
                    "id": 102,
                    "path": ".github/workflows/windows-x64-installer.yml",
                    "head_branch": "feature/dev13",
                    "event": "workflow_dispatch",
                },
                {
                    "id": 103,
                    "path": ".github/workflows/linux-native-qualification.yml",
                    "head_branch": "another-branch",
                    "event": "workflow_dispatch",
                },
                {
                    "id": 104,
                    "path": ".github/workflows/linux-native-qualification.yml",
                    "head_branch": "feature/dev13",
                    "event": "push",
                },
            ]
        }
        result = dispatch.filter_workflow_runs(
            payload,
            ".github/workflows/linux-native-qualification.yml",
            "feature/dev13",
        )
        self.assertEqual([row["id"] for row in result], [101])

    def test_json_parser_strips_forced_terminal_color_sequences(self):
        decorated = (
            "\x1b[1;37m{\x1b[m\n"
            '  \x1b[1;34m"total_count"\x1b[m\x1b[1;37m:\x1b[m 0,\n'
            '  \x1b[1;34m"workflow_runs"\x1b[m\x1b[1;37m:\x1b[m '
            "\x1b[1;37m[\x1b[m]\n"
            "\x1b[1;37m}\x1b[m\n"
        )
        clean = dispatch.strip_terminal_escapes(decorated)
        self.assertEqual(
            clean,
            '{\n  "total_count": 0,\n  "workflow_runs": []\n}\n',
        )
        self.assertNotIn("\x1b", clean)

    def test_actions_api_empty_workflow_runs_is_valid(self):
        self.assertEqual(
            dispatch.filter_workflow_runs(
                {"workflow_runs": []},
                ".github/workflows/windows-arm64-installer.yml",
                "feature/dev13",
            ),
            [],
        )

    def test_actions_api_rejects_missing_workflow_runs_array(self):
        with self.assertRaises(dispatch.DispatchError):
            dispatch.filter_workflow_runs(
                {"total_count": 0},
                ".github/workflows/windows-arm64-installer.yml",
                "feature/dev13",
            )

    def test_ambiguous_linux_selector_fails_closed(self):
        with self.assertRaises(dispatch.DispatchError):
            dispatch.find_linux_arch_selector({
                "linux_architecture": {
                    "type": "choice",
                    "options": ["arm64", "x64"],
                },
                "target_arch": {
                    "type": "choice",
                    "options": ["arm64", "x64"],
                },
            })


if __name__ == "__main__":
    unittest.main(verbosity=2)
