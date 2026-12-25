#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="${1:-$(cd "$PROJECT_DIR/.." && pwd)}"
REPO_ROOT="$(cd "$REPO_ROOT" && pwd)"

: "${RDT_BUILD_ID:?RDT_BUILD_ID must be set by build-macos-with-marker.sh}"

if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
  echo "ERROR: custom Connect MLX resource preparation requires native Apple Silicon macOS." >&2
  exit 2
fi

if [[ "$(cat "$PROJECT_DIR/scripts/build-id-sequence.txt")" != "$RDT_BUILD_ID" ]]; then
  echo "ERROR: RDT_BUILD_ID does not match the authoritative sequence file." >&2
  exit 2
fi

VOICE_WEB_SOURCE="${RDT_VOICE_WEB_SOURCE:-$HOME/dev/rdt-voice/alpha_testing}"
BUILD_PY="${RDT_BUILD_PYTHON:-$HOME/dev/rdt-secure/servers/whisper/.venv/bin/python}"
QA_PY="${RDT_QA_PYTHON:-$HOME/.cache/rdt-connect-linux-qa-py311/bin/python}"

for required in \
  "$VOICE_WEB_SOURCE/index.html" \
  "$VOICE_WEB_SOURCE/worker.js" \
  "$VOICE_WEB_SOURCE/models.manifest.json" \
  "$VOICE_WEB_SOURCE/locales" \
  "$BUILD_PY" \
  "$QA_PY" \
  "$REPO_ROOT/backend/apple/server.py" \
  "$REPO_ROOT/backend/rdt_model_lock.json"; do
  if [[ ! -e "$required" ]]; then
    echo "ERROR: required custom build input is missing: $required" >&2
    exit 3
  fi
done

VOICE_WEB_SOURCE="$(cd "$VOICE_WEB_SOURCE" && pwd)"
BUILD_PY="$(cd "$(dirname "$BUILD_PY")" && pwd)/$(basename "$BUILD_PY")"

"$BUILD_PY" - <<'PY'
import importlib.metadata
import importlib.util
import platform
import sys

required = (
    "mlx_whisper", "mlx", "fastapi", "uvicorn", "numpy",
    "multipart", "qrcode", "imageio_ffmpeg", "PyInstaller",
)
missing = [name for name in required if importlib.util.find_spec(name) is None]
print(f"Build Python: {sys.executable}")
print(f"Python: {sys.version.split()[0]} / {platform.machine()}")
if missing:
    raise SystemExit("Missing required build modules: " + ", ".join(missing))
version = importlib.metadata.version("mlx-whisper")
print("mlx-whisper:", version)
if version != "0.4.3":
    raise SystemExit("Expected mlx-whisper==0.4.3")
if platform.machine() != "arm64":
    raise SystemExit("Build Python must be native arm64")
PY

RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$"
CANDIDATE_ROOT="$PROJECT_DIR/build/rdt-connect-${RDT_BUILD_ID}-fresh-resource-stage-$RUN_ID"

if [[ -e "$CANDIDATE_ROOT" || -L "$CANDIDATE_ROOT" ]]; then
  echo "ERROR: candidate staging root already exists; preserving it: $CANDIDATE_ROOT" >&2
  exit 4
fi

mkdir -p "$PROJECT_DIR/build"

export RDT_MACOS_BUILD_STAGING_ROOT="$CANDIDATE_ROOT"
export RDT_VOICE_WEB_SOURCE="$VOICE_WEB_SOURCE"
export RDT_BUILD_PYTHON="$BUILD_PY"
export RDT_VOICE_BUNDLE_VERSION="${RDT_VOICE_BUNDLE_VERSION:-alpha-testing-current}"

NEXT_RESOURCES="$CANDIDATE_ROOT/desktop-resources-new"
STAGED_SERVER="$CANDIDATE_ROOT/desktop-backend-stage/server.py"
BACKEND="$NEXT_RESOURCES/rdt_voice_backend/rdt_voice_backend"
PROVENANCE="$SCRIPT_DIR/verify-macos-backend-provenance.py"
PATCHER="$SCRIPT_DIR/patch_desktop_backend.py"
RUNTIME_TEST="$SCRIPT_DIR/test-hush-frozen-backend-runtime.py"

echo "========== CUSTOM DMG FRESH RESOURCE PREPARATION =========="
echo "Voice source: $RDT_VOICE_WEB_SOURCE"
echo "Connect Apple backend: $REPO_ROOT/backend/apple/server.py"
echo "Candidate root: $CANDIDATE_ROOT"
echo "Connect build marker: $RDT_BUILD_ID"

echo
echo "========== PRESERVATION-SAFE V70 + BACKEND STAGING =========="
/bin/bash "$SCRIPT_DIR/prepare-macos-bundle-preserve.sh" "$REPO_ROOT"

for required in \
  "$NEXT_RESOURCES/rdt_voice_web/index.html" \
  "$NEXT_RESOURCES/rdt_voice_web/worker.js" \
  "$NEXT_RESOURCES/rdt_voice_web_manifest.json" \
  "$STAGED_SERVER" \
  "$BACKEND" \
  "$NEXT_RESOURCES/rdt_voice_backend/rdt_connect_backend_provenance.json"; do
  if [[ ! -s "$required" ]]; then
    echo "ERROR: preserved candidate is incomplete: $required" >&2
    exit 5
  fi
done

echo
echo "========== VERIFY EXACT STAGED VOICE V70 =========="
"$BUILD_PY" - \
  "$NEXT_RESOURCES/rdt_voice_web" \
  "$NEXT_RESOURCES/rdt_voice_web_manifest.json" <<'PY'
import hashlib
import json
import pathlib
import sys

web = pathlib.Path(sys.argv[1])
manifest_path = pathlib.Path(sys.argv[2])

expected_build = "dev13-alpha-r99-v70-settings-modal-scroll-hush-flicker-20261225-015246-babb97ec0b"
expected = {
    "index.html": "29bc30e67bfe2f4e3a82e599dfd1ec5e11dee5be2709a86423cae17b48202eae",
    "worker.js": "cc9e04bb86b0c3043f30b5adbae05ad28241862ce5e6ba0f298a1218f770f787",
    "models.manifest.json": "85d95a3de65e1824b3ca1882d75be8a6afd5a73b6182cc09fba45a7a1731c8d7",
}

def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

html = (web / "index.html").read_text(encoding="utf-8")
if html.count(expected_build) != 4:
    raise SystemExit("STOP: staged HTML is not the exact frozen V70 identity.")

manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
if manifest.get("source_build_label") != expected_build:
    raise SystemExit("STOP: candidate manifest does not identify exact Voice V70.")

alpha = manifest.get("alpha_source_files")
support = manifest.get("connect_support_files")
if not isinstance(alpha, dict) or len(alpha) != 65:
    raise SystemExit("STOP: candidate manifest does not contain 65 Alpha source pins.")
if not isinstance(support, dict) or len(support) != 7:
    raise SystemExit("STOP: candidate manifest does not contain seven Connect support pins.")
if manifest.get("alpha_locale_file_count") != 52:
    raise SystemExit("STOP: candidate manifest locale count is not 52.")

for relative, expected_sha in expected.items():
    if alpha.get(relative) != expected_sha:
        raise SystemExit(f"STOP: candidate manifest has a wrong V70 source pin for {relative}.")

for relative in ("index.html", "worker.js", "models.manifest.json"):
    if not (web / relative).is_file():
        raise SystemExit(f"STOP: staged V70 file is missing: {relative}")

print("PASS: exact V70 identity is present four times.")
print("PASS: manifest source label, 65-file inventory and all 52 locales are pinned.")
print("PASS: exact frozen HTML, worker and model-manifest source hashes are pinned.")
print("PASS: seven Connect support pins remain present.")
PY

echo
echo "========== VERIFY EXISTING R99 STAGING CONTRACT =========="
echo "The preservation-safe packager has already run verify-alpha-r99-staging.py."
echo "The exact V70 gate above is stricter and runs before promotion."

echo
echo "========== VERIFY STAGED BACKEND PROVENANCE =========="
"$BUILD_PY" "$PROVENANCE" verify \
  --resource-dir "$NEXT_RESOURCES/rdt_voice_backend" \
  --source "$REPO_ROOT/backend/apple/server.py" \
  --patcher "$PATCHER"

echo
echo "========== VERIFY STAGED HUSH SOURCE CONTRACT =========="
"$BUILD_PY" "$SCRIPT_DIR/test-hush-private-mode-contract.py" \
  --staged-server "$STAGED_SERVER"

echo
echo "========== VERIFY FROZEN CANDIDATE BACKEND RUNTIME =========="
"$QA_PY" "$RUNTIME_TEST" "$BACKEND"

echo
echo "========== GUARDED RESOURCE PROMOTION =========="
echo "The existing live resource set will be backed up intact to:"
echo "  $CANDIDATE_ROOT/desktop-resources-old"
echo "Promotion uses the existing guarded backup/rollback path."

RDT_BUILD_ID="$RDT_BUILD_ID" \
RDT_PROMOTE_STAGED_ONLY=1 \
RDT_MACOS_BUILD_STAGING_ROOT="$CANDIDATE_ROOT" \
RDT_VOICE_WEB_SOURCE="$VOICE_WEB_SOURCE" \
RDT_BUILD_PYTHON="$BUILD_PY" \
RDT_VOICE_BUNDLE_VERSION="$RDT_VOICE_BUNDLE_VERSION" \
/bin/bash "$SCRIPT_DIR/prepare-macos-bundle.sh" "$REPO_ROOT"

echo
echo "========== VERIFY PROMOTED CONNECT RESOURCES =========="
/usr/bin/env -u RDT_VOICE_WEB_SOURCE node "$SCRIPT_DIR/check-embedded-rdt-voice.mjs"

"$BUILD_PY" "$PROVENANCE" verify \
  --resource-dir "$PROJECT_DIR/src-tauri/resources/rdt_voice_backend" \
  --source "$REPO_ROOT/backend/apple/server.py" \
  --patcher "$PATCHER"

"$QA_PY" "$RUNTIME_TEST" \
  "$PROJECT_DIR/src-tauri/resources/rdt_voice_backend/rdt_voice_backend"

echo
echo "PASS: V70 resources staged, verified and guarded-promoted."
echo "Candidate stage and prior-resource backup retained:"
echo "  $CANDIDATE_ROOT"
echo "  $CANDIDATE_ROOT/desktop-resources-old"
