#!/bin/zsh
set -euo pipefail
zsh --version
rehash

export FORCE_COLOR=1
export CLICOLOR_FORCE=1
export PY_COLORS=1
export CARGO_TERM_COLOR=always
export RUST_LOG_STYLE=always
unset NO_COLOR
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$HOME/.local/bin:$HOME/.local/sbin:$HOME/.cache/rdt-connect-linux-qa-py311/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:$PATH"
export GIT_PAGER=cat
export PAGER=cat
rehash

SCRIPT_PATH="${0:A}"
SCRIPT_DIR="${SCRIPT_PATH:h}"
ROOT="${SCRIPT_DIR:h}"
MARKER="$(< "$ROOT/scripts/build-id-sequence.txt")"
REQ="$ROOT/scripts/requirements-dmgbuild.txt"
TOOL_ROOT="$ROOT/build/dmg-custom-tooling-$MARKER"
VENV="$TOOL_ROOT/dmgbuild-venv"
DMGBUILD_BIN="$VENV/bin/dmgbuild"

[[ "$MARKER" == [0-9A-Z][0-9A-Z][0-9A-Z][0-9A-Z] ]] || {
    printf 'STOP: invalid build marker: %s\n' "$MARKER" >&2
    exit 1
}
[[ -f "$REQ" ]] || { printf 'STOP: pinned requirements file missing: %s\n' "$REQ" >&2; exit 1; }

mkdir -p "$TOOL_ROOT"

if [[ ! -x "$VENV/bin/python" ]]; then
    [[ ! -e "$VENV" ]] || {
        printf 'STOP: incomplete existing tooling environment will not be overwritten: %s\n' "$VENV" >&2
        exit 1
    }

    BASE_PYTHON="$(python3 - <<'PY'
from pathlib import Path
import os
import subprocess
import sys

home = Path.home()
candidates = [
    "/opt/homebrew/bin/python3.16",
    "/opt/homebrew/bin/python3.15",
    "/opt/homebrew/bin/python3.14",
    "/opt/homebrew/bin/python3.13",
    "/opt/homebrew/bin/python3.12",
    "/opt/homebrew/bin/python3.11",
    str(home / ".cache/rdt-connect-linux-qa-py311/bin/python"),
    "/opt/homebrew/bin/python3",
    "/usr/local/bin/python3",
    "/usr/bin/python3",
    "/Library/Developer/CommandLineTools/usr/bin/python3",
]

for candidate in candidates:
    path = Path(candidate)
    if not path.is_file() or not os.access(path, os.X_OK):
        continue
    check = subprocess.run(
        [
            str(path),
            "-c",
            "import platform,sys; "
            "print(platform.system()); "
            "print('.'.join(map(str,sys.version_info[:3])))",
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if check.returncode != 0:
        continue
    lines = check.stdout.splitlines()
    if len(lines) != 2 or lines[0] != "Darwin":
        continue
    try:
        version = tuple(int(part) for part in lines[1].split("."))
    except ValueError:
        continue
    if version >= (3, 11):
        print(path)
        break
else:
    print(
        "No usable macOS Python 3.11+ interpreter was found.",
        file=sys.stderr,
    )
    raise SystemExit(1)
PY
)"
    printf 'Creating isolated dmgbuild environment with: %s\n' "$BASE_PYTHON"
    "$BASE_PYTHON" -m venv "$VENV"
else
    printf 'Reusing existing isolated tooling environment: %s\n' "$VENV"
fi

"$VENV/bin/python" -c \
    'import platform,sys; assert platform.system()=="Darwin"; assert sys.version_info >= (3,11), sys.version'
"$VENV/bin/python" -m pip install --disable-pip-version-check --requirement "$REQ"
"$DMGBUILD_BIN" --version
"$DMGBUILD_BIN" --help

"$VENV/bin/python" - <<'PY'
from importlib.metadata import version
import platform
import sys

assert platform.system() == "Darwin"
assert sys.version_info >= (3, 11)
actual = version("dmgbuild")
assert actual == "2.0.0", f"expected dmgbuild 2.0.0, found {actual}"
print(f"PASS: macOS tooling environment uses Python {sys.version.split()[0]}.")
print(f"PASS: pinned dmgbuild version {actual}.")
PY

printf 'DMGBUILD_BIN=%s\n' "$DMGBUILD_BIN"
