#!/usr/bin/env bash
set -euo pipefail

SOURCE="${1:-$HOME/dev/rdt-voice/alpha_testing}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd -P)"
VALIDATOR="$SCRIPT_DIR/validate-rdt-voice-pages.py"
EXPECTED_SOURCE="$(cd "$HOME/dev/rdt-voice/alpha_testing" && pwd -P)"
EXPECTED_DEST="$REPO_ROOT/site"

[[ -d "$SOURCE" && -f "$VALIDATOR" ]] || {
  echo "STOP: canonical Alpha or validator missing."
  exit 2
}
SOURCE_REAL="$(cd "$SOURCE" && pwd -P)"
[[ "$SOURCE_REAL" == "$EXPECTED_SOURCE" ]] || {
  echo "STOP: only canonical Alpha may be synchronized."
  exit 2
}
mkdir -p "$EXPECTED_DEST"
DEST_REAL="$(cd "$EXPECTED_DEST" && pwd -P)"

inventory_check() {
  python3 - "$SOURCE_REAL" "$DEST_REAL" "$1" <<'PY_INVENTORY'
import hashlib
import sys
from pathlib import Path

source, destination = map(Path, sys.argv[1:3])
mode = sys.argv[3]
excluded_dirs = {
    ".git", "node_modules", "__pycache__", ".cache", ".wrangler", "build",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "__MACOSX",
}
suffixes = (".tmp", ".temp", ".swp", ".swo", ".bak", ".orig", ".rej", "~")

def excluded(relative):
    return any(
        part == ".DS_Store"
        or part in excluded_dirs
        or part.startswith(".private-browsing-i18n-backup-")
        or part.startswith(".#")
        or part.endswith(suffixes)
        for part in relative.parts
    )

def inventory(root):
    result = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if excluded(relative):
            continue
        if path.is_symlink():
            raise SystemExit(f"STOP: symlink not permitted: {relative}")
        if path.is_file():
            result[relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result

src, dst = inventory(source), inventory(destination)
extras = sorted(set(dst) - set(src))
if extras:
    print("STOP: destination-only files found; none were deleted:")
    for name in extras[:25]:
        print(" ", name)
    raise SystemExit(2)
if mode == "parity" and src != dst:
    missing = sorted(set(src) - set(dst))
    changed = sorted(name for name in set(src) & set(dst) if src[name] != dst[name])
    print("Missing:", ", ".join(missing[:12]))
    print("Changed:", ", ".join(changed[:12]))
    raise SystemExit("FAIL: source/site SHA-256 parity mismatch.")
print(f"PASS: {len(src)} canonical deployable files inventoried.")
PY_INVENTORY
}

[[ "$DEST_REAL" == "$EXPECTED_DEST" ]] || {
  echo "STOP: destination must be this repository's site/."
  exit 2
}

echo "========== VALIDATE CANONICAL ALPHA =========="
python3 "$VALIDATOR" "$SOURCE_REAL"

echo
echo "========== CHECK EXISTING PRODUCTION DESTINATION =========="
python3 "$VALIDATOR" "$DEST_REAL" --require-clean
inventory_check subset

echo
echo "========== SYNC ALPHA INTO site/ =========="
echo "No destructive --delete. Unexpected destination-only files stop the sync."

rsync -a --checksum --itemize-changes \
  --exclude='.DS_Store' \
  --exclude='.wrangler/' \
  --exclude='build/' \
  --exclude='.private-browsing-i18n-backup-*/' \
  --exclude='.git/' \
  --exclude='node_modules/' \
  --exclude='__pycache__/' \
  --exclude='.cache/' \
  --exclude='.pytest_cache/' \
  --exclude='.mypy_cache/' \
  --exclude='.ruff_cache/' \
  --exclude='__MACOSX/' \
  --exclude='*.tmp' \
  --exclude='*.temp' \
  --exclude='*.swp' \
  --exclude='*.swo' \
  --exclude='*.bak' \
  --exclude='*.orig' \
  --exclude='*.rej' \
  --exclude='*~' \
  --exclude='.#*' \
  "${SOURCE_REAL%/}/" "${DEST_REAL%/}/"

echo
echo "========== VALIDATE CLEAN PRODUCTION SITE =========="
python3 "$VALIDATOR" "$DEST_REAL" --require-clean

echo
echo "========== VERIFY EXACT SHA-256 PARITY =========="
inventory_check parity
echo "PASS: site/ exactly matches canonical Alpha's deployable files."
