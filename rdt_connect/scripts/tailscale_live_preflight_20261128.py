#!/usr/bin/env python3
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def parse_process_table(raw):
    records = {}
    for line in raw.splitlines():
        fields = line.strip().split(None, 2)
        if len(fields) != 3:
            continue
        try:
            pid, ppid = int(fields[0]), int(fields[1])
        except ValueError:
            continue
        records[pid] = {"ppid": ppid, "command": fields[2]}
    return records


def process_cwd(pid, lsof):
    result = subprocess.run(
        [lsof, "-nP", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
        capture_output=True, text=True, check=False, timeout=5,
    )
    if result.returncode not in (0, 1):
        return None
    names = [line[1:] for line in result.stdout.splitlines()
             if line.startswith("n")]
    return names[0] if len(names) == 1 else None


def command_argv(command):
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def manager_command_matches(command, expected_absolute):
    argv = command_argv(command)
    if not argv:
        return False

    executable = argv[0]
    expected_relative = "target/debug/rdt-connect-desktop"
    return (
        executable == expected_absolute
        or executable == expected_relative
        or executable == "./" + expected_relative
    )


def find_manager_candidates(records, connect_root, cwd_by_pid):
    connect_root = Path(connect_root).resolve()
    src_tauri = connect_root / "src-tauri"
    expected_absolute = str(
        src_tauri / "target/debug/rdt-connect-desktop"
    )

    matches = []
    for pid, record in records.items():
        if not manager_command_matches(
            record["command"], expected_absolute
        ):
            continue
        cwd = cwd_by_pid.get(pid)
        if cwd and Path(cwd).resolve() == src_tauri.resolve():
            matches.append(pid)
    return sorted(matches)


def get_option(argv, name):
    for index, value in enumerate(argv):
        if value == name and index + 1 < len(argv):
            return argv[index + 1]
        if value.startswith(name + "="):
            return value.split("=", 1)[1]
    return None


def find_backend_candidates(records, connect_root, manager_pids):
    connect_root = Path(connect_root).resolve()
    expected_backend = str(
        connect_root
        / "src-tauri/target/debug/rdt_voice_backend/rdt_voice_backend"
    )
    candidates = []

    for pid, record in records.items():
        if record["ppid"] not in manager_pids:
            continue

        argv = command_argv(record["command"])
        if not argv or argv[0] != expected_backend:
            continue

        host = get_option(argv, "--host")
        raw_port = get_option(argv, "--port")
        cert = get_option(argv, "--ssl-certfile")
        key = get_option(argv, "--ssl-keyfile")

        if host != "127.0.0.1" or not cert or not key or not raw_port:
            continue

        try:
            port = int(raw_port)
        except ValueError:
            continue
        if not 1 <= port <= 65535:
            continue

        candidates.append({
            "pid": pid,
            "ppid": record["ppid"],
            "port": port,
            "cert": cert,
            "key": key,
        })

    return sorted(candidates, key=lambda item: item["pid"])


def listener_is_exact_loopback(raw, port):
    expected = f"n127.0.0.1:{int(port)}"
    return expected in {
        line.strip() for line in raw.splitlines()
        if line.startswith("n")
    }


def proxy_targets(value):
    found = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower() == "proxy" and isinstance(child, str):
                found.append(child)
            else:
                found.extend(proxy_targets(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(proxy_targets(child))
    return found


def routes_for_backend(serve_status, dns_name, backend_port):
    dns_name = dns_name.rstrip(".").lower()
    secure = f"https://127.0.0.1:{backend_port}"
    insecure = f"https+insecure://127.0.0.1:{backend_port}"
    routes = []

    for listener, config in (serve_status.get("Web") or {}).items():
        if not isinstance(listener, str) or ":" not in listener:
            continue
        host, raw_port = listener.rsplit(":", 1)
        if host.rstrip(".").lower() != dns_name or not raw_port.isdigit():
            continue

        targets = proxy_targets(config)
        if secure in targets:
            routes.append({"port": int(raw_port), "upstream": "https"})
        if insecure in targets:
            routes.append({
                "port": int(raw_port),
                "upstream": "https+insecure",
            })

    return sorted(routes, key=lambda item: (item["port"], item["upstream"]))


def run(command, timeout=10):
    return subprocess.run(
        command, capture_output=True, text=True,
        check=False, timeout=timeout,
    )


def curl_get(url, headers_path, body_path, timeout=8):
    result = run([
        "curl", "--noproxy", "*", "--silent", "--show-error",
        "--connect-timeout", "3", "--max-time", str(timeout),
        "--dump-header", str(headers_path),
        "--output", str(body_path),
        "--write-out", "%{http_code}",
        url,
    ], timeout=timeout + 3)
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def health_contract(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(value, dict) and value.get("status") == "ok"


def pair_contract(headers_path, body_path):
    headers = Path(headers_path).read_text(
        encoding="utf-8", errors="replace"
    )
    body = Path(body_path).read_text(
        encoding="utf-8", errors="replace"
    )
    csp_lines = re.findall(
        r"(?im)^content-security-policy:\s*(.*)$", headers
    )
    csp = "\n".join(csp_lines)
    header_nonces = set(re.findall(r"""nonce-([^;'"\s]+)""", csp))
    page_nonces = set(re.findall(r"""nonce=["']([^"']+)["']""", body))
    runtime_ok = (
        "exposeRuntimeFailure" in body
        and "requestAccess" in body
    )
    return bool(
        csp_lines
        and header_nonces
        and header_nonces.intersection(page_nonces)
        and runtime_ok
    )


def redact(value):
    value = re.sub(
        r"(?i)[a-z0-9.-]+\.(?:ts\.net|tailscale\.net)",
        "[tailnet-host]", value,
    )
    value = re.sub(
        r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[ip]", value,
    )
    value = re.sub(
        r"(?i)(?:/Users/[^ ]+|/private/var/[^ ]+)",
        "[local-path]", value,
    )
    return value[:280]


def main():
    connect = Path(__file__).resolve().parents[1]
    lsof = shutil.which("lsof") or "/usr/sbin/lsof"

    print("===== PROCESS IDENTITY =====")
    ps = run(["ps", "-axo", "pid=,ppid=,command="])
    if ps.returncode != 0:
        print("BLOCKED: process snapshot failed.")
        return 2

    records = parse_process_table(ps.stdout)

    # Tauri's cargo runner can expose a relative argv[0]. Verify its real
    # working directory instead of assuming argv[0] is an absolute path.
    cwd_by_pid = {}
    for pid, record in records.items():
        if manager_command_matches(
            record["command"],
            str(connect / "src-tauri/target/debug/rdt-connect-desktop"),
        ):
            cwd_by_pid[pid] = process_cwd(pid, lsof)

    managers = find_manager_candidates(records, connect, cwd_by_pid)
    print("Tauri managers in this checkout:", len(managers))
    for pid in managers:
        print(f"Verified Tauri manager PID: {pid}")

    candidates = find_backend_candidates(records, connect, set(managers))
    print("App-owned HTTPS backend candidates:", len(candidates))

    if len(candidates) != 1:
        print(
            "BLOCKED: expected exactly one backend child of a verified "
            "Tauri manager. No trust-store or Tailscale changes were made."
        )
        return 2

    backend = candidates[0]
    pid = backend["pid"]
    port = backend["port"]
    print("Backend PID:", pid)
    print("Backend manager PID:", backend["ppid"])
    print("Backend port:", port)

    listener = run([
        lsof, "-nP", "-a", "-p", str(pid),
        f"-iTCP:{port}", "-sTCP:LISTEN", "-Fn",
    ])
    if listener.returncode not in (0, 1) or not listener_is_exact_loopback(
        listener.stdout, port
    ):
        print("BLOCKED: backend PID does not own exact 127.0.0.1 listener.")
        for line in listener.stdout.splitlines():
            if line.startswith("n"):
                print("Observed socket:", redact(line[1:]))
        return 2
    print("Backend-owned loopback listener: PASS")

    tls_config_path = (
        Path.home()
        / "Library/Application Support/RDT Connect/local-https.json"
    )
    if not tls_config_path.is_file():
        print("BLOCKED: local HTTPS config missing.")
        return 2

    config = json.loads(tls_config_path.read_text(encoding="utf-8"))
    if str(config.get("mode", "")).lower() != "https":
        print("BLOCKED: configured backend transport is not HTTPS.")
        return 2

    cert = Path(config.get("certificatePath") or "").expanduser()
    key = Path(config.get("privateKeyPath") or "").expanduser()
    ca = Path(config.get("caCertificatePath") or "").expanduser()
    tls_dir = tls_config_path.parent / "https"

    for label, path in (("certificate", cert), ("private key", key), ("CA", ca)):
        if not path.is_file():
            print(f"BLOCKED: configured {label} file is missing.")
            return 2
        if not path.resolve().is_relative_to(tls_dir.resolve()):
            print(f"BLOCKED: configured {label} is outside managed HTTPS storage.")
            return 2

    print("\n===== TLS MATERIAL VALIDATION =====")
    cert_text = run(["/usr/bin/openssl", "x509", "-in", str(cert), "-noout", "-text"])
    ca_text = run(["/usr/bin/openssl", "x509", "-in", str(ca), "-noout", "-text"])
    if cert_text.returncode or ca_text.returncode:
        print("BLOCKED: certificate material could not be parsed.")
        return 2
    if not re.search(r"IP Address:127\.0\.0\.1", cert_text.stdout):
        print("BLOCKED: server certificate lacks 127.0.0.1 IP SAN.")
        return 2
    if not re.search(r"CA:\s*TRUE", ca_text.stdout):
        print("BLOCKED: configured root is not marked CA:TRUE.")
        return 2
    if run(["/usr/bin/openssl", "x509", "-in", str(cert),
            "-checkend", "0", "-noout"]).returncode:
        print("BLOCKED: server certificate is expired or expiring.")
        return 2
    if run(["/usr/bin/openssl", "verify", "-CAfile", str(ca),
            str(cert)]).returncode:
        print("BLOCKED: server certificate does not chain to configured CA.")
        return 2

    cert_pub = run([
        "/usr/bin/openssl", "x509", "-in", str(cert), "-pubkey", "-noout",
    ])
    key_pub = run([
        "/usr/bin/openssl", "pkey", "-in", str(key), "-pubout",
    ])
    if cert_pub.returncode or key_pub.returncode:
        print("BLOCKED: certificate/private key could not be inspected.")
        return 2
    cert_der = run([
        "/usr/bin/openssl", "pkey", "-pubin", "-outform", "DER",
    ])
    key_der = run([
        "/usr/bin/openssl", "pkey", "-pubin", "-outform", "DER",
    ])
    if cert_der.returncode or key_der.returncode:
        print("BLOCKED: public key inspection failed.")
        return 2

    # Compare normalized public-key PEM directly; no key material is printed.
    if cert_pub.stdout.strip() != key_pub.stdout.strip():
        print("BLOCKED: certificate and private key do not match.")
        return 2
    print("127.0.0.1 SAN, expiry, CA chain and key match: PASS")

    fp = run([
        "/usr/bin/openssl", "x509", "-in", str(ca),
        "-noout", "-fingerprint", "-sha1",
    ])
    if fp.returncode:
        print("BLOCKED: CA fingerprint unavailable.")
        return 2
    fingerprint = fp.stdout.strip().split("=")[-1].replace(":", "").upper()
    managed = config.get("managedTrustFingerprints") or []
    normalize = lambda item: re.sub(r"[^0-9A-F]", "", str(item).upper())
    if fingerprint not in {normalize(item) for item in managed}:
        print("BLOCKED: CA is not tracked as RDT-managed.")
        return 2
    print("CA fingerprint belongs to RDT-managed trust: PASS")

    print("\n===== DIRECT LOCAL HTTPS =====")
    with tempfile.TemporaryDirectory(prefix="rdt-ts-check-") as directory:
        temp = Path(directory)

        verify = run([
            "/usr/bin/security", "verify-cert", "-c", str(cert),
            "-p", "ssl", "-s", "127.0.0.1",
        ])
        print(
            "macOS current-user trust:",
            "PASS" if verify.returncode == 0 else "FAIL",
        )

        rc, code, detail = curl_get(
            f"https://127.0.0.1:{port}/health",
            temp / "local-health.headers",
            temp / "local-health.json",
        )
        print(f"Local /health: curl={rc}, HTTP={code or 'none'}")
        if detail:
            print("Local health detail:", redact(detail))
        if rc or code != "200" or not health_contract(temp / "local-health.json"):
            print("BLOCKED: local health contract failed.")
            return 3

        rc, code, detail = curl_get(
            f"https://127.0.0.1:{port}/pair",
            temp / "local-pair.headers",
            temp / "local-pair.html",
        )
        print(f"Local /pair: curl={rc}, HTTP={code or 'none'}")
        if detail:
            print("Local pair detail:", redact(detail))
        if rc or code != "200" or not pair_contract(
            temp / "local-pair.headers", temp / "local-pair.html"
        ):
            print("BLOCKED: local pairing/CSP contract failed.")
            return 3
        print("Local /health and /pair/CSP: PASS")

        tailscale = shutil.which("tailscale")
        if not tailscale:
            print("BLOCKED: Tailscale CLI not found.")
            return 2

        ts_status = run([tailscale, "status", "--json"])
        serve_status = run([tailscale, "serve", "status", "--json"])
        if ts_status.returncode or serve_status.returncode:
            print("BLOCKED: Tailscale status unavailable.")
            return 2

        try:
            ts_json = json.loads(ts_status.stdout)
            serve_json = json.loads(serve_status.stdout)
        except Exception:
            print("BLOCKED: Tailscale status JSON malformed.")
            return 2

        dns = str((ts_json.get("Self") or {}).get("DNSName") or "").rstrip(".")
        if not dns:
            print("BLOCKED: Tailscale machine DNS name unavailable.")
            return 2

        routes = routes_for_backend(serve_json, dns, port)
        print("\n===== MATCHING SERVE ROUTE PROBES =====")
        if not routes:
            print("No Serve listeners target this exact backend port.")
            return 3

        strict_qualified = False
        for route in routes:
            route_port = route["port"]
            upstream = route["upstream"]
            print(
                f"Listener :{route_port}; upstream: "
                f"{'verified HTTPS' if upstream == 'https' else 'https+insecure (diagnostic only)'}"
            )

            base = f"https://{dns}:{route_port}"
            rc, health_code, detail = curl_get(
                base + "/health",
                temp / f"{route_port}-health.headers",
                temp / f"{route_port}-health.json",
            )
            health_ok = (
                rc == 0 and health_code == "200"
                and health_contract(temp / f"{route_port}-health.json")
            )
            print(
                f"  /health curl={rc}, HTTP={health_code or 'none'}, "
                f"contract={'PASS' if health_ok else 'FAIL'}"
            )
            if detail:
                print("  detail:", redact(detail))
            if not health_ok:
                continue

            rc, pair_code, detail = curl_get(
                base + "/pair",
                temp / f"{route_port}-pair.headers",
                temp / f"{route_port}-pair.html",
            )
            pair_ok = (
                rc == 0 and pair_code == "200"
                and pair_contract(
                    temp / f"{route_port}-pair.headers",
                    temp / f"{route_port}-pair.html",
                )
            )
            print(
                f"  /pair curl={rc}, HTTP={pair_code or 'none'}, "
                f"runtime/CSP={'PASS' if pair_ok else 'FAIL'}"
            )
            if detail:
                print("  detail:", redact(detail))

            if pair_ok and upstream == "https":
                strict_qualified = True
                print(f"  VERIFIED HTTPS ROUTE QUALIFIED: :{route_port}")
                break
            if pair_ok:
                print("  Page works, but upstream certificate verification is disabled.")

        print("\n===== SYSTEM TRUST CONTEXT (READ ONLY) =====")
        admin_verify = run([
            "sudo", "-n", "/usr/bin/security", "verify-cert",
            "-c", str(cert), "-p", "ssl", "-s", "127.0.0.1",
        ])
        print(
            "Administrator/system trust:",
            "PASS" if admin_verify.returncode == 0 else "not established",
        )

        if strict_qualified:
            print("\nRESULT: a strict HTTPS route passed /health and /pair.")
            return 0

        print("\nRESULT: no strict HTTPS route passed both endpoints.")
        print("Direct local HTTPS passed; investigate the Tailscale Serve upstream trust/connection context.")
        print("No Keychain entries or Tailscale routes were modified.")
        return 3


if __name__ == "__main__":
    sys.exit(main())
