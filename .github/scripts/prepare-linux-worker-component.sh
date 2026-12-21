#!/usr/bin/env bash
# Restore or build one Linux worker component, then persist only a verified binary.
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "Usage: prepare-linux-worker-component.sh COMPONENT INPUTS_JSON CACHE_DIRECTORY" >&2
  exit 2
fi
COMPONENT="$1"
INPUTS="$2"
CACHE_DIR="$3"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd -P)"
HELPER="$REPO_ROOT/rdt_connect/scripts/native_backend_component_cache.py"
SOURCE="${WHISPER_CPP_SOURCE:-}"
BUILD_ARCH="${BUILD_ARCH:-}"
PYTHON="${RDT_BUILD_PYTHON:-python3}"
BUILD_ROOT="$RUNNER_TEMP/rdt-linux-component-build/$COMPONENT"
VARIANTS_ROOT="$RUNNER_TEMP/rdt-linux-workers/variants"

case "$COMPONENT" in
  cpu)
    WORKER_NAME=rdt_whisper_worker
    WORKER="$REPO_ROOT/backend/whisper_cpp/bin/$WORKER_NAME"
    if [[ "$BUILD_ARCH" == x64 ]]; then
      CPU_POLICY=generic-x86-64-v1
    elif [[ "$BUILD_ARCH" == ARM64 ]]; then
      CPU_POLICY=portable-arm64-plus-explicit-dotprod
    else
      echo "STOP: unsupported BUILD_ARCH for CPU worker: $BUILD_ARCH" >&2
      exit 2
    fi
    ;;
  cuda)
    WORKER_NAME=rdt_whisper_worker_cuda
    WORKER="$VARIANTS_ROOT/$WORKER_NAME"
    CPU_POLICY=
    ;;
  vulkan)
    WORKER_NAME=rdt_whisper_worker_vulkan
    WORKER="$VARIANTS_ROOT/$WORKER_NAME"
    CPU_POLICY=
    ;;
  dotprod)
    if [[ "$BUILD_ARCH" != ARM64 ]]; then
      echo "STOP: dot-product worker is required only for Linux ARM64." >&2
      exit 2
    fi
    WORKER_NAME=rdt_whisper_worker_dotprod
    WORKER="$VARIANTS_ROOT/$WORKER_NAME"
    CPU_POLICY=
    ;;
  *)
    echo "STOP: unsupported Linux worker component: $COMPONENT" >&2
    exit 2
    ;;
esac

if [[ -z "$SOURCE" || ! -d "$SOURCE/.git" ]]; then
  echo "STOP: WHISPER_CPP_SOURCE must reference the already pinned Git checkout." >&2
  exit 2
fi
if [[ ! -s "$INPUTS" || ! -f "$HELPER" ]]; then
  echo "STOP: component cache inputs/helper are unavailable." >&2
  exit 2
fi
mkdir -p "$CACHE_DIR" "$VARIANTS_ROOT" "$(dirname -- "$WORKER")"

validate_worker_dependencies() {
  local binary="$1"
  local output missing
  output="$(ldd "$binary")"
  printf '%s\n' "$output"
  if [[ "$COMPONENT" == cuda ]]; then
    missing="$(printf '%s\n' "$output" | grep 'not found' | grep -vE '^[[:space:]]*libcuda\.so(\.1)?[[:space:]]+=>' || true)"
  else
    missing="$(printf '%s\n' "$output" | grep 'not found' || true)"
  fi
  if [[ -n "$missing" ]]; then
    echo "STOP: Linux $COMPONENT worker has unresolved non-driver shared-library dependencies:" >&2
    printf '%s\n' "$missing" >&2
    return 1
  fi
}

cache_hit=false
if [[ -s "$CACHE_DIR/component-manifest.json" ]]; then
  echo "Checking restored Linux $COMPONENT worker cache against current source and toolchain identity."
  if "$PYTHON" "$HELPER" verify \
    --repo-root "$REPO_ROOT" \
    --inputs "$INPUTS" \
    --component "$COMPONENT" \
    --cache-dir "$CACHE_DIR" \
    --destination "$WORKER"; then
    if validate_worker_dependencies "$WORKER"; then
      cache_hit=true
    else
      rm -f -- "$WORKER"
    fi
  else
    rm -f -- "$WORKER"
  fi
fi

if [[ "$cache_hit" == true ]]; then
  echo "LINUX_WORKER_COMPONENT_REUSED=$COMPONENT"
else
  echo "LINUX_WORKER_COMPONENT_CACHE_MISS=$COMPONENT"
  if [[ "${RDT_LINUX_REUSE_ONLY:-false}" == "true" ]]; then
    echo "STOP: Linux $COMPONENT cache is missing or invalid in reuse-only mode; no component build was started." >&2
    exit 2
  fi
  if [[ "${RDT_LINUX_BUILD_TREE_KEY_OUTCOME:-}" != "success" ]]; then
    echo "STOP: Linux $COMPONENT checkpoint identity did not succeed; refusing an uncheckpointed build." >&2
    exit 2
  fi
  if [[ "${RDT_LINUX_BUILD_TREE_ENABLED:-}" != "true" ]]; then
    echo "STOP: Linux $COMPONENT checkpoint identity is not enabled; refusing an uncheckpointed build." >&2
    exit 2
  fi
  if [[ "${RDT_LINUX_BUILD_TREE_VERIFY_OUTCOME:-}" != "success" ]]; then
    echo "STOP: Linux $COMPONENT checkpoint verification did not succeed; refusing an uncheckpointed build." >&2
    exit 2
  fi
  echo "LINUX_BUILD_TREE_CHECKPOINT_GATE=passed component=$COMPONENT"
  rm -rf -- "$CACHE_DIR"
  mkdir -p "$CACHE_DIR"
  if [[ -e "$WORKER" || -L "$WORKER" ]]; then
    echo "STOP: refusing to overwrite an existing worker output: $WORKER" >&2
    exit 2
  fi
  case "$COMPONENT" in
    cpu)
      RDT_WORKER_BUILD_ROOT="$BUILD_ROOT" RDT_BUILD_JOBS=2 \
        bash "$REPO_ROOT/backend/whisper_cpp/scripts/build-linux-worker.sh" cpu "$SOURCE"
      if [[ "$BUILD_ARCH" == x64 ]]; then
        BUILD_DIR="$BUILD_ROOT/cpu"
        CACHE_FILE="$BUILD_DIR/CMakeCache.txt"
        COMPILE_COMMANDS="$BUILD_DIR/compile_commands.json"
        test -s "$CACHE_FILE"
        test -s "$COMPILE_COMMANDS"
        for feature in SSE42 AVX AVX_VNNI AVX2 BMI2 FMA F16C AVX512 AVX512_VBMI AVX512_VNNI AVX512_BF16 AMX_TILE AMX_INT8 AMX_BF16; do
          grep -Fxq "GGML_${feature}:BOOL=OFF" "$CACHE_FILE" || {
            echo "STOP: generic x64 worker has GGML_${feature} enabled or unset." >&2
            exit 1
          }
        done
        if grep -Eq -- '-m(sse3|ssse3|sse4\.1|sse4\.2|avx[^[:space:],"]*|f16c|fma[^[:space:],"]*|bmi[^[:space:],"]*|popcnt|lzcnt|aes|pclmul|sha[^[:space:],"]*|vaes|vpclmulqdq|gfni|amx[^[:space:],"]*)' "$COMPILE_COMMANDS"; then
          echo "STOP: generic x64 worker compile commands enable an optional x86 ISA flag." >&2
          exit 1
        fi
        if grep -Eq -- '(^|[[:space:],"])-(march|mcpu)=' "$COMPILE_COMMANDS"; then
          echo "STOP: generic x64 worker explicitly sets -march/-mcpu; expected compiler-default x86-64-v1 baseline." >&2
          exit 1
        fi
        echo "PASS: generic x64 worker is configured for x86-64-v1; optional x86 ISA flags are absent."
      fi
      ;;
    cuda|vulkan|dotprod)
      ENABLE_CUDA=OFF
      ENABLE_VULKAN=OFF
      REQUIRE_CUDA=OFF
      REQUIRE_VULKAN=OFF
      case "$COMPONENT" in
        cuda)
          ENABLE_CUDA=ON
          REQUIRE_CUDA=ON
          ;;
        vulkan)
          ENABLE_VULKAN=ON
          REQUIRE_VULKAN=ON
          ;;
        dotprod)
          ;;
      esac
      WHISPER_CPP_SOURCE="$SOURCE" \
      RDT_LINUX_WORKER_BUILD_DIR="$BUILD_ROOT" \
      RDT_BUILD_PYTHON="$PYTHON" \
      RDT_BUILD_CPU_VARIANT=OFF \
      RDT_ONLY_VARIANT="$COMPONENT" \
      RDT_CUDA_ARCHITECTURES="${RDT_CUDA_ARCHITECTURES:-}" \
      RDT_ENABLE_VULKAN="$ENABLE_VULKAN" \
      RDT_ENABLE_CUDA="$ENABLE_CUDA" \
      RDT_REQUIRE_CUDA="$REQUIRE_CUDA" \
      RDT_REQUIRE_VULKAN="$REQUIRE_VULKAN" \
        bash "$REPO_ROOT/rdt_connect/scripts/prepare-linux-worker.sh"
      BUILT_WORKER="$BUILD_ROOT/variants/$WORKER_NAME"
      test -x "$BUILT_WORKER"
      install -m 0755 "$BUILT_WORKER" "$WORKER"
      ;;
  esac
  test -x "$WORKER"
  validate_worker_dependencies "$WORKER"
  create_args=(
    create
    --repo-root "$REPO_ROOT"
    --inputs "$INPUTS"
    --component "$COMPONENT"
    --worker "$WORKER"
    --cache-dir "$CACHE_DIR"
  )
  if [[ "$COMPONENT" == cpu ]]; then
    create_args+=(--cpu-policy "$CPU_POLICY")
  fi
  "$PYTHON" "$HELPER" "${create_args[@]}"
  echo "LINUX_WORKER_COMPONENT_BUILT_AND_CACHED=$COMPONENT"
fi

printf 'LINUX_WORKER_COMPONENT_READY=%s\n' "$COMPONENT"
printf 'LINUX_WORKER_COMPONENT_PATH=%s\n' "$WORKER"
sha256sum "$WORKER"
