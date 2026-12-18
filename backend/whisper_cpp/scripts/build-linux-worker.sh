#!/usr/bin/env bash
# Build one Linux worker variant from a locally supplied whisper.cpp source tree.
# This script does not download source, install packages, fetch models, or run inference.
set -euo pipefail
PINNED_WHISPER_CPP_COMMIT="d1be6fde11ac6e0407606b4e42fe72d34add8037"

usage() {
  cat >&2 <<'USAGE'
Usage: build-linux-worker.sh [cpu|cuda|vulkan|dotprod] [WHISPER_CPP_SOURCE]

The source tree must be the pinned whisper.cpp v1.9.5 checkout; only the exact repository-owned RDT Vulkan patch may be present.
Defaults: variant=cpu; source=$WHISPER_CPP_SOURCE.
Optional environment: RDT_WORKER_BUILD_ROOT, RDT_BUILD_JOBS.
Builds into backend/whisper_cpp/bin with a deterministic engine candidate name.
USAGE
}

variant="${1:-cpu}"
source_arg="${2:-${WHISPER_CPP_SOURCE:-}}"
case "$variant" in
  cpu|cuda|vulkan|dotprod) ;;
  -h|--help) usage; exit 0 ;;
  *) usage; exit 2 ;;
esac

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "This worker build script supports Linux only." >&2
  exit 2
fi
if [[ -z "$source_arg" || ! -f "$source_arg/CMakeLists.txt" ]]; then
  echo "Provide WHISPER_CPP_SOURCE pointing to the local whisper.cpp source tree." >&2
  exit 2
fi
source_root="$(cd -- "$source_arg" && pwd -P)"
if ! command -v git >/dev/null 2>&1; then
  echo "git is required to verify the pinned whisper.cpp source revision." >&2
  exit 2
fi
source_top="$(git -C "$source_root" rev-parse --show-toplevel 2>/dev/null || true)"
if [[ -z "$source_top" || "$(cd -- "$source_top" && pwd -P)" != "$source_root" ]]; then
  echo "WHISPER_CPP_SOURCE must be the root of a Git checkout; source archives cannot prove provenance." >&2
  exit 2
fi
source_commit="$(git -C "$source_root" rev-parse --verify HEAD 2>/dev/null || true)"
if [[ "$source_commit" != "$PINNED_WHISPER_CPP_COMMIT" ]]; then
  echo "Unsupported whisper.cpp source commit: ${source_commit:-unknown}" >&2
  echo "Required pinned commit: $PINNED_WHISPER_CPP_COMMIT (v1.9.5)." >&2
  exit 2
fi
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
whisper_cpp_dir="$(cd -- "$script_dir/.." && pwd)"
patch_file="$whisper_cpp_dir/worker/patches/ggml-vulkan-physical-selector-v1.patch"
ggml_source_file="$source_root/ggml/src/ggml-vulkan/ggml-vulkan.cpp"

if [[ ! -f "$patch_file" ]]; then
  echo "Repository-owned RDT Vulkan selector patch is missing: $patch_file" >&2
  exit 2
fi

ggml_object_type="$(git -C "$source_root" cat-file -t HEAD:ggml 2>/dev/null || true)"
case "$ggml_object_type" in
  tree)
    patch_root="$source_root"
    patch_prefix=()
    diff_path="ggml/src/ggml-vulkan/ggml-vulkan.cpp"
    diff_src_prefix="a/"
    diff_dst_prefix="b/"
    source_status="$(git -C "$source_root" status --porcelain --untracked-files=all)"
    if [[ -z "$source_status" ]]; then
      patch_already_applied=false
    elif [[ "$source_status" == " M ggml/src/ggml-vulkan/ggml-vulkan.cpp" ]]; then
      patch_already_applied=true
    else
      echo "WHISPER_CPP_SOURCE has changes other than the exact approved RDT Vulkan selector patch." >&2
      exit 2
    fi
    ;;
  commit)
    gitlink_commit="$(git -C "$source_root" rev-parse HEAD:ggml)"
    ggml_head="$(git -C "$source_root/ggml" rev-parse HEAD 2>/dev/null || true)"
    if [[ "$ggml_head" != "$gitlink_commit" ]]; then
      echo "GGML checkout does not match the pinned whisper.cpp gitlink." >&2
      exit 2
    fi
    patch_root="$source_root/ggml"
    patch_prefix=(-p2)
    diff_path="src/ggml-vulkan/ggml-vulkan.cpp"
    diff_src_prefix="a/ggml/"
    diff_dst_prefix="b/ggml/"
    source_status="$(git -C "$source_root" status --porcelain --untracked-files=all)"
    ggml_status="$(git -C "$patch_root" status --porcelain --untracked-files=all)"
    if [[ -z "$source_status" && -z "$ggml_status" ]]; then
      patch_already_applied=false
    elif [[ "$source_status" == " m ggml" \
         && "$ggml_status" == " M src/ggml-vulkan/ggml-vulkan.cpp" ]]; then
      patch_already_applied=true
    else
      echo "WHISPER_CPP_SOURCE or GGML gitlink has changes other than the exact approved RDT Vulkan selector patch." >&2
      exit 2
    fi
    ;;
  *)
    echo "Unsupported pinned GGML object type: ${ggml_object_type:-unknown}" >&2
    exit 2
    ;;
esac

if [[ "$patch_already_applied" == true ]]; then
  for marker in \
    RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_V1 \
    RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_PROC_V1 \
    rdt_whisper_vk_physical_device_index \
    ggml_backend_vk_reg_get_proc_address
  do
    if ! grep -Fq "$marker" "$ggml_source_file"; then
      echo "Existing RDT Vulkan source patch is incomplete; missing $marker." >&2
      exit 2
    fi
  done

  actual_diff="$(git -C "$patch_root" -c color.ui=false -c core.quotePath=false \
    diff --no-ext-diff --no-color --full-index --unified=3 \
    "--src-prefix=$diff_src_prefix" "--dst-prefix=$diff_dst_prefix" \
    -- "$diff_path")"
  patch_text="$(cat "$patch_file")"
  if [[ "$actual_diff" != "$patch_text" ]]; then
    echo "Existing GGML diff is not byte-for-byte the repository-owned RDT Vulkan patch." >&2
    exit 2
  fi
  git -C "$patch_root" apply "${patch_prefix[@]}" --reverse --check --whitespace=error "$patch_file"
fi

worker_source="$whisper_cpp_dir/worker"
bin_dir="$whisper_cpp_dir/bin"
cuda=OFF
vulkan=OFF
dotprod=OFF
case "$variant" in
  cpu) target_name="rdt_whisper_worker" ;;
  cuda) target_name="rdt_whisper_worker_cuda"; cuda=ON ;;
  vulkan) target_name="rdt_whisper_worker_vulkan"; vulkan=ON ;;
  dotprod)
    machine="$(uname -m)"
    case "$machine" in aarch64|arm64) ;; *) echo "dotprod variant requires Linux ARM64; got $machine." >&2; exit 2 ;; esac
    target_name="rdt_whisper_worker_dotprod"; dotprod=ON
    ;;
esac
if [[ -n "${RDT_WORKER_BUILD_ROOT:-}" ]]; then
  build_root="${RDT_WORKER_BUILD_ROOT%/}/$variant"
else
  build_root="$whisper_cpp_dir/.build-linux-$variant"
fi
jobs="${RDT_BUILD_JOBS:-2}"
if ! [[ "$jobs" =~ ^[1-9][0-9]*$ ]]; then
  echo "RDT_BUILD_JOBS must be a positive integer." >&2
  exit 2
fi

cmake -S "$worker_source" -B "$build_root" \
  -DWHISPER_CPP_SOURCE="$source_root" \
  -DRDT_WHISPER_CPP_COMMIT="$source_commit" \
  -DRDT_ENABLE_CUDA="$cuda" \
  -DRDT_ENABLE_VULKAN="$vulkan" \
  -DRDT_ENABLE_ARM_DOTPROD="$dotprod" \
  -DCMAKE_BUILD_TYPE=Release
cmake --build "$build_root" --config Release --target rdt_whisper_worker --parallel "$jobs"

built="$build_root/bin/rdt_whisper_worker"
if [[ ! -f "$built" ]]; then
  echo "CMake completed without the expected worker binary: $built" >&2
  exit 1
fi
mkdir -p "$bin_dir"
install -m 0755 "$built" "$bin_dir/$target_name"
if command -v sha256sum >/dev/null 2>&1; then
  digest="$(sha256sum "$bin_dir/$target_name" | awk '{print $1}')"
else
  digest="unavailable"
fi
printf 'Installed %s\nSHA-256: %s\n' "$bin_dir/$target_name" "$digest"
printf 'Next step: perform a real model-backed inference qualification before advertising this worker as usable.\n'
