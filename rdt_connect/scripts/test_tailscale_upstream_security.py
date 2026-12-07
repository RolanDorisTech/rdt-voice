import ast
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

server = Path(__file__).resolve().parents[2] / "backend" / "apple" / "server.py"
tree = ast.parse(server.read_text(encoding="utf-8"))
functions = {
    node.name: node
    for node in tree.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
}
scope = {"json": json}
exec(compile(ast.Module(body=[functions["_tailscale_existing_route_matches_upstream"]], type_ignores=[]), str(server), "exec"), scope)
matches = scope["_tailscale_existing_route_matches_upstream"]

def status_for(*targets):
    handlers = {}
    for index, target in enumerate(targets):
        handlers["/" if index == 0 else f"/extra-{index}"] = {"Proxy": target}
    return {"Web": {"https://machine.ts.net:8444": {"Handlers": handlers}}}

def check(name, condition):
    if not condition:
        raise AssertionError(name)
    print("PASS:", name)

UPSTREAM_PORT = 48991
ORIGIN = "https://machine.ts.net:8444"

check("dedicated HTTP loopback upstream accepted", matches(status_for(f"http://127.0.0.1:{UPSTREAM_PORT}"), ORIGIN, UPSTREAM_PORT, "http"))
check("localhost HTTP loopback upstream accepted", matches(status_for(f"http://localhost:{UPSTREAM_PORT}"), ORIGIN, UPSTREAM_PORT, "http"))
check("IPv6 HTTP loopback upstream accepted", matches(status_for(f"http://[::1]:{UPSTREAM_PORT}"), ORIGIN, UPSTREAM_PORT, "http"))
check("HTTPS upstream rejected for dedicated HTTP listener", not matches(status_for(f"https://127.0.0.1:{UPSTREAM_PORT}"), ORIGIN, UPSTREAM_PORT, "http"))
check("https+insecure rejected", not matches(status_for(f"https+insecure://127.0.0.1:{UPSTREAM_PORT}"), ORIGIN, UPSTREAM_PORT, "http"))
check("wrong port rejected", not matches(status_for(f"http://127.0.0.1:{UPSTREAM_PORT + 1}"), ORIGIN, UPSTREAM_PORT, "http"))
check("lookalike hostname rejected", not matches(status_for(f"http://127.0.0.1.evil.test:{UPSTREAM_PORT}"), ORIGIN, UPSTREAM_PORT, "http"))
check("userinfo rejected", not matches(status_for(f"http://evil@127.0.0.1:{UPSTREAM_PORT}"), ORIGIN, UPSTREAM_PORT, "http"))
check("unexpected path rejected", not matches(status_for(f"http://127.0.0.1:{UPSTREAM_PORT}/api"), ORIGIN, UPSTREAM_PORT, "http"))
check("unexpected query rejected", not matches(status_for(f"http://127.0.0.1:{UPSTREAM_PORT}/?next=evil"), ORIGIN, UPSTREAM_PORT, "http"))
check("mixed HTTP and HTTPS proxy routes rejected", not matches(status_for(f"http://127.0.0.1:{UPSTREAM_PORT}", f"https://127.0.0.1:{UPSTREAM_PORT}"), ORIGIN, UPSTREAM_PORT, "http"))
check("non-Proxy text cannot qualify a route", not matches({"Web": {ORIGIN: {"Note": f"http://127.0.0.1:{UPSTREAM_PORT}"}}}, ORIGIN, UPSTREAM_PORT, "http"))

scheme_scope = {
    "Request": object,
    "urlsplit": urlsplit,
    "RDT_PUBLIC_URL": "",
    "_request_host": lambda request: request.headers.get("host", ""),
    "_host_name": lambda host: (urlsplit("//" + str(host)).hostname or "").lower().rstrip("."),
}
exec(compile(ast.Module(body=[functions["_request_scheme"]], type_ignores=[]), str(server), "exec"), scheme_scope)
get_scheme = scheme_scope["_request_scheme"]

def scheme_for(host, forwarded, actual="http", public_url=""):
    scheme_scope["RDT_PUBLIC_URL"] = public_url
    headers = {"host": host}
    if forwarded:
        headers["x-forwarded-proto"] = forwarded
    request = SimpleNamespace(headers=headers, url=SimpleNamespace(scheme=actual))
    return get_scheme(request)

check("Tailscale hostname remains HTTPS", scheme_for("machine.ts.net:8446", "http") == "https")
check("configured custom HTTPS origin remains HTTPS", scheme_for("remote.example:8446", "http", public_url="https://remote.example") == "https")
check("untrusted forwarded HTTPS header ignored", scheme_for("attacker.example:8446", "https") == "http")
check("untrusted forwarded header cannot upgrade loopback", scheme_for("127.0.0.1:8888", "https") == "http")
check("direct HTTPS request scheme preserved", scheme_for("127.0.0.1:8888", "", actual="https") == "https")
