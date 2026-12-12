#!/usr/bin/env bash
set -euo pipefail

MODE="executable"
if (($# == 1)); then
  BINARY="$1"
elif (($# == 2)) && [[ "$1" == "--library" ]]; then
  MODE="shared-library"
  BINARY="$2"
else
  printf 'Usage: %s [--library] ELF_FILE\n' "${0##*/}" >&2
  exit 2
fi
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

if [[ "$MODE" == "shared-library" ]]; then
  ELF_HEADER="$(readelf -h "$BINARY")"
  if ! grep -Eq 'Type:[[:space:]]+DYN([[:space:]]|$)' <<<"$ELF_HEADER"; then
    printf 'STOP: requested shared library is not an ELF shared object: %s\n' "$BINARY" >&2
    exit 2
  fi
  INITIAL_DYNAMIC="$(readelf -d "$BINARY")"
  if ! grep -Fq '(SONAME)' <<<"$INITIAL_DYNAMIC"; then
    printf 'STOP: requested shared object has no SONAME: %s\n' "$BINARY" >&2
    exit 2
  fi
fi

if [[ "$MODE" == "shared-library" ]]; then
  PRIVATE_RPATH='$ORIGIN'
else
  PRIVATE_RPATH='$ORIGIN/../lib'
fi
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
