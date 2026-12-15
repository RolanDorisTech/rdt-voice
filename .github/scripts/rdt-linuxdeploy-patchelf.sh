#!/usr/bin/env bash
set -euo pipefail

REAL_PATCHELF="${RDT_LINUXDEPLOY_REAL_PATCHELF:-/usr/bin/patchelf}"
if [[ ! -x "$REAL_PATCHELF" ]]; then
  printf 'RDT_LINUXDEPLOY_PATCHELF_ERROR=missing executable: %s\n' \
    "$REAL_PATCHELF" >&2
  exit 127
fi

is_private_openmp_library() {
  [[ "$1" == */rdt_voice_backend/lib/libgomp.so.1 ]]
}

trace_private_openmp() {
  local operation="$1"
  local target="$2"
  local original_rpath="$3"
  local reported_rpath="$4"
  local record

  record="RDT_LINUXDEPLOY_OPENMP_${operation}=PASS path=${target} original_rpath=${original_rpath:-<empty>} reported_rpath=${reported_rpath:-<none>}"
  printf '%s\n' "$record" >&2

  if [[ -n "${RDT_LINUXDEPLOY_PATCHELF_TRACE:-}" ]]; then
    printf '%s\n' "$record" >> "$RDT_LINUXDEPLOY_PATCHELF_TRACE"
  fi
}

# linuxdeploy skips stripping when the reported RPATH starts with '$'.
# The Ubuntu libgomp package normally has no RPATH. Report a safe marker to
# that strip heuristic only; the --set-rpath operation is intercepted below,
# so the original ELF bytes and original package SHA-256 remain unchanged.
if [[ "$#" -eq 2 && "$1" == "--print-rpath" ]]; then
  target="$2"
  if is_private_openmp_library "$target"; then
    current_rpath="$("$REAL_PATCHELF" --print-rpath "$target")" || {
      printf 'RDT_LINUXDEPLOY_PATCHELF_ERROR=libgomp_rpath_read_failed\n' >&2
      exit 1
    }
    if [[ -z "$current_rpath" ]]; then
      trace_private_openmp "PRINT_RPATH" "$target" "$current_rpath" '$ORIGIN'
      printf '$ORIGIN\n'
    elif [[ "$current_rpath" == '$'* ]]; then
      trace_private_openmp "PRINT_RPATH" "$target" "$current_rpath" "$current_rpath"
      printf '%s\n' "$current_rpath"
    else
      printf 'RDT_LINUXDEPLOY_PATCHELF_ERROR=unsafe_original_libgomp_rpath:%s\n' \
        "$current_rpath" >&2
      exit 1
    fi
    exit 0
  fi
fi

# Keep the private runtime byte-identical and retain the staged $ORIGIN/lib
# loader path of every ELF that directly needs libgomp.so.1. Identify consumers
# from DT_NEEDED rather than hard-coding worker names, covering all providers.
if [[ "$#" -eq 3 && "$1" == "--set-rpath" ]]; then
  target="$3"

  if is_private_openmp_library "$target"; then
    requested_rpath="$2"
    if [[ "$requested_rpath" != '$ORIGIN' ]]; then
      printf 'RDT_LINUXDEPLOY_PATCHELF_ERROR=unsafe_requested_libgomp_rpath:%s\n' \
        "$requested_rpath" >&2
      exit 1
    fi
    trace_private_openmp "SET_RPATH_SKIPPED" "$target" "" "$requested_rpath"
    printf 'RDT_LINUXDEPLOY_OPENMP_PRESERVED=PASS library=%s\n' \
      "$target" >&2
    exit 0
  fi

  needed="$("$REAL_PATCHELF" --print-needed "$target")" || {
    printf 'RDT_LINUXDEPLOY_PATCHELF_ERROR=needed_libraries_read_failed target=%s\n' \
      "$target" >&2
    exit 1
  }
  if grep -Fxq 'libgomp.so.1' <<< "$needed"; then
    printf 'RDT_LINUXDEPLOY_OPENMP_PRESERVED=PASS consumer=%s\n' \
      "$target" >&2
    exit 0
  fi
fi

# If linuxdeploy or a plugin attempts an unrecognized operation on the
# protected private runtime, fail closed instead of silently mutating it.
if [[ "$#" -ge 2 ]]; then
  target="${!#}"
  if is_private_openmp_library "$target"; then
    case "$1" in
      --print-rpath|--print-needed|--print-soname|--print-interpreter)
        ;;
      *)
        printf 'RDT_LINUXDEPLOY_PATCHELF_ERROR=unsupported_private_libgomp_operation operation=%s target=%s\n' \
          "$1" "$target" >&2
        exit 1
        ;;
    esac
  fi
fi

exec "$REAL_PATCHELF" "$@"
