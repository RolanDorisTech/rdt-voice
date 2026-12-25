#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$PROJECT_DIR/.." && pwd)"
RESOURCES="$PROJECT_DIR/src-tauri/resources"
RUST_MAIN="$PROJECT_DIR/src-tauri/src/main.rs"
PACKAGE="$PROJECT_DIR/package.json"
LOCKFILE="$PROJECT_DIR/package-lock.json"
PYTHON="$HOME/.cache/rdt-connect-linux-qa-py311/bin/python"

EXPECTED_BUILD_ID="1D54"
EXPECTED_BACKEND_SHA="beac3e869f99a1e17fdb3427d3326ef39b30189260539cdef85fb215ae3ce4b"
EXPECTED_WEB_MANIFEST_SHA="c746de7a945b732f5cc45a1b556b0a277da1d09af99ab16b887f2f0d61e9121d"

APP_ROOT="/Applications/RDT Connect.app"
PAGES_URL="https://rolandoristech.github.io/rdt-voice/"

die() {
    printf 'STOP: %s\n' "$*" >&2
    exit 1
}

printf '\n========== VERIFY THE PROMOTED BACKEND ACTUALLY USED BY TAURI DEV ==========\n'

[[ -x "$PYTHON" ]] || die "QA Python missing."
[[ -d "$RESOURCES/rdt_voice_backend" ]] || die "Promoted backend directory missing."
[[ -x "$RESOURCES/rdt_voice_backend/rdt_voice_backend" ]] || die "Promoted frozen backend is not executable."
[[ -f "$RESOURCES/rdt_voice_web/index.html" ]] || die "Promoted Voice web index missing."
[[ -f "$RESOURCES/rdt_voice_web_manifest.json" ]] || die "Promoted Voice manifest missing."
[[ -f "$RUST_MAIN" ]] || die "Tauri Rust source missing."
[[ -f "$PACKAGE" && -f "$LOCKFILE" ]] || die "Node package files missing."

BUILD_ID="$(tr -d '[:space:]' < "$PROJECT_DIR/scripts/build-id-sequence.txt")"
[[ "$BUILD_ID" == "$EXPECTED_BUILD_ID" ]] || die "Unexpected source build identity: $BUILD_ID"

"$PYTHON" - "$RESOURCES" "$EXPECTED_BACKEND_SHA" "$EXPECTED_WEB_MANIFEST_SHA" <<'PY'
import hashlib
import sys
from pathlib import Path

root = Path(sys.argv[1])
expected_backend = sys.argv[2]
expected_manifest = sys.argv[3]

paths = {
    "frozen backend": (
        root / "rdt_voice_backend" / "rdt_voice_backend",
        expected_backend,
    ),
    "Voice manifest": (
        root / "rdt_voice_web_manifest.json",
        expected_manifest,
    ),
}

for label, (path, expected) in paths.items():
    if not path.is_file() or path.is_symlink():
        raise SystemExit(f"STOP: {label} is not a regular file: {path}")
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    print(f"{label} SHA-256: {actual}")
    if actual != expected:
        raise SystemExit(f"STOP: {label} does not match the verified candidate.")

print("PASS: source resources contain the exact promoted backend and Voice manifest.")
PY

"$PYTHON" - "$RUST_MAIN" <<'PY'
import sys
from pathlib import Path

source = Path(sys.argv[1]).read_text(encoding="utf-8")
required = (
    'PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("resources")',
    "In `tauri dev`, resources are left in the source tree.",
)
missing = [item for item in required if item not in source]
if missing:
    raise SystemExit(
        "STOP: Tauri development resource fallback changed: " + repr(missing)
    )
print("PASS: Tauri dev resolves the promoted source resources directory.")
PY

printf '\n========== VERIFY THE ACTUAL PUBLIC GITHUB PAGES CLIENT ==========\n'

"$PYTHON" - "$PAGES_URL" "$REPO_ROOT/site/index.html" <<'PY'
import hashlib
import re
import sys
import urllib.request
from pathlib import Path

url = sys.argv[1]
local_path = Path(sys.argv[2])

if not local_path.is_file():
    raise SystemExit(f"STOP: local Pages source missing: {local_path}")

request = urllib.request.Request(
    url,
    headers={"User-Agent": "RDT-Connect-Hush-Integration-Test/1.0"},
)

try:
    with urllib.request.urlopen(request, timeout=20) as response:
        status = response.status
        remote = response.read()
except Exception as error:
    raise SystemExit(f"STOP: could not fetch the live GitHub Pages client: {error}")

if status != 200:
    raise SystemExit(f"STOP: GitHub Pages returned HTTP {status}.")

local = local_path.read_bytes()
remote_text = remote.decode("utf-8", errors="replace")

print(f"Live Pages HTTP status: {status}")
print(f"Live page SHA-256: {hashlib.sha256(remote).hexdigest()}")
print(f"Local site SHA-256: {hashlib.sha256(local).hexdigest()}")
print(f"Live page matches local site byte-for-byte: {remote == local}")

required = {
    "Hush interface": "Hush",
    "server privacy capability": "private_mode_no_save",
    "private transcription field": "private_mode",
    "Hush enable path": "enableHushMode",
}

missing = [label for label, marker in required.items() if marker not in remote_text]
for label, marker in required.items():
    print(f"{label}: {'PASS' if marker in remote_text else 'MISSING'}")

if missing:
    raise SystemExit(
        "STOP: the live GitHub Pages client is missing Hush integration: "
        + ", ".join(missing)
        + ". Publish the corrected site source before testing."
    )

stamps = sorted(set(re.findall(
    r"dev13-alpha-r99-[A-Za-z0-9_-]+",
    remote_text,
)))
print("Published browser build identities:", stamps[:5])
print("PASS: the real hosted page contains Hush and server private-mode integration.")
PY

printf '\n========== CHECK DEVELOPMENT TOOLCHAIN ==========\n'

command -v npm >/dev/null 2>&1 || die "npm is unavailable."
command -v node >/dev/null 2>&1 || die "Node.js is unavailable."
command -v cargo >/dev/null 2>&1 || die "Rust/Cargo is unavailable."
command -v osascript >/dev/null 2>&1 || die "AppleScript is unavailable."

cd "$PROJECT_DIR"

printf 'Node: '
node --version
printf 'npm: '
npm --version
printf 'Cargo: '
cargo --version

if [[ ! -d "$PROJECT_DIR/node_modules" ]]; then
    printf '\nnode_modules is absent; installing the exact locked development dependencies.\n'
    npm ci --no-audit --no-fund
elif [[ ! -x "$PROJECT_DIR/node_modules/.bin/vite" ]]; then
    die "node_modules exists but Vite is missing. It was preserved; refusing to replace it automatically."
fi

[[ -x "$PROJECT_DIR/node_modules/.bin/vite" ]] || die "Vite is still missing after dependency setup."

TAURI_CLI_VERSION="$("$PYTHON" - "$LOCKFILE" <<'PY'
import json
import sys
from pathlib import Path

lock = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
entry = lock.get("packages", {}).get("node_modules/@tauri-apps/cli", {})
version = entry.get("version")
if not isinstance(version, str) or not version:
    raise SystemExit("STOP: locked @tauri-apps/cli version not found.")
print(version)
PY
)"

printf 'Locked Tauri CLI version: %s\n' "$TAURI_CLI_VERSION"

printf '\n========== ENSURE TEST PORTS ARE AVAILABLE ==========\n'

VITE_LISTENER="$(/usr/sbin/lsof -nP -t -iTCP:1420 -sTCP:LISTEN 2>/dev/null || true)"
[[ -z "$VITE_LISTENER" ]] || die "Port 1420 is already occupied by PID(s): $VITE_LISTENER"

printf '\n========== GRACEFULLY QUIT ONLY THE IDENTIFIED OLD CONNECT APP ==========\n'

LISTENER_PIDS="$(/usr/sbin/lsof -nP -t -iTCP:8888 -sTCP:LISTEN 2>/dev/null || true)"

if [[ -n "$LISTENER_PIDS" ]]; then
    [[ -d "$APP_ROOT/Contents" ]] || die "The known old app bundle is missing; refusing process changes."

    if [[ "$LISTENER_PIDS" == *$'\n'* ]]; then
        die "More than one process owns port 8888; refusing to choose a process."
    fi

    BACKEND_PID="$LISTENER_PIDS"
    BACKEND_TEXTS="$(/usr/sbin/lsof -a -p "$BACKEND_PID" -d txt -Fn 2>/dev/null || true)"

    EXPECTED_OLD_EXE="$APP_ROOT/Contents/Resources/rdt_voice_backend/rdt_voice_backend"
    [[ "$BACKEND_TEXTS" == *"$EXPECTED_OLD_EXE"* ]] || {
        printf '%s\n' "$BACKEND_TEXTS"
        die "Port 8888 is not owned by the exact previously identified installed Connect backend."
    }

    PARENT_PID="$(/bin/ps -p "$BACKEND_PID" -o ppid= | tr -d '[:space:]')"
    [[ "$PARENT_PID" =~ ^[0-9]+$ ]] || die "Could not identify old Connect manager PID."

    PARENT_TEXTS="$(/usr/sbin/lsof -a -p "$PARENT_PID" -d txt -Fn 2>/dev/null || true)"
    [[ "$PARENT_TEXTS" == *"$APP_ROOT/Contents/MacOS/"* ]] || {
        printf '%s\n' "$PARENT_TEXTS"
        die "The listener's parent is not verified as the installed RDT Connect app."
    }

    INFO_PLIST="$APP_ROOT/Contents/Info.plist"
    BUNDLE_ID="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$INFO_PLIST")"
    [[ -n "$BUNDLE_ID" ]] || die "Could not identify installed app bundle ID."

    printf 'Verified old backend PID: %s\n' "$BACKEND_PID"
    printf 'Verified app manager PID: %s\n' "$PARENT_PID"
    printf 'Requesting normal app quit: %s\n' "$BUNDLE_ID"

    /usr/bin/osascript -e "tell application id \"$BUNDLE_ID\" to quit"

    "$PYTHON" - "$BACKEND_PID" <<'PY'
import subprocess
import sys
import time

pid = sys.argv[1]
for _ in range(30):
    result = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-t", "-iTCP:8888", "-sTCP:LISTEN"],
        text=True,
        capture_output=True,
        check=False,
    )
    if pid not in result.stdout.split():
        print("PASS: old app released port 8888 through its normal quit path.")
        raise SystemExit(0)
    time.sleep(1)

raise SystemExit(
    "STOP: old backend did not exit after the graceful app quit. "
    "No forced termination was attempted."
)
PY
else
    printf 'No service currently owns port 8888.\n'
fi

REMAINING_BACKENDS="$(/usr/bin/pgrep -fl rdt_voice_backend 2>/dev/null || true)"
[[ -z "$REMAINING_BACKENDS" ]] || {
    printf '%s\n' "$REMAINING_BACKENDS"
    die "A backend process remains. No process was force-stopped."
}

REMAINING_LISTENER="$(/usr/sbin/lsof -nP -t -iTCP:8888 -sTCP:LISTEN 2>/dev/null || true)"
[[ -z "$REMAINING_LISTENER" ]] || die "Port 8888 is still occupied."

printf '\n========== OPEN THE REAL GITHUB PAGES CLIENT ==========\n'
open "$PAGES_URL"

printf '\n========== LAUNCH RDT CONNECT AGAINST PROMOTED SOURCE RESOURCES ==========\n'
printf 'Build identity: %s\n' "$EXPECTED_BUILD_ID"
printf 'Resource directory: %s\n' "$RESOURCES"
printf 'Live browser client: %s\n' "$PAGES_URL"
printf '\nThe development app will now start. Keep this terminal open.\n'
printf 'Use the app window to start the local server, then test Hush from the hosted browser page.\n\n'

if [[ -x "$PROJECT_DIR/node_modules/.bin/tauri" ]]; then
    npm run tauri -- dev
else
    npm exec --yes --package="@tauri-apps/cli@$TAURI_CLI_VERSION" -- tauri dev
fi
