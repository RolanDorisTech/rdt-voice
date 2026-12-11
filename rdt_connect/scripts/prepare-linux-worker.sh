#!/usr/bin/env bash
# Build the shared CPU worker natively on Ubuntu 24.04 LTS. This is not yet a
# Linux backend-resource/installer script: Linux service/TLS packaging is a later slice.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PINS="$REPO_ROOT/backend/whisper_cpp/engine-pins.json"
PYTHON="${RDT_BUILD_PYTHON:-python3}"
WHISPER_CPP_SOURCE="${WHISPER_CPP_SOURCE:-}"
BUILD_DIR="${RDT_LINUX_WORKER_BUILD_DIR:-$REPO_ROOT/rdt_connect/build/linux-worker}"
"$PYTHON" - <<'PY'
import platform, sys
if sys.version_info[:3] < (3, 11, 0):
    raise SystemExit("Python >=3.11 is required for source pin verification; backend packaging still requires the qualified native 3.13 runtime.")
if platform.system() != "Linux":
    raise SystemExit("Run this worker-preparation script on Linux, not for cross-compilation.")
PY
if [[ -z "$WHISPER_CPP_SOURCE" ]]; then
  WHISPER_CPP_SOURCE="$BUILD_DIR/whisper.cpp"
  mkdir -p "$BUILD_DIR"
  source_repo="$("$PYTHON" -c 'import json,sys;print(json.load(open(sys.argv[1]))["source_repository"])' "$PINS")"
  source_commit="$("$PYTHON" -c 'import json,sys;print(json.load(open(sys.argv[1]))["source_commit"])' "$PINS")"
  if [[ ! -d "$WHISPER_CPP_SOURCE/.git" ]]; then git clone --no-checkout "$source_repo" "$WHISPER_CPP_SOURCE"; fi
  git -C "$WHISPER_CPP_SOURCE" fetch --depth 1 origin "$source_commit"
  git -C "$WHISPER_CPP_SOURCE" checkout --detach "$source_commit"
  git -C "$WHISPER_CPP_SOURCE" submodule update --init --recursive
fi
"$PYTHON" "$REPO_ROOT/backend/whisper_cpp/scripts/verify_engine_checkout.py" --source "$WHISPER_CPP_SOURCE" --pins "$PINS" --output "$BUILD_DIR/engine-pin-report.json"
CUDA_MODE="${RDT_ENABLE_CUDA:-0}"
VULKAN_MODE="${RDT_ENABLE_VULKAN:-0}"

normalize_mode() {
  case "$1" in
    1|ON|on|true|TRUE) printf 'ON' ;;
    0|OFF|off|false|FALSE|"") printf 'OFF' ;;
    *) echo "Expected 0/1 or ON/OFF, got: $1" >&2; return 5 ;;
  esac
}
CUDA_MODE="$(normalize_mode "$CUDA_MODE")"
VULKAN_MODE="$(normalize_mode "$VULKAN_MODE")"
CPU_VARIANT_MODE="$(normalize_mode "${RDT_BUILD_CPU_VARIANT:-ON}")"

CUDA_REQUIRED="$(normalize_mode "${RDT_REQUIRE_CUDA:-0}")"
VULKAN_REQUIRED="$(normalize_mode "${RDT_REQUIRE_VULKAN:-0}")"

if [[ "$CUDA_REQUIRED" == ON && "$CUDA_MODE" != ON ]]; then
  echo "STOP: CUDA is required but RDT_ENABLE_CUDA is not ON." >&2
  exit 5
fi
if [[ "$VULKAN_REQUIRED" == ON && "$VULKAN_MODE" != ON ]]; then
  echo "STOP: Vulkan is required but RDT_ENABLE_VULKAN is not ON." >&2
  exit 5
fi

CUDA_ARCHITECTURES="${RDT_CUDA_ARCHITECTURES:-}"
if [[ "$CUDA_MODE" == ON ]]; then
  if [[ -z "$CUDA_ARCHITECTURES" ]]; then
    echo "STOP: RDT_CUDA_ARCHITECTURES must contain explicit SASS and PTX targets." >&2
    exit 5
  fi
fi
if [[ "$CUDA_MODE" == ON ]] && ! command -v nvcc >/dev/null 2>&1; then
  echo "RDT_ENABLE_CUDA requested, but nvcc is missing. Install a compatible CUDA Toolkit." >&2
  exit 5
fi
if [[ "$CUDA_MODE" == ON ]]; then
  "$PYTHON" "$REPO_ROOT/rdt_connect/scripts/cuda_architecture_policy.py" --value "$CUDA_ARCHITECTURES" --nvcc "$(command -v nvcc)"
fi
if [[ "$VULKAN_MODE" == ON ]] && ! command -v glslc >/dev/null 2>&1; then
  echo "RDT_ENABLE_VULKAN requested, but glslc is missing. Install the Vulkan SDK/toolchain." >&2
  exit 5
fi

VARIANT_DIR="$BUILD_DIR/variants"
mkdir -p "$VARIANT_DIR"
ONLY_VARIANT="${RDT_ONLY_VARIANT:-all}"
case "$ONLY_VARIANT" in
  all|cpu|cuda|vulkan|dotprod) ;;
  *)
    echo "RDT_ONLY_VARIANT must be all, cpu, cuda, vulkan, or dotprod; got: $ONLY_VARIANT" >&2
    exit 5
    ;;
esac
if [[ "$ONLY_VARIANT" == cuda && ( "$CUDA_MODE" != ON || "$CUDA_REQUIRED" != ON ) ]]; then
  echo "STOP: isolated CUDA build requires CUDA enabled and required." >&2
  exit 5
fi
if [[ "$ONLY_VARIANT" == vulkan && ( "$VULKAN_MODE" != ON || "$VULKAN_REQUIRED" != ON ) ]]; then
  echo "STOP: isolated Vulkan build requires Vulkan enabled and required." >&2
  exit 5
fi
if [[ "$ONLY_VARIANT" == dotprod ]] && ! [[ "$(uname -m)" == aarch64 || "$(uname -m)" == arm64 ]]; then
  echo "STOP: isolated dot-product build requires Linux ARM64." >&2
  exit 5
fi
build_variant() {
  local variant="$1" cuda="$2" vulkan="$3" dotprod="$4" output="$5"
  local cmake_build="$BUILD_DIR/cmake-$variant"
  local -a cmake_args=(
    -S "$REPO_ROOT/backend/whisper_cpp/worker"
    -B "$cmake_build"
    -DWHISPER_CPP_SOURCE="$WHISPER_CPP_SOURCE"
    -DRDT_ENABLE_CUDA="$cuda"
    -DRDT_ENABLE_VULKAN="$vulkan"
    -DRDT_ENABLE_ARM_DOTPROD="$dotprod"
    -DCMAKE_BUILD_TYPE=Release
    -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
  )
  if [[ "$cuda" == ON ]]; then
    cmake_args+=("-DCMAKE_CUDA_ARCHITECTURES:STRING=$CUDA_ARCHITECTURES")
  fi
  configure_worker() { cmake "${cmake_args[@]}"; }
  configure_worker
  if [[ "$vulkan" == ON ]]; then
    echo "=== Repeat Vulkan CMake configure to verify patch idempotence ==="
    configure_worker
  fi
  cmake --build "$cmake_build" --parallel 2
  local worker="$cmake_build/bin/rdt_whisper_worker"
  test -x "$worker" || {
    echo "Native $variant worker output missing: $worker" >&2
    return 4
  }
  install -m 755 "$worker" "$VARIANT_DIR/$output"
  printf 'Built and staged %s\n' "$VARIANT_DIR/$output"
}

# The default "all" mode preserves existing callers. The qualification
# workflow selects one variant at a time so each completed binary can be
# verified and cached before the next expensive native build starts.
case "$ONLY_VARIANT" in
  cpu)
    [[ "$CPU_VARIANT_MODE" == ON ]] || {
      echo "STOP: isolated CPU build requested while RDT_BUILD_CPU_VARIANT is OFF." >&2
      exit 5
    }
    build_variant cpu OFF OFF OFF rdt_whisper_worker
    ;;
  cuda)
    build_variant cuda ON OFF OFF rdt_whisper_worker_cuda
    ;;
  vulkan)
    build_variant vulkan OFF ON OFF rdt_whisper_worker_vulkan
    ;;
  dotprod)
    build_variant dotprod OFF OFF ON rdt_whisper_worker_dotprod
    ;;
  all)
    if [[ "$CPU_VARIANT_MODE" == ON ]]; then
      build_variant cpu OFF OFF OFF rdt_whisper_worker
    else
      printf 'Skipping duplicate CPU variant; using the separately verified portable CPU worker.\n'
    fi
    if [[ "$CUDA_MODE" == ON ]]; then
      build_variant cuda ON OFF OFF rdt_whisper_worker_cuda
    fi
    if [[ "$VULKAN_MODE" == ON ]]; then
      build_variant vulkan OFF ON OFF rdt_whisper_worker_vulkan
    fi
    case "$(uname -m)" in
      aarch64|arm64)
        build_variant dotprod OFF OFF ON rdt_whisper_worker_dotprod
        ;;
    esac
    ;;
esac
printf 'Worker variants directory: %s\nPin evidence: %s\n' "$VARIANT_DIR" "$BUILD_DIR/engine-pin-report.json"
printf 'Build completion does not prove GPU inference; runtime qualification is still required.\n'
