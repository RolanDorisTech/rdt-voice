#!/usr/bin/env bash
set -euo pipefail

if (($# != 1)); then
  printf 'Usage: %s ELF_EXECUTABLE\n' "${0##*/}" >&2
  exit 2
fi

BINARY="$1"
if [[ ! -f "$BINARY" || -L "$BINARY" ]]; then
  printf 'STOP: ELF executable is missing, not a regular file, or a symlink: %s\n' "$BINARY" >&2
  exit 2
fi

for tool in patchelf readelf grep; do
  command -v "$tool" >/dev/null 2>&1 || {
    printf 'STOP: required private RPATH tool is missing: %s\n' "$tool" >&2
    exit 2
  }
done

PRIVATE_RPATH='$ORIGIN/../lib'
patchelf --force-rpath --set-rpath "$PRIVATE_RPATH" "$BINARY"

ACTUAL_RPATH="$(patchelf --print-rpath "$BINARY")"
if [[ "$ACTUAL_RPATH" != "$PRIVATE_RPATH" ]]; then
  printf 'STOP: patchelf produced the wrong private RPATH.\nExpected: %s\nActual:   %s\n' \
    "$PRIVATE_RPATH" "$ACTUAL_RPATH" >&2
  exit 1
fi

DYNAMIC="$(readelf -d "$BINARY")"
printf '%s\n' "$DYNAMIC"

if ! grep -Fq '(RPATH)' <<<"$DYNAMIC" ||
   ! grep -Fq "[$PRIVATE_RPATH]" <<<"$DYNAMIC"; then
  printf 'STOP: ELF does not contain the exact required private DT_RPATH: %s\n' "$PRIVATE_RPATH" >&2
  exit 1
fi

if grep -Fq '(RUNPATH)' <<<"$DYNAMIC"; then
  printf 'STOP: DT_RUNPATH is not accepted; DT_RPATH is required.\n' >&2
  exit 1
fi

printf 'PRIVATE_FFMPEG_ELF_RPATH=%s\n' "$ACTUAL_RPATH"
