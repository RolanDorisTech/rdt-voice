#!/usr/bin/env python3
import ast
import json
import re
import subprocess
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

BACKEND = Path(__file__).resolve().parents[2] / "backend" / "apple" / "server.py"
TREE = ast.parse(BACKEND.read_text(encoding="utf-8"))
NAMES = {
    "_tailscale_route_candidates",
    "_tailscale_existing_route_matches_upstream",
    "_tailscale_probe_route_health",
    "_tailscale_select_healthy_route",
    "_tailscale_route_health_public",
}
nodes = [
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name in NAMES
]
if {node.name for node in nodes} != NAMES:
    raise RuntimeError("Route helper missing from backend.")

NS = {
    "json": json, "re": re, "subprocess": subprocess,
    "threading": threading, "time": __import__("time"),
    "urlsplit": urlsplit,
    "_TAILSCALE_ROUTE_SELECTION_CACHE": {},
    "_TAILSCALE_ROUTE_SELECTION_LOCK": threading.Lock(),
}
exec(compile(ast.Module(body=nodes, type_ignores=[]), str(BACKEND), "exec"), NS)


def routes():
    return {"Web": {
        "https://machine.ts.net:8444": {
            "Handlers": {"/": {"Proxy": "http://127.0.0.1:8888"}}
        },
        "https://machine.ts.net:8446": {
            "Handlers": {"/": {"Proxy": "https+insecure://127.0.0.1:8888"}}
        },
    }}


def outcome(ok, state, status):
    return {
        "healthy": ok, "state": state, "http_status": status,
        "health_state": "healthy" if ok else state,
        "health_http_status": 200 if ok else status,
        "pair_page_state": "healthy" if ok else "not_checked",
        "pair_page_http_status": 200 if ok else None,
        "pair_page_nonce_valid": ok, "tls_verified": True, "elapsed_ms": 9,
    }


def response(body, status=200, csp=""):
    headers = "HTTP/1.1 %d Response\r\n" % status
    if csp:
        headers += "Content-Security-Policy: " + csp + "\r\n"
    return subprocess.CompletedProcess(
        ["curl"], 0, headers + "\r\n" + body + "\n__RDT_HTTP_STATUS__" + str(status), ""
    )


class RouteTests(unittest.TestCase):
    def setUp(self):
        NS["_TAILSCALE_ROUTE_SELECTION_CACHE"].clear()

    def select(self, probe, preferred="", status=None):
        return NS["_tailscale_select_healthy_route"](
            status if status is not None else routes(), "machine.ts.net", 8888, "http",
            preferred_url=preferred, probe_fn=probe,
        )

    def test_502_verified_route_does_not_fall_back_to_insecure(self):
        calls = []
        answers = {
            "https://machine.ts.net:8444": outcome(False, "http_error", 502),
            "https://machine.ts.net:8446": outcome(True, "healthy", 200),
        }
        result = self.select(lambda url: calls.append(url) or answers[url])
        self.assertIsNone(result["selected_port"])
        self.assertEqual(result["state"], "unhealthy")
        self.assertEqual(calls, ["https://machine.ts.net:8444"])

    def test_all_unhealthy_fail_closed(self):
        result = self.select(lambda _: outcome(False, "http_error", 502))
        self.assertEqual(result["url"], "")
        self.assertEqual(result["state"], "unhealthy")

    def test_transport_mismatch_never_probed(self):
        status = routes()
        status["Web"]["https://machine.ts.net:8446"] = {
            "Handlers": {"/": {"Proxy": "https://127.0.0.1:8888"}}
        }
        calls = []
        result = NS["_tailscale_select_healthy_route"](
            status, "machine.ts.net", 8888, "http",
            probe_fn=lambda url: calls.append(url) or outcome(True, "healthy", 200),
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["selected_port"], 8444)

    def test_preferred_healthy_route_checked_first(self):
        status = routes()
        status["Web"]["https://machine.ts.net:8446"]["Handlers"]["/"]["Proxy"] = "http://127.0.0.1:8888"
        calls = []
        result = self.select(
            lambda url: calls.append(url) or outcome(True, "healthy", 200),
            "https://machine.ts.net:8446",
            status=status,
        )
        self.assertEqual(result["selected_port"], 8446)
        self.assertEqual(calls, ["https://machine.ts.net:8446"])

    def test_health_then_pair_page_and_csp_nonce(self):
        html = (
            '<script nonce="nonce-value">function requestAccess(){}'
            'function exposeRuntimeFailure(){}'
            'window.addEventListener("unhandledrejection",()=>{});</script>'
        )
        csp = "default-src 'none'; script-src 'nonce-nonce-value'; connect-src 'self'"
        with patch("subprocess.run", side_effect=[
            response('{"status":"ok"}'),
            response(html, csp=csp),
        ]) as mocked:
            result = NS["_tailscale_probe_route_health"](
                "https://machine.ts.net:8446"
            )
        self.assertTrue(result["healthy"])
        self.assertTrue(result["pair_page_nonce_valid"])
        self.assertEqual(result["health_http_status"], 200)
        self.assertEqual(result["pair_page_http_status"], 200)
        self.assertEqual(mocked.call_count, 2)
        self.assertTrue(mocked.call_args_list[0].args[0][-1].endswith("/health"))
        self.assertTrue(mocked.call_args_list[1].args[0][-1].endswith("/pair"))
        for call in mocked.call_args_list:
            args = call.args[0]
            self.assertEqual(args[0], "/usr/bin/curl")
            self.assertNotIn("-k", args)
            self.assertNotIn("--insecure", args)
            self.assertLessEqual(call.kwargs["timeout"], 2.5)

    def test_pair_page_csp_mismatch_rejects_route(self):
        html = (
            '<script nonce="nonce-a">function requestAccess(){}'
            'function exposeRuntimeFailure(){}'
            'window.addEventListener("unhandledrejection",()=>{});</script>'
        )
        csp = "script-src 'nonce-nonce-b'"
        with patch("subprocess.run", side_effect=[
            response('{"status":"ok"}'), response(html, csp=csp)
        ]):
            result = NS["_tailscale_probe_route_health"](
                "https://machine.ts.net:8446"
            )
        self.assertFalse(result["healthy"])
        self.assertEqual(result["pair_page_state"], "phone_page_csp_mismatch")

    def test_missing_phone_runtime_rejects_route(self):
        with patch("subprocess.run", side_effect=[
            response('{"status":"ok"}'),
            response('<html><script nonce="n">console.log("page")</script></html>',
                     csp="script-src 'nonce-n'"),
        ]):
            result = NS["_tailscale_probe_route_health"](
                "https://machine.ts.net:8446"
            )
        self.assertFalse(result["healthy"])
        self.assertEqual(result["pair_page_state"], "phone_page_runtime_missing")

    def test_tls_failure_rejects_route(self):
        failure = subprocess.CompletedProcess(["curl"], 60, "", "TLS verify failed")
        with patch("subprocess.run", return_value=failure) as mocked:
            result = NS["_tailscale_probe_route_health"](
                "https://machine.ts.net:8446"
            )
        self.assertFalse(result["healthy"])
        self.assertFalse(result["tls_verified"])
        self.assertEqual(result["health_state"], "tls_error")
        self.assertEqual(mocked.call_count, 1)

    def test_public_diagnostics_are_sanitized_and_detailed(self):
        result = self.select(
            lambda url: outcome(
                url.endswith(":8444"),
                "healthy" if url.endswith(":8444") else "http_error",
                200 if url.endswith(":8444") else 502,
            )
        )
        public = NS["_tailscale_route_health_public"](result)
        encoded = json.dumps(public)
        self.assertNotIn("machine.ts.net", encoded)
        self.assertNotIn("https://", encoded)
        self.assertEqual(public["selected_port"], 8444)
        self.assertEqual(public["candidates"][0]["health_http_status"], 200)
        self.assertIn("phone_page_csp_nonce_valid", public["candidates"][0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
