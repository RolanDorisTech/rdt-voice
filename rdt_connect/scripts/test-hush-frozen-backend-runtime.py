#!/usr/bin/env python3
"""Run the frozen Connect backend on isolated loopback and verify real Hush health capability."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


STARTUP_TIMEOUT_SECONDS = 60.0
REQUEST_TIMEOUT_SECONDS = 2.0
HEALTH_PATH = "/health"
FORBIDDEN_PORT = 8888


def choose_loopback_port() -> int:
    # Ask the OS for an unused ephemeral port. The listener is closed
    # immediately before the frozen backend is launched.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = int(listener.getsockname()[1])

    if port == FORBIDDEN_PORT:
        raise RuntimeError("OS selected the protected Connect port 8888; refusing to proceed.")

    return port


def request_health(url: str) -> tuple[int, dict]:
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        status = int(response.status)
        body = response.read()

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("The frozen backend /health response was not valid JSON.") from exc

    if not isinstance(payload, dict):
        raise RuntimeError("The frozen backend /health response was not a JSON object.")

    return status, payload


def stop_only_test_child(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return

    print(
        f"Stopping only isolated frozen-backend test child PID {process.pid}.",
        flush=True,
    )
    process.terminate()

    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        print(
            f"Child PID {process.pid} did not exit after SIGTERM; terminating that child.",
            flush=True,
        )
        process.kill()
        process.wait(timeout=5)


def main() -> int:
    if len(sys.argv) != 2:
        print(
            f"Usage: {Path(sys.argv[0]).name} /absolute/path/to/rdt_voice_backend",
            file=sys.stderr,
        )
        return 2

    binary = Path(sys.argv[1]).expanduser().resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        print(f"STOP: candidate is not an executable file: {binary}", file=sys.stderr)
        return 2

    port = choose_loopback_port()
    base_url = f"http://127.0.0.1:{port}"
    health_url = base_url + HEALTH_PATH

    with tempfile.TemporaryDirectory(prefix="rdt-hush-frozen-runtime-") as temporary_root:
        isolated_root = Path(temporary_root)
        home = isolated_root / "home"
        temp_dir = isolated_root / "tmp"
        cache_dir = isolated_root / "cache"
        hf_home = isolated_root / "huggingface"

        for directory in (home, temp_dir, cache_dir, hf_home):
            directory.mkdir(parents=True, exist_ok=True)

        environment = os.environ.copy()
        environment.update(
            {
                "HOME": str(home),
                "TMPDIR": str(temp_dir),
                "XDG_CACHE_HOME": str(cache_dir),
                "HF_HOME": str(hf_home),
                "HUGGINGFACE_HUB_CACHE": str(hf_home / "hub"),
                "RDT_AUTH": "on",
                "RDT_TAILSCALE": "0",
            }
        )

        command = [
            str(binary),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ]

        print("========== FROZEN BACKEND RUNTIME TEST ==========", flush=True)
        print(f"Executable: {binary}", flush=True)
        print(f"Loopback URL: {base_url}", flush=True)
        print(f"Health URL: {health_url}", flush=True)
        print("Authentication setting: RDT_AUTH=on", flush=True)
        print("Tailscale exposure: disabled for this test", flush=True)
        print(f"Temporary HOME: {home}", flush=True)
        print("Protected port 8888 will not be used.", flush=True)
        print("Launching exact frozen candidate...", flush=True)

        process = subprocess.Popen(
            command,
            cwd=str(isolated_root),
            env=environment,
            stdin=subprocess.DEVNULL,
        )

        try:
            deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
            last_connection_error: str | None = None

            while time.monotonic() < deadline:
                exit_code = process.poll()
                if exit_code is not None:
                    raise RuntimeError(
                        f"Frozen backend exited before health succeeded; exit code {exit_code}."
                    )

                try:
                    status, payload = request_health(health_url)

                    if status != 200:
                        raise RuntimeError(
                            f"Frozen backend /health returned HTTP {status}, expected 200."
                        )

                    features = payload.get("features")
                    if not isinstance(features, dict):
                        raise RuntimeError(
                            "Frozen backend /health omitted its top-level features object."
                        )

                    capability = features.get("private_mode_no_save")
                    if capability is not True:
                        raise RuntimeError(
                            "Frozen backend /health did not return "
                            "features.private_mode_no_save=true."
                        )

                    if process.poll() is not None:
                        raise RuntimeError(
                            "Frozen backend exited immediately after the health response."
                        )

                    print(f"PASS: frozen backend returned HTTP {status}.", flush=True)
                    print(
                        "PASS: actual frozen backend reports "
                        "features.private_mode_no_save=true.",
                        flush=True,
                    )
                    print(
                        f"PASS: response came from isolated loopback port {port}.",
                        flush=True,
                    )
                    print(
                        "PASS: runtime test used a temporary HOME/cache and RDT_AUTH=on.",
                        flush=True,
                    )
                    print(
                        "RDT_CONNECT_HUSH_FROZEN_BACKEND_HEALTH=PASS",
                        flush=True,
                    )
                    return 0

                except urllib.error.HTTPError as exc:
                    if exc.code in (500, 503):
                        last_connection_error = f"HTTP {exc.code}"
                    else:
                        raise RuntimeError(
                            f"Frozen backend /health returned HTTP {exc.code}; "
                            "refusing to treat this as readiness."
                        ) from exc
                except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
                    last_connection_error = str(exc)

                time.sleep(0.25)

            raise RuntimeError(
                f"Frozen backend did not produce a valid Hush health response "
                f"within {STARTUP_TIMEOUT_SECONDS:.0f} seconds. "
                f"Last connection state: {last_connection_error}"
            )

        finally:
            stop_only_test_child(process)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError) as error:
        print(f"FROZEN BACKEND RUNTIME TEST FAILED: {error}", file=sys.stderr)
        raise SystemExit(1)
