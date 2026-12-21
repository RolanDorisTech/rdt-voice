#!/usr/bin/env bash
set -euo pipefail

# RDT_PLATFORM_VALIDATOR_PYTHONPATH
# Make backend hardware modules importable in every test-discovery subprocess,
# regardless of the caller's interactive-shell environment or working directory.
RDT_PLATFORM_VALIDATOR_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RDT_PLATFORM_VALIDATOR_ROOT="$(cd -- "${RDT_PLATFORM_VALIDATOR_SCRIPT_DIR}/../.." && pwd)"
export PYTHONPATH="${RDT_PLATFORM_VALIDATOR_ROOT}/backend/whisper_cpp:${RDT_PLATFORM_VALIDATOR_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"


ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

PY312="${PYTHON312:-}"
if [[ -z "$PY312" ]]; then
  if command -v python3.12 >/dev/null 2>&1; then
    PY312="$(command -v python3.12)"
  elif [[ -x "$HOME/.local/bin/python3.12" ]]; then
    PY312="$HOME/.local/bin/python3.12"
  else
    echo "STOP: Python 3.12 required; set PYTHON312=/path/to/python3.12"
    exit 2
  fi
fi

PY312_VERSION="$("$PY312" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')"
[[ "$PY312_VERSION" == 3.12.* ]] || {
  echo "STOP: expected Python 3.12, found $PY312_VERSION"
  exit 2
}

# Include runtime and test dependencies in the cached virtualenv identity.
REQ_HASH="$("$PY312" -c 'import hashlib,pathlib; paths=(pathlib.Path("backend/linux/requirements-linux.txt"),pathlib.Path("backend/linux/requirements-test.txt")); h=hashlib.sha256(); [h.update(p.name.encode()+bytes([0])+p.read_bytes()+bytes([0])) for p in paths]; print(h.hexdigest()[:16])')"

CACHE="${RDT_TEST_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/rdt-connect/test-envs}"
VENV="$CACHE/linux-py${PY312_VERSION}-${REQ_HASH}"
mkdir -p "$CACHE"

if [[ ! -x "$VENV/bin/python" ]]; then
  echo "Creating cached Linux test environment: Python $PY312_VERSION"
  "$PY312" -m venv "$VENV"
fi

if [[ ! -f "$VENV/.requirements-${REQ_HASH}" ]]; then
  echo "Installing pinned Linux test requirements ($REQ_HASH)"
  "$VENV/bin/python" -m pip install --disable-pip-version-check \
    -r backend/linux/requirements-linux.txt \
    -r backend/linux/requirements-test.txt
  : > "$VENV/.requirements-${REQ_HASH}"
else
  echo "Reusing cached Linux test environment ($REQ_HASH)"
fi

failures=0
run_suite() {
  local label="$1"
  shift
  echo
  echo "===== $label ====="
  if "$@"; then
    echo "PASS: $label"
  else
    local rc=$?
    echo "FAIL: $label (exit $rc)"
    failures=$((failures + 1))
  fi
}

echo
echo "===== Generate and verify embedded Dev13/R99 resources ====="
if "$VENV/bin/python" rdt_connect/scripts/generate-embedded-rdt-voice.py --repo-root "$ROOT"; then
  echo "PASS: embedded RDT Voice resources generated before resource-dependent tests"
else
  rc=$?
  echo "FAIL: embedded RDT Voice resource generation (exit $rc)"
  failures=$((failures + 1))
fi

echo
echo "===== Platform shared notice merge contracts ====="
if "$VENV/bin/python" -m unittest discover -s backend/whisper_cpp/tests -p test_platform_shared_notice_merge.py -v; then
  echo "PASS: Platform shared notice merge contracts"
else
  rc=$?
  echo "FAIL: Platform shared notice merge contracts (exit $rc)"
  failures=$((failures + 1))
fi

run_suite "Whisper / hardware / release contracts" \
  "$VENV/bin/python" -m unittest discover -s backend/whisper_cpp/tests -p 'test_*.py' -v

run_suite "Linux backend / packaging contracts" \
  "$VENV/bin/python" -m unittest discover -s backend/linux/tests -p 'test_*.py' -v

run_suite "Windows backend / installer contracts" \
  "$VENV/bin/python" -m unittest discover -s backend/windows/tests -p 'test_*.py' -v

run_suite "Connect / localization / desktop contracts" \
  bash -c 'cd rdt_connect && exec "$1" -m unittest discover -s scripts -p "test_*.py" -v' _ "$VENV/bin/python"

run_suite "Platform build-stamping contract" \
  node rdt_connect/scripts/test-platform-build-stamping.cjs

run_suite "Windows/Linux platform language and behavior contract" \
  node rdt_connect/scripts/test-platform-hardware-ux-contract.cjs
run_suite "Windows/Linux all-locale localization contract" \
  node rdt_connect/scripts/test-windows-linux-localization-contract.cjs

if command -v actionlint >/dev/null 2>&1; then
  # These two SC2016 notices are intentional literal quoting in Linux updater signing preflight.
  run_suite "GitHub workflow lint" \
    actionlint -ignore 'SC2016:info:(64:10|79:8): Expressions don' -ignore 'unexpected key "queue" for "concurrency" section' -ignore 'property "workflow_(ref|sha|repository|file_path)" is not defined in object type' .github/workflows/*.yml
elif [[ "${RDT_REQUIRE_ACTIONLINT:-0}" == "1" ]]; then
  echo "FAIL: CI requires actionlint, but it is not installed" >&2
  failures=$((failures + 1))
else
  echo "SKIP: actionlint not installed (local optional check)"
fi

if command -v gh >/dev/null 2>&1 && gh actions-lock --help >/dev/null 2>&1; then
  run_suite "Pinned GitHub Actions lock" gh actions-lock --verify
elif [[ "${RDT_REQUIRE_ACTIONS_LOCK:-0}" == "1" ]]; then
  echo "FAIL: CI requires gh-actions-lock, but it is not installed" >&2
  failures=$((failures + 1))
else
  echo "SKIP: gh-actions-lock not installed (local optional check)"
fi

run_suite "Staged and unstaged patch hygiene" bash -c 'git diff --check && git diff --cached --check'

echo
if (( failures )); then
  echo "FAILED: $failures validation group(s)."
  exit 1
fi
echo "PASS: all available platform contract checks."
