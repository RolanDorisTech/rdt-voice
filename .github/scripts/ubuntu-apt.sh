#!/usr/bin/env bash
# RDT shared Ubuntu APT entry point.
#
# Filter only packages.microsoft.com from a temporary APT source view.
# Preserve Ubuntu mirrors, NVIDIA/CUDA repositories, Signed-By keyrings,
# system APT configuration, and normal repository signature verification.
# Original runner/container source files are never modified.
set -euo pipefail

if [[ "$#" -lt 1 ]]; then
  echo "Usage: ubuntu-apt.sh <apt-get arguments...>" >&2
  exit 64
fi

APT_ETC_DIR="${RDT_APT_ETC_DIR:-/etc/apt}"
APT_TMP_ROOT="${RDT_APT_TMP_ROOT:-${TMPDIR:-/tmp}}"
APT_GET_BIN="${RDT_APT_GET_BIN:-apt-get}"
SOURCE_PARTS_DIR="$APT_ETC_DIR/sources.list.d"

if [[ ! -d "$APT_ETC_DIR" ]]; then
  echo "STOP: APT configuration directory is missing: $APT_ETC_DIR" >&2
  exit 2
fi

mkdir -p "$APT_TMP_ROOT"
WORK_DIR="$(mktemp -d "${APT_TMP_ROOT%/}/rdt-apt-sources.XXXXXX")"
trap 'rm -rf -- "$WORK_DIR"' EXIT

FILTERED_MAIN="$WORK_DIR/sources.list"
FILTERED_PARTS="$WORK_DIR/sources.list.d"
mkdir -p "$FILTERED_PARTS"
: > "$FILTERED_MAIN"

if [[ -f "$APT_ETC_DIR/sources.list" ]]; then
  awk 'index($0, "packages.microsoft.com") == 0 { print }' \
    "$APT_ETC_DIR/sources.list" > "$FILTERED_MAIN"
fi

shopt -s nullglob
SOURCE_FILES=(
  "$SOURCE_PARTS_DIR"/*.list
  "$SOURCE_PARTS_DIR"/*.sources
)

for source in "${SOURCE_FILES[@]}"; do
  [[ -f "$source" ]] || continue
  destination="$FILTERED_PARTS/${source##*/}"

  case "$source" in
    *.list)
      # One-line APT format: omit only Microsoft-hosted entries.
      awk 'index($0, "packages.microsoft.com") == 0 { print }' \
        "$source" > "$destination"
      ;;
    *.sources)
      # Deb822 format: omit Microsoft stanzas, retaining every other stanza
      # in the same file (including independent CUDA/vendor source stanzas).
      awk '
        BEGIN { RS = ""; ORS = "\n\n" }
        index($0, "packages.microsoft.com") == 0 { print }
      ' "$source" > "$destination"
      ;;
  esac

  if [[ ! -s "$destination" ]]; then
    rm -f -- "$destination"
  fi
done

if grep -RIFq -- 'packages.microsoft.com' "$FILTERED_MAIN" "$FILTERED_PARTS"; then
  echo "STOP: Microsoft APT source survived temporary source filtering." >&2
  exit 3
fi

if ! grep -RIEq -- \
  '^[[:space:]]*(deb(-src)?[[:space:]]|Types:[[:space:]]*deb([[:space:]]|$))' \
  "$FILTERED_MAIN" "$FILTERED_PARTS"; then
  echo "STOP: no active signed APT package sources remain after filtering." >&2
  exit 4
fi

if ! command -v "$APT_GET_BIN" >/dev/null 2>&1 && [[ ! -x "$APT_GET_BIN" ]]; then
  echo "STOP: apt-get executable is unavailable: $APT_GET_BIN" >&2
  exit 5
fi

printf '%s\n' \
  "RDT APT: using temporary source configuration; Microsoft feed excluded; original sources unchanged."

"$APT_GET_BIN" \
  -o "Dir::Etc::sourcelist=$FILTERED_MAIN" \
  -o "Dir::Etc::sourceparts=$FILTERED_PARTS" \
  -o "Acquire::Retries=3" \
  -o "Acquire::http::Timeout=30" \
  -o "Acquire::https::Timeout=30" \
  "$@"
