#!/usr/bin/env bash
set -euo pipefail

SOURCE="${1:?Usage: sync-rdt-voice-site.sh <canonical-alpha> <site-directory>}"
DEST="${2:?Usage: sync-rdt-voice-site.sh <canonical-alpha> <site-directory>}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
VALIDATOR="$SCRIPT_DIR/validate-rdt-voice-pages.py"

test -d "$SOURCE"
test -f "$VALIDATOR"

SOURCE_REAL="$(cd "$SOURCE" && pwd -P)"
mkdir -p "$DEST"
DEST_REAL="$(cd "$DEST" && pwd -P)"

if [[ "$SOURCE_REAL" == "$DEST_REAL" ]]; then
    echo "STOP: Source and destination resolve to the same directory."
    exit 2
fi

if [[ "$(basename "$DEST_REAL")" != "site" ]]; then
    echo "STOP: Destination must be the tracked site/ directory."
    exit 2
fi

inventory() {
    python3 - "$1" <<'PY'
import hashlib
import sys
from pathlib import Path

root = Path(sys.argv[1])
excluded_suffixes = (
    ".tmp", ".temp", ".swp", ".swo", ".bak", ".orig", ".rej", "~"
)

for path in sorted(root.rglob("*")):
    if not path.is_file():
        continue

    relative = path.relative_to(root)
    name = path.name

    if (
        name == ".DS_Store"
        or any(p.startswith(".private-browsing-i18n-backup-")
               for p in relative.parts)
        or name.endswith(excluded_suffixes)
        or name.startswith(".#")
    ):
        continue

    print(
        hashlib.sha256(path.read_bytes()).hexdigest(),
        relative.as_posix(),
        sep="  "
    )
PY
}

echo "========== VALIDATE CANONICAL ALPHA =========="
python3 "$VALIDATOR" "$SOURCE"

echo
echo "========== CHECK DESTINATION-ONLY FILES =========="
python3 - "$SOURCE" "$DEST" <<'PY'
import sys
from pathlib import Path

excluded_suffixes = (
    ".tmp", ".temp", ".swp", ".swo", ".bak", ".orig", ".rej", "~"
)

def inventory(root):
    result = set()
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        name = path.name
        if (
            name == ".DS_Store"
            or any(p.startswith(".private-browsing-i18n-backup-")
                   for p in relative.parts)
            or name.endswith(excluded_suffixes)
            or name.startswith(".#")
        ):
            continue
        result.add(relative.as_posix())
    return result

source, destination = map(Path, sys.argv[1:])
extras = sorted(inventory(destination) - inventory(source))

if extras:
    print("STOP: site/ has files absent from canonical Alpha.")
    print("Review these before changing the production source:")
    for name in extras:
        print(f"  {name}")
    raise SystemExit(2)

print("PASS: No unexpected destination-only files.")
PY

echo
echo "========== CHECK DESTINATION METADATA BEFORE SYNC =========="
python3 "$VALIDATOR" "$DEST" --require-clean

echo
echo "========== SYNC CANONICAL ALPHA INTO site/ =========="
echo "Excluded: .DS_Store, private locale backups, temporary and editor files."
echo "No destructive --delete option is used."

rsync -a --checksum --itemize-changes \
    --exclude='.DS_Store' \
    --exclude='.private-browsing-i18n-backup-*' \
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
echo "========== VALIDATE PUBLISHED SITE =========="
python3 "$VALIDATOR" "$DEST" --require-clean

echo
echo "========== VERIFY EXACT SOURCE/SITE PARITY =========="
if ! diff -u <(inventory "$SOURCE_REAL") <(inventory "$DEST_REAL"); then
    echo "FAIL: site/ does not exactly match canonical Alpha."
    exit 1
fi

echo "PASS: site/ byte-for-byte matches canonical Alpha."
