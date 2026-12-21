#!/usr/bin/env python3
import ast
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend" / "apple" / "server.py"
SOURCE = BACKEND.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE, filename=str(BACKEND))


def function(name):
    matches = [
        node for node in TREE.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    ]
    if len(matches) != 1:
        raise RuntimeError(f"Expected exactly one function named {name}")
    return matches[0]


SETUP = function("_tailscale_setup_locked")
SETUP_SOURCE = ast.get_source_segment(SOURCE, SETUP)
LISTENER_HELPERS = [
    function("_tailscale_serve_candidate_ports"),
    function("_tailscale_serve_listener_candidates"),
    function("_tailscale_capture_created_serve_route"),
    function("_tailscale_disable_new_serve_route"),
]
NS = {"subprocess": subprocess}
exec(
    compile(ast.Module(body=LISTENER_HELPERS, type_ignores=[]), str(BACKEND), "exec"),
    NS,
)


class TailscaleSetupFlowTests(unittest.TestCase):
    def test_tailscale_uses_dedicated_http_loopback_upstream(self):
        self.assertIn("upstream_port = _ensure_tailscale_http_upstream(serve_status)", SETUP_SOURCE)
        self.assertIn('f"http://127.0.0.1:{upstream_port}"', SETUP_SOURCE)
        self.assertIn('dns_name, upstream_port, "http"', SETUP_SOURCE)
        self.assertNotIn("https://127.0.0.1", SETUP_SOURCE)
        self.assertNotIn("https+insecure://", SETUP_SOURCE)

    def test_dynamic_candidate_loop_preserves_existing_listeners(self):
        self.assertIn("_tailscale_serve_candidate_ports(", SETUP_SOURCE)
        self.assertIn("max_attempts=512", SETUP_SOURCE)
        self.assertIn('f"--https={candidate}"', SETUP_SOURCE)
        self.assertIn("created_port = candidate", SETUP_SOURCE)
        self.assertNotIn("range(8445, 8461)", SETUP_SOURCE)
        self.assertNotIn("serve_port = next(", SETUP_SOURCE)
        self.assertNotIn("serve reset", SETUP_SOURCE.casefold())

    def test_dynamic_candidate_pool_has_randomized_primary_and_fallback_bands(self):
        choose = NS["_tailscale_serve_candidate_ports"]
        excluded = {443, 8443, 10000}

        candidates = list(choose(set(), excluded_ports=excluded, max_attempts=512))
        self.assertEqual(len(candidates), 512)
        self.assertEqual(len(set(candidates)), 512)
        self.assertEqual(sum(port >= 49152 for port in candidates), 256)
        self.assertEqual(
            sum(1024 <= port <= 49151 for port in candidates), 256
        )
        self.assertTrue(all(1024 <= port <= 65535 for port in candidates))
        self.assertTrue(all(port not in excluded for port in candidates))

        fallback_only = list(
            choose(set(range(49152, 65536)), excluded_ports=excluded, max_attempts=16)
        )
        self.assertEqual(len(fallback_only), 16)
        self.assertTrue(all(1024 <= port <= 49151 for port in fallback_only))
        self.assertEqual(len(set(fallback_only)), 16)

        primary_only = list(
            choose(set(range(1024, 49152)), excluded_ports=excluded, max_attempts=16)
        )
        self.assertEqual(len(primary_only), 16)
        self.assertTrue(all(49152 <= port <= 65535 for port in primary_only))
        self.assertEqual(len(set(primary_only)), 16)

        all_ports = set(range(1024, 65536))

        free_primary = {49152, 49153, 49154}
        free_fallback = set(range(1024, 2024))
        used = all_ports - free_primary - free_fallback
        transferred_to_fallback = list(choose(used, max_attempts=512))
        self.assertEqual(len(transferred_to_fallback), 512)
        self.assertEqual(
            sum(port >= 49152 for port in transferred_to_fallback), 3
        )
        self.assertEqual(
            sum(1024 <= port <= 49151 for port in transferred_to_fallback), 509
        )
        self.assertEqual(len(set(transferred_to_fallback)), 512)

        free_primary = set(range(49152, 50152))
        free_fallback = {1024, 1025}
        used = all_ports - free_primary - free_fallback
        transferred_to_primary = list(choose(used, max_attempts=512))
        self.assertEqual(len(transferred_to_primary), 512)
        self.assertEqual(
            sum(port >= 49152 for port in transferred_to_primary), 510
        )
        self.assertEqual(
            sum(1024 <= port <= 49151 for port in transferred_to_primary), 2
        )
        self.assertEqual(len(set(transferred_to_primary)), 512)

        self.assertEqual(list(choose(all_ports, max_attempts=16)), [])

    def test_unhealthy_existing_route_does_not_block_new_listener(self):
        self.assertIn('if selection["url"]:', SETUP_SOURCE)
        self.assertIn("used_ports = _tailscale_used_serve_ports(serve_status)", SETUP_SOURCE)
        self.assertIn("_tailscale_serve_candidate_ports(", SETUP_SOURCE)
        self.assertNotIn('selection["state"] == "unhealthy"', SETUP_SOURCE)
        self.assertNotIn("A Tailscale route already targets this server", SETUP_SOURCE)
        self.assertNotIn("_tailscale_disable_new_serve_route(cli, candidate)", SETUP_SOURCE)

    def test_new_listener_capture_fingerprints_full_config(self):
        dns = "machine.ts.net"
        config_a = {
            "Other": {"enabled": True},
            "Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}},
        }
        config_b = {
            "Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}},
            "Other": {"enabled": True},
        }
        capture = NS["_tailscale_capture_created_serve_route"]
        first = capture({"Web": {"https://" + dns + ":8451": config_a}}, dns, 8451, 48991)
        second = capture({"Web": {"https://" + dns + ":8451": config_b}}, dns, 8451, 48991)
        self.assertIsNotNone(first)
        self.assertEqual(first["listener_url"], "https://" + dns + ":8451")
        self.assertEqual(first["upstream_url"], "http://127.0.0.1:48991")
        self.assertEqual(first["config_sha256"], second["config_sha256"])
        self.assertEqual(first["config_sha256"], "a411c97a2c9c17a5b1fc6a32a30dd5f004b8d56fe49cf1eb489e035459e635b6")

    def test_changed_handler_configuration_is_preserved(self):
        dns = "mac.tail1234.ts.net"
        original = {
            "Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}},
            "Other": {"enabled": True},
        }
        changed = {
            "Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}},
            "Other": {"enabled": False},
        }
        expected = NS["_tailscale_capture_created_serve_route"](
            {"Web": {"https://" + dns + ":8451": original}}, dns, 8451, 48991
        )
        with patch.dict(NS, {
            "_tailscale_serve_status": lambda cli: {
                "Web": {"https://" + dns + ":8451": changed}
            }
        }), patch.object(NS["subprocess"], "run") as run:
            self.assertFalse(NS["_tailscale_disable_new_serve_route"]("/path/to/tailscale", expected))
            run.assert_not_called()

    def test_changed_proxy_target_is_preserved(self):
        dns = "mac.tail1234.ts.net"
        original = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}}}
        changed = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:48992"}}}
        expected = NS["_tailscale_capture_created_serve_route"](
            {"Web": {"https://" + dns + ":8451": original}}, dns, 8451, 48991
        )
        with patch.dict(NS, {
            "_tailscale_serve_status": lambda cli: {
                "Web": {"https://" + dns + ":8451": changed}
            }
        }), patch.object(NS["subprocess"], "run") as run:
            self.assertFalse(NS["_tailscale_disable_new_serve_route"]("/path/to/tailscale", expected))
            run.assert_not_called()

    def test_extra_and_non_loopback_proxy_targets_are_rejected(self):
        dns = "mac.tail1234.ts.net"
        configs = [
            {"Handlers": {
                "/": {"Proxy": "http://127.0.0.1:48991"},
                "/other": {"Proxy": "http://127.0.0.1:48992"},
            }},
            {"Handlers": {"/": {"Proxy": "http://192.168.1.10:48991"}}},
            {"Handlers": {"/": {"Proxy": "https://127.0.0.1:48991"}}},
        ]
        capture = NS["_tailscale_capture_created_serve_route"]
        for config in configs:
            with self.subTest(config=config):
                self.assertIsNone(capture(
                    {"Web": {"https://" + dns + ":8451": config}},
                    dns, 8451, 48991,
                ))

    def test_absent_listener_is_safe_and_needs_no_disable_command(self):
        dns = "mac.tail1234.ts.net"
        config = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}}}
        expected = NS["_tailscale_capture_created_serve_route"](
            {"Web": {"https://" + dns + ":8451": config}}, dns, 8451, 48991
        )
        with patch.dict(NS, {
            "_tailscale_serve_status": lambda cli: {"Web": {}}
        }), patch.object(NS["subprocess"], "run") as run:
            self.assertTrue(NS["_tailscale_disable_new_serve_route"]("/path/to/tailscale", expected))
            run.assert_not_called()

    def test_disable_requires_post_command_disappearance(self):
        dns = "mac.tail1234.ts.net"
        config = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}}}
        before = {"Web": {"https://" + dns + ":8451": config}}
        expected = NS["_tailscale_capture_created_serve_route"](
            before, dns, 8451, 48991
        )
        statuses = [before, {"Web": {}}]
        with patch.dict(NS, {
            "_tailscale_serve_status": lambda cli: statuses.pop(0)
        }), patch.object(
            NS["subprocess"], "run",
            return_value=subprocess.CompletedProcess([], 0, "", ""),
        ) as run:
            self.assertTrue(NS["_tailscale_disable_new_serve_route"]("/path/to/tailscale", expected))
        self.assertEqual(
            run.call_args.args[0],
            ["/path/to/tailscale", "serve", "--https=8451", "off"],
        )
        self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def test_listener_remaining_after_disable_is_not_success(self):
        dns = "mac.tail1234.ts.net"
        config = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}}}
        before = {"Web": {"https://" + dns + ":8451": config}}
        expected = NS["_tailscale_capture_created_serve_route"](
            before, dns, 8451, 48991
        )
        statuses = [before, before]
        with patch.dict(NS, {
            "_tailscale_serve_status": lambda cli: statuses.pop(0)
        }), patch.object(
            NS["subprocess"], "run",
            return_value=subprocess.CompletedProcess([], 0, "", ""),
        ):
            self.assertFalse(NS["_tailscale_disable_new_serve_route"]("/path/to/tailscale", expected))

    def test_status_and_command_failures_never_claim_success(self):
        dns = "mac.tail1234.ts.net"
        config = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}}}
        before = {"Web": {"https://" + dns + ":8451": config}}
        expected = NS["_tailscale_capture_created_serve_route"](
            before, dns, 8451, 48991
        )

        def fail_status(cli):
            raise RuntimeError("status unavailable")

        with patch.dict(NS, {
            "_tailscale_serve_status": fail_status
        }), patch.object(NS["subprocess"], "run") as run:
            self.assertFalse(NS["_tailscale_disable_new_serve_route"]("/path/to/tailscale", expected))
            run.assert_not_called()

        with patch.dict(NS, {
            "_tailscale_serve_status": lambda cli: before
        }), patch.object(
            NS["subprocess"], "run",
            return_value=subprocess.CompletedProcess([], 1, "", "failure"),
        ):
            self.assertFalse(NS["_tailscale_disable_new_serve_route"]("/path/to/tailscale", expected))

    def test_ambiguous_listener_identity_is_preserved(self):
        dns = "mac.tail1234.ts.net"
        config = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:48991"}}}
        before = {"Web": {"https://" + dns + ":8451": config}}
        expected = NS["_tailscale_capture_created_serve_route"](
            before, dns, 8451, 48991
        )
        ambiguous = {
            "Web": {
                "https://" + dns + ":8451": config,
                dns + ":8451": config,
            }
        }
        with patch.dict(NS, {
            "_tailscale_serve_status": lambda cli: ambiguous
        }), patch.object(NS["subprocess"], "run") as run:
            self.assertFalse(NS["_tailscale_disable_new_serve_route"]("/path/to/tailscale", expected))
            run.assert_not_called()

    def test_invalid_snapshot_never_calls_tailscale(self):
        with patch.object(NS["subprocess"], "run") as run:
            self.assertFalse(NS["_tailscale_disable_new_serve_route"]("/path/to/tailscale", None))
            self.assertFalse(NS["_tailscale_disable_new_serve_route"](
                "/path/to/tailscale", {"serve_port": 8451}
            ))
            run.assert_not_called()

    def test_setup_captures_and_rechecks_full_fingerprint(self):
        self.assertIn("_tailscale_capture_created_serve_route(", SETUP_SOURCE)
        self.assertIn("created_status = _tailscale_serve_status(cli)", SETUP_SOURCE)
        self.assertIn('current_route["config_sha256"] != created_route["config_sha256"]', SETUP_SOURCE)
        self.assertIn('final_route["config_sha256"] != created_route["config_sha256"]', SETUP_SOURCE)
        self.assertIn("_tailscale_disable_new_serve_route(cli, created_route)", SETUP_SOURCE)
        self.assertIn('"serve_config_sha256": created_route["config_sha256"]', SETUP_SOURCE)
        self.assertNotIn("_tailscale_disable_new_serve_route(cli, created_port)", SETUP_SOURCE)
        self.assertNotIn("_tailscale_disable_new_serve_route(cli, candidate)", SETUP_SOURCE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
