import unittest
from pathlib import Path

from tailscale_live_preflight_20261128 import (
    find_backend_candidates,
    find_manager_candidates,
    listener_is_exact_loopback,
    manager_command_matches,
    parse_process_table,
    routes_for_backend,
)

ROOT = Path("/Users/test/Projects/example/rdt_connect")
SRC = ROOT / "src-tauri"
MANAGER_ABS = str(SRC / "target/debug/rdt-connect-desktop")
BACKEND = str(
    SRC / "target/debug/rdt_voice_backend/rdt_voice_backend"
)


def fixture(manager_command="target/debug/rdt-connect-desktop",
            manager_cwd=str(SRC),
            backend_command=None,
            backend_parent=3054):
    if backend_command is None:
        backend_command = (
            f"{BACKEND} --host 127.0.0.1 --port 8888 "
            "--ssl-certfile '/tmp/rdt cert.pem' "
            "--ssl-keyfile '/tmp/rdt key.pem'"
        )
    raw = (
        f" 3054  2933 {manager_command}\n"
        f" 3306  3054 {backend_command}\n"
        " 9999     1 /usr/bin/other-service\n"
    )
    records = parse_process_table(raw)
    return records, {3054: manager_cwd}


class ManagerIdentityTests(unittest.TestCase):
    def test_accepts_relative_cargo_run_manager_path(self):
        self.assertTrue(manager_command_matches(
            "target/debug/rdt-connect-desktop", MANAGER_ABS
        ))

    def test_accepts_absolute_manager_path(self):
        self.assertTrue(manager_command_matches(MANAGER_ABS, MANAGER_ABS))

    def test_rejects_other_manager_executable(self):
        self.assertFalse(manager_command_matches(
            "/tmp/other/target/debug/rdt-connect-desktop", MANAGER_ABS
        ))

    def test_requires_checkout_working_directory(self):
        records, cwd = fixture(manager_cwd="/tmp/other/src-tauri")
        self.assertEqual(find_manager_candidates(records, ROOT, cwd), [])

    def test_accepts_checkout_relative_manager(self):
        records, cwd = fixture()
        self.assertEqual(find_manager_candidates(records, ROOT, cwd), [3054])


class BackendIdentityTests(unittest.TestCase):
    def test_finds_backend_owned_by_verified_relative_manager(self):
        records, cwd = fixture()
        managers = find_manager_candidates(records, ROOT, cwd)
        self.assertEqual(
            find_backend_candidates(records, ROOT, set(managers)),
            [{
                "pid": 3306,
                "ppid": 3054,
                "port": 8888,
                "cert": "/tmp/rdt cert.pem",
                "key": "/tmp/rdt key.pem",
            }],
        )

    def test_rejects_backend_from_another_checkout(self):
        records, cwd = fixture(
            backend_command=(
                "/tmp/other/rdt_voice_backend --host 127.0.0.1 "
                "--port 8888 --ssl-certfile /tmp/cert "
                "--ssl-keyfile /tmp/key"
            )
        )
        managers = find_manager_candidates(records, ROOT, cwd)
        self.assertEqual(find_backend_candidates(records, ROOT, set(managers)), [])

    def test_rejects_backend_not_child_of_verified_manager(self):
        records, cwd = fixture()
        managers = find_manager_candidates(records, ROOT, cwd)
        records[3306]["ppid"] = 9999
        self.assertEqual(find_backend_candidates(records, ROOT, set(managers)), [])

    def test_rejects_non_loopback_backend(self):
        records, cwd = fixture(
            backend_command=(
                f"{BACKEND} --host 0.0.0.0 --port 8888 "
                "--ssl-certfile /tmp/cert --ssl-keyfile /tmp/key"
            )
        )
        managers = find_manager_candidates(records, ROOT, cwd)
        self.assertEqual(find_backend_candidates(records, ROOT, set(managers)), [])

    def test_rejects_backend_missing_tls_arguments(self):
        records, cwd = fixture(
            backend_command=f"{BACKEND} --host 127.0.0.1 --port 8888"
        )
        managers = find_manager_candidates(records, ROOT, cwd)
        self.assertEqual(find_backend_candidates(records, ROOT, set(managers)), [])


class ListenerTests(unittest.TestCase):
    def test_accepts_exact_loopback_listener(self):
        self.assertTrue(listener_is_exact_loopback(
            "p3306\nn127.0.0.1:8888\n", 8888
        ))

    def test_rejects_wildcard_listener(self):
        self.assertFalse(listener_is_exact_loopback(
            "p3306\nn*:8888\n", 8888
        ))

    def test_rejects_different_loopback_port(self):
        self.assertFalse(listener_is_exact_loopback(
            "p3306\nn127.0.0.1:8889\n", 8888
        ))


class RouteTests(unittest.TestCase):
    def test_keeps_verified_and_insecure_routes_distinct(self):
        status = {
            "Web": {
                "mac.tailnet.ts.net:8444": {
                    "Handlers": {"/": {"Proxy": "https://127.0.0.1:8888"}}
                },
                "mac.tailnet.ts.net:8446": {
                    "Handlers": {"/": {"Proxy": "https+insecure://127.0.0.1:8888"}}
                },
            }
        }
        self.assertEqual(
            routes_for_backend(status, "mac.tailnet.ts.net", 8888),
            [
                {"port": 8444, "upstream": "https"},
                {"port": 8446, "upstream": "https+insecure"},
            ],
        )

    def test_does_not_match_another_tailnet_host(self):
        status = {
            "Web": {
                "other.tailnet.ts.net:8444": {
                    "Handlers": {"/": {"Proxy": "https://127.0.0.1:8888"}}
                }
            }
        }
        self.assertEqual(
            routes_for_backend(status, "mac.tailnet.ts.net", 8888), []
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
