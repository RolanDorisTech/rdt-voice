cmake_minimum_required(VERSION 3.24)
project(rdt_whisper_worker LANGUAGES C CXX)

# Same worker source is compiled natively per OS/architecture. Runtime and
# GPU options are build-matrix inputs, never inferred from a detected DLL/device.

set(RDT_PINNED_WHISPER_CPP_COMMIT "d1be6fde11ac6e0407606b4e42fe72d34add8037")

if(DEFINED RDT_WHISPER_CPP_COMMIT)
  if(NOT "${RDT_WHISPER_CPP_COMMIT}" STREQUAL "${RDT_PINNED_WHISPER_CPP_COMMIT}")
    message(FATAL_ERROR
      "RDT_WHISPER_CPP_COMMIT must equal the pinned v1.9.5 revision ${RDT_PINNED_WHISPER_CPP_COMMIT}")
  endif()
endif()
option(RDT_ALLOW_UNVERIFIED_SOURCE_FOR_TESTS
  "Allow a non-Git CMake stub for parser/configuration tests only (never use to build a release worker)" OFF)
if(NOT DEFINED WHISPER_CPP_SOURCE OR NOT EXISTS "${WHISPER_CPP_SOURCE}/CMakeLists.txt")
  message(FATAL_ERROR "WHISPER_CPP_SOURCE must point at the pinned whisper.cpp v1.9.5 source tree")
endif()
# Enforce the actual checkout revision even when callers omit the commit argument.
execute_process(
  COMMAND git -C "${WHISPER_CPP_SOURCE}" rev-parse HEAD
  RESULT_VARIABLE RDT_WHISPER_CPP_GIT_RESULT
  OUTPUT_VARIABLE RDT_WHISPER_CPP_GIT_COMMIT
  OUTPUT_STRIP_TRAILING_WHITESPACE
  ERROR_QUIET
)
if(NOT RDT_WHISPER_CPP_GIT_RESULT EQUAL 0)
  message(FATAL_ERROR "Could not verify the whisper.cpp Git revision.")
endif()
if(NOT "${RDT_WHISPER_CPP_GIT_COMMIT}" STREQUAL "${RDT_PINNED_WHISPER_CPP_COMMIT}")
  message(FATAL_ERROR "WHISPER_CPP_SOURCE is not the pinned whisper.cpp v1.9.5 revision.")
endif()
if(NOT DEFINED RDT_WHISPER_CPP_COMMIT OR "${RDT_WHISPER_CPP_COMMIT}" STREQUAL "")
  set(RDT_WHISPER_CPP_COMMIT "${RDT_WHISPER_CPP_GIT_COMMIT}")
endif()


set(RDT_WHISPER_CPP_SOURCE_IS_GIT FALSE)
set(_RDT_VK_ALREADY_PATCHED FALSE)

if(EXISTS "${WHISPER_CPP_SOURCE}/.git" OR IS_SYMLINK "${WHISPER_CPP_SOURCE}/.git")
  find_package(Git REQUIRED)
  set(RDT_WHISPER_CPP_SOURCE_IS_GIT TRUE)
  set(_RDT_VK_PATCH "${CMAKE_CURRENT_LIST_DIR}/patches/ggml-vulkan-physical-selector-v1.patch")

  execute_process(
    COMMAND "${GIT_EXECUTABLE}" -C "${WHISPER_CPP_SOURCE}" cat-file -t HEAD:ggml
    RESULT_VARIABLE _RDT_VK_GGML_TYPE_RESULT
    OUTPUT_VARIABLE _RDT_VK_GGML_TYPE
    OUTPUT_STRIP_TRAILING_WHITESPACE
    ERROR_QUIET
  )
  if(NOT _RDT_VK_GGML_TYPE_RESULT EQUAL 0)
    message(FATAL_ERROR "Could not identify the pinned whisper.cpp GGML source layout.")
  endif()

  if(_RDT_VK_GGML_TYPE STREQUAL "tree")
    set(_RDT_VK_APPLY_ROOT "${WHISPER_CPP_SOURCE}")
    set(_RDT_VK_SOURCE_FILE "${WHISPER_CPP_SOURCE}/ggml/src/ggml-vulkan/ggml-vulkan.cpp")
    set(_RDT_VK_EXPECTED_ROOT_STATUS " M ggml/src/ggml-vulkan/ggml-vulkan.cpp")
    set(_RDT_VK_DIFF_PATH "ggml/src/ggml-vulkan/ggml-vulkan.cpp")
    set(_RDT_VK_DIFF_SRC_PREFIX "a/")
    set(_RDT_VK_DIFF_DST_PREFIX "b/")
    set(_RDT_VK_APPLY_PREFIX)
    set(_RDT_VK_GGML_IS_GITLINK FALSE)

    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${WHISPER_CPP_SOURCE}" status --porcelain --untracked-files=all
      RESULT_VARIABLE _RDT_VK_ROOT_STATUS_RESULT
      OUTPUT_VARIABLE _RDT_VK_ROOT_STATUS
      OUTPUT_STRIP_TRAILING_WHITESPACE
      ERROR_QUIET
    )
    if(NOT _RDT_VK_ROOT_STATUS_RESULT EQUAL 0)
      message(FATAL_ERROR "Could not validate pinned whisper.cpp source status.")
    endif()

    if(_RDT_VK_ROOT_STATUS STREQUAL "")
      set(_RDT_VK_ALREADY_PATCHED FALSE)
    elseif(_RDT_VK_ROOT_STATUS STREQUAL _RDT_VK_EXPECTED_ROOT_STATUS)
      set(_RDT_VK_ALREADY_PATCHED TRUE)
    else()
      message(FATAL_ERROR "Pinned whisper.cpp contains changes other than the exact approved RDT Vulkan selector patch.")
    endif()

  elseif(_RDT_VK_GGML_TYPE STREQUAL "commit")
    set(_RDT_VK_APPLY_ROOT "${WHISPER_CPP_SOURCE}/ggml")
    set(_RDT_VK_SOURCE_FILE "${WHISPER_CPP_SOURCE}/ggml/src/ggml-vulkan/ggml-vulkan.cpp")
    set(_RDT_VK_EXPECTED_ROOT_STATUS " m ggml")
    set(_RDT_VK_DIFF_PATH "src/ggml-vulkan/ggml-vulkan.cpp")
    set(_RDT_VK_DIFF_SRC_PREFIX "a/ggml/")
    set(_RDT_VK_DIFF_DST_PREFIX "b/ggml/")
    set(_RDT_VK_APPLY_PREFIX -p2)
    set(_RDT_VK_GGML_IS_GITLINK TRUE)

    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${WHISPER_CPP_SOURCE}" rev-parse HEAD:ggml
      RESULT_VARIABLE _RDT_VK_GITLINK_RESULT
      OUTPUT_VARIABLE _RDT_VK_GITLINK_COMMIT
      OUTPUT_STRIP_TRAILING_WHITESPACE
      ERROR_QUIET
    )
    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${_RDT_VK_APPLY_ROOT}" rev-parse HEAD
      RESULT_VARIABLE _RDT_VK_GGML_HEAD_RESULT
      OUTPUT_VARIABLE _RDT_VK_GGML_HEAD
      OUTPUT_STRIP_TRAILING_WHITESPACE
      ERROR_QUIET
    )
    if(NOT _RDT_VK_GITLINK_RESULT EQUAL 0
       OR NOT _RDT_VK_GGML_HEAD_RESULT EQUAL 0
       OR NOT _RDT_VK_GGML_HEAD STREQUAL _RDT_VK_GITLINK_COMMIT)
      message(FATAL_ERROR "GGML gitlink checkout does not match the pinned whisper.cpp gitlink.")
    endif()

    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${WHISPER_CPP_SOURCE}" status --porcelain --untracked-files=all
      RESULT_VARIABLE _RDT_VK_ROOT_STATUS_RESULT
      OUTPUT_VARIABLE _RDT_VK_ROOT_STATUS
      OUTPUT_STRIP_TRAILING_WHITESPACE
      ERROR_QUIET
    )
    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${_RDT_VK_APPLY_ROOT}" status --porcelain --untracked-files=all
      RESULT_VARIABLE _RDT_VK_CHILD_STATUS_RESULT
      OUTPUT_VARIABLE _RDT_VK_CHILD_STATUS
      OUTPUT_STRIP_TRAILING_WHITESPACE
      ERROR_QUIET
    )
    if(NOT _RDT_VK_ROOT_STATUS_RESULT EQUAL 0 OR NOT _RDT_VK_CHILD_STATUS_RESULT EQUAL 0)
      message(FATAL_ERROR "Could not validate GGML gitlink worktree status.")
    endif()

    if(_RDT_VK_ROOT_STATUS STREQUAL "" AND _RDT_VK_CHILD_STATUS STREQUAL "")
      set(_RDT_VK_ALREADY_PATCHED FALSE)
    elseif(_RDT_VK_ROOT_STATUS STREQUAL " m ggml"
       AND _RDT_VK_CHILD_STATUS STREQUAL " M src/ggml-vulkan/ggml-vulkan.cpp")
      set(_RDT_VK_ALREADY_PATCHED TRUE)
    else()
      message(FATAL_ERROR "GGML gitlink contains changes other than the exact approved RDT Vulkan selector patch.")
    endif()
  else()
    message(FATAL_ERROR "Unsupported GGML object type '${_RDT_VK_GGML_TYPE}'; refusing unknown source layout.")
  endif()

  if(NOT EXISTS "${_RDT_VK_SOURCE_FILE}")
    message(FATAL_ERROR "Pinned Vulkan source file is missing: ${_RDT_VK_SOURCE_FILE}")
  endif()

  function(rdt_assert_exact_vulkan_selector_status)
    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${WHISPER_CPP_SOURCE}" status --porcelain --untracked-files=all
      RESULT_VARIABLE _RDT_VK_CHECK_ROOT_RESULT
      OUTPUT_VARIABLE _RDT_VK_CHECK_ROOT
      OUTPUT_STRIP_TRAILING_WHITESPACE
      ERROR_QUIET
    )
    if(NOT _RDT_VK_CHECK_ROOT_RESULT EQUAL 0)
      message(FATAL_ERROR "Could not verify final whisper.cpp source status.")
    endif()

    if(_RDT_VK_GGML_IS_GITLINK)
      execute_process(
        COMMAND "${GIT_EXECUTABLE}" -C "${_RDT_VK_APPLY_ROOT}" status --porcelain --untracked-files=all
        RESULT_VARIABLE _RDT_VK_CHECK_CHILD_RESULT
        OUTPUT_VARIABLE _RDT_VK_CHECK_CHILD
        OUTPUT_STRIP_TRAILING_WHITESPACE
        ERROR_QUIET
      )
      if(NOT _RDT_VK_CHECK_CHILD_RESULT EQUAL 0
         OR NOT _RDT_VK_CHECK_ROOT STREQUAL " m ggml"
         OR NOT _RDT_VK_CHECK_CHILD STREQUAL " M src/ggml-vulkan/ggml-vulkan.cpp")
        message(FATAL_ERROR "GGML gitlink does not contain exactly the approved RDT Vulkan source modification.")
      endif()
    elseif(NOT _RDT_VK_CHECK_ROOT STREQUAL _RDT_VK_EXPECTED_ROOT_STATUS)
      message(FATAL_ERROR "Pinned GGML tree does not contain exactly the approved RDT Vulkan source modification.")
    endif()
  endfunction()

  function(rdt_verify_exact_vulkan_selector_diff)
    if(NOT EXISTS "${_RDT_VK_PATCH}")
      message(FATAL_ERROR "Repository-owned RDT Vulkan selector patch is missing.")
    endif()
    file(READ "${_RDT_VK_PATCH}" _RDT_VK_EXPECTED_DIFF)
    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${_RDT_VK_APPLY_ROOT}"
        -c color.ui=false -c core.quotePath=false
        diff --no-ext-diff --no-color --full-index --unified=3
        "--src-prefix=${_RDT_VK_DIFF_SRC_PREFIX}"
        "--dst-prefix=${_RDT_VK_DIFF_DST_PREFIX}"
        -- "${_RDT_VK_DIFF_PATH}"
      RESULT_VARIABLE _RDT_VK_DIFF_RESULT
      OUTPUT_VARIABLE _RDT_VK_ACTUAL_DIFF
      ERROR_VARIABLE _RDT_VK_DIFF_ERROR
    )
    if(NOT _RDT_VK_DIFF_RESULT EQUAL 0
       OR NOT "${_RDT_VK_ACTUAL_DIFF}" STREQUAL "${_RDT_VK_EXPECTED_DIFF}")
      string(LENGTH "${_RDT_VK_EXPECTED_DIFF}" _RDT_VK_EXPECTED_DIFF_LENGTH)
      string(LENGTH "${_RDT_VK_ACTUAL_DIFF}" _RDT_VK_ACTUAL_DIFF_LENGTH)
      string(SHA256 _RDT_VK_EXPECTED_DIFF_SHA256 "${_RDT_VK_EXPECTED_DIFF}")
      string(SHA256 _RDT_VK_ACTUAL_DIFF_SHA256 "${_RDT_VK_ACTUAL_DIFF}")
      message(FATAL_ERROR "Pinned GGML diff mismatch; strict byte-for-byte comparison retained; git_exit=${_RDT_VK_DIFF_RESULT}; expected_bytes=${_RDT_VK_EXPECTED_DIFF_LENGTH}; expected_sha256=${_RDT_VK_EXPECTED_DIFF_SHA256}; actual_bytes=${_RDT_VK_ACTUAL_DIFF_LENGTH}; actual_sha256=${_RDT_VK_ACTUAL_DIFF_SHA256}; git_error=${_RDT_VK_DIFF_ERROR}")
    endif()

    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${_RDT_VK_APPLY_ROOT}" apply ${_RDT_VK_APPLY_PREFIX}
        --reverse --check --whitespace=error "${_RDT_VK_PATCH}"
      RESULT_VARIABLE _RDT_VK_REVERSE_RESULT
      ERROR_VARIABLE _RDT_VK_REVERSE_ERROR
    )
    if(NOT _RDT_VK_REVERSE_RESULT EQUAL 0)
      message(FATAL_ERROR "RDT Vulkan selector patch failed its reverse check: ${_RDT_VK_REVERSE_ERROR}")
    endif()
  endfunction()

  if(_RDT_VK_ALREADY_PATCHED)
    file(READ "${_RDT_VK_SOURCE_FILE}" _RDT_VK_SOURCE_TEXT)
    foreach(_RDT_VK_MARKER
        "RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_V1"
        "RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_PROC_V1"
        "RDT_WHISPER_VULKAN_PHYSICAL_IDENTITY_V1"
        "RDT_WHISPER_VULKAN_PHYSICAL_IDENTITY_PROC_V1"
        "rdt_whisper_vk_physical_device_identity"
        "rdt_whisper_vk_physical_device_index"
        "ggml_backend_vk_reg_get_proc_address")
      string(FIND "${_RDT_VK_SOURCE_TEXT}" "${_RDT_VK_MARKER}" _RDT_VK_MARKER_POSITION)
      if(_RDT_VK_MARKER_POSITION EQUAL -1)
        message(FATAL_ERROR "Existing RDT Vulkan source patch is incomplete; missing ${_RDT_VK_MARKER}.")
      endif()
    endforeach()
    rdt_assert_exact_vulkan_selector_status()
    rdt_verify_exact_vulkan_selector_diff()
  endif()
elseif(NOT RDT_ALLOW_UNVERIFIED_SOURCE_FOR_TESTS)
  message(FATAL_ERROR "WHISPER_CPP_SOURCE must be a Git checkout at the pinned revision")
else()
  message(WARNING "UNVERIFIED TEST STUB ENABLED: this configuration is not eligible for a release worker")
endif()

set(WHISPER_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(WHISPER_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(WHISPER_BUILD_SERVER OFF CACHE BOOL "" FORCE)
set(WHISPER_INSTALL OFF CACHE BOOL "" FORCE)
option(RDT_ENABLE_CUDA "Build the worker with the whisper.cpp CUDA backend" OFF)
option(RDT_ENABLE_VULKAN "Build the worker with the whisper.cpp Vulkan backend" OFF)
if(RDT_ENABLE_CUDA AND RDT_ENABLE_VULKAN)
  message(FATAL_ERROR "Build CUDA and Vulkan workers separately")
endif()
if(RDT_ENABLE_CUDA)
  if(RDT_ENABLE_VULKAN)
    message(FATAL_ERROR "Build CUDA and Vulkan workers separately")
  endif()
  if(NOT DEFINED CMAKE_CUDA_ARCHITECTURES OR "${CMAKE_CUDA_ARCHITECTURES}" STREQUAL "")
    message(FATAL_ERROR "RDT CUDA worker requires an explicit CMAKE_CUDA_ARCHITECTURES list; native/default architecture inference is prohibited.")
  endif()
  set(_RDT_CUDA_ARCHITECTURES ${CMAKE_CUDA_ARCHITECTURES})
  list(REMOVE_DUPLICATES _RDT_CUDA_ARCHITECTURES)
  if(NOT "${_RDT_CUDA_ARCHITECTURES}" STREQUAL "${CMAKE_CUDA_ARCHITECTURES}")
    message(FATAL_ERROR "RDT CUDA architecture list contains duplicates: ${CMAKE_CUDA_ARCHITECTURES}")
  endif()
  set(_RDT_CUDA_REAL_COUNT 0)
  set(_RDT_CUDA_VIRTUAL_COUNT 0)
  foreach(_RDT_CUDA_ARCH IN LISTS CMAKE_CUDA_ARCHITECTURES)
    if(NOT _RDT_CUDA_ARCH MATCHES "^[0-9]+[af]?-(real|virtual)$")
      message(FATAL_ERROR "RDT CUDA architecture must explicitly identify a -real SASS or -virtual PTX target, not '${_RDT_CUDA_ARCH}'.")
    endif()
    if(_RDT_CUDA_ARCH MATCHES "-real$")
      math(EXPR _RDT_CUDA_REAL_COUNT "${_RDT_CUDA_REAL_COUNT} + 1")
    elseif(_RDT_CUDA_ARCH MATCHES "-virtual$")
      math(EXPR _RDT_CUDA_VIRTUAL_COUNT "${_RDT_CUDA_VIRTUAL_COUNT} + 1")
    endif()
  endforeach()
  if(_RDT_CUDA_REAL_COUNT LESS 1 OR NOT _RDT_CUDA_VIRTUAL_COUNT EQUAL 1)
    message(FATAL_ERROR "RDT CUDA requires one or more explicit SASS (-real) targets and exactly one PTX (-virtual) target.")
  endif()
  set(GGML_CUDA ON CACHE BOOL "" FORCE)
  message(STATUS "RDT CUDA backend requested for architectures: ${CMAKE_CUDA_ARCHITECTURES}")
else()
  set(GGML_CUDA OFF CACHE BOOL "" FORCE)
endif()
if(RDT_ENABLE_VULKAN)
  # Never silently produce a CPU-only worker when Vulkan was requested.
  find_program(RDT_GLSLC_EXECUTABLE
    NAMES glslc
    HINTS "$ENV{VULKAN_SDK}/Bin" "$ENV{VULKAN_SDK}/bin")
  if(NOT RDT_GLSLC_EXECUTABLE)
    message(FATAL_ERROR
      "RDT_ENABLE_VULKAN=ON requires the Vulkan SDK shader compiler (glslc). "
      "Install the Vulkan SDK and ensure glslc is discoverable.")
  endif()
  set(GGML_VULKAN ON CACHE BOOL "" FORCE)
  message(STATUS "RDT Vulkan backend requested; glslc: ${RDT_GLSLC_EXECUTABLE}")
else()
  set(GGML_VULKAN OFF CACHE BOOL "" FORCE)
  message(STATUS "RDT Vulkan backend disabled; building CPU qualification worker")
endif()
set(GGML_OPENCL OFF CACHE BOOL "" FORCE)
set(GGML_SYCL OFF CACHE BOOL "" FORCE)
set(GGML_HIP OFF CACHE BOOL "" FORCE)
set(GGML_METAL OFF CACHE BOOL "" FORCE)
option(RDT_ENABLE_ARM_DOTPROD
  "Build an ARM64 worker optimized for ARM dot-product instructions" OFF)

if(MSVC AND (
   CMAKE_GENERATOR_PLATFORM STREQUAL "ARM64"
   OR CMAKE_SYSTEM_PROCESSOR MATCHES "^(ARM64|arm64|aarch64)$"))
  # MSVC ARM requires GGML_NATIVE=ON. The portable worker keeps optional
  # instructions disabled. The separate optimized worker explicitly enables
  # dot-product code; Python selects it only after a Windows runtime CPU check.
  set(GGML_NATIVE ON CACHE BOOL "" FORCE)
  # ARMv8-A mandates FMA. Preseed this capability because the x64 cross-build
  # host cannot execute an ARM64 feature-probe binary.
  set(GGML_MACHINE_SUPPORTS_fma ON CACHE BOOL "" FORCE)
  if(RDT_ENABLE_ARM_DOTPROD)
    # Test compiler/intrinsic support without executing dot-product code on
    # the build host. Runtime selection is separately gated by Windows.
    include(CheckCXXSourceCompiles)
    set(_RDT_SAVED_REQUIRED_FLAGS "${CMAKE_REQUIRED_FLAGS}")
    string(APPEND CMAKE_REQUIRED_FLAGS " /arch:armv8.2")
    unset(RDT_COMPILER_SUPPORTS_ARM_DOTPROD CACHE)
    check_cxx_source_compiles(
      "#include <arm_neon.h>
       int main() {
         int8x16_t a = vdupq_n_s8(0), b = vdupq_n_s8(0);
         int32x4_t sum = vdupq_n_s32(0);
         sum = vdotq_s32(sum, a, b);
         return vgetq_lane_s32(sum, 0);
       }"
      RDT_COMPILER_SUPPORTS_ARM_DOTPROD
    )
    set(CMAKE_REQUIRED_FLAGS "${_RDT_SAVED_REQUIRED_FLAGS}")
    unset(_RDT_SAVED_REQUIRED_FLAGS)
    if(NOT RDT_COMPILER_SUPPORTS_ARM_DOTPROD)
      message(FATAL_ERROR
        "The compiler cannot build the optional ARM dot-product worker")
    endif()
    set(GGML_MACHINE_SUPPORTS_dotprod ON CACHE BOOL "" FORCE)
    foreach(feature i8mm sve sme)
      set("GGML_MACHINE_SUPPORTS_${feature}" OFF CACHE BOOL "" FORCE)
    endforeach()
    message(STATUS "RDT ARM dot-product compiler check passed")
  else()
    foreach(feature dotprod i8mm sve sme)
      set("GGML_MACHINE_SUPPORTS_${feature}" OFF CACHE BOOL "" FORCE)
    endforeach()
    message(STATUS "RDT portable ARM64 baseline worker")
  endif()
elseif(CMAKE_SYSTEM_NAME STREQUAL "Linux"
       AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(aarch64|arm64|ARM64)$"
       AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  # Build a portable ARM64 baseline by default. A separate dot-product worker
  # is allowed only after a compile-time intrinsic check; engine.py selects it
  # at runtime only when /proc/cpuinfo advertises ASIMDDP/DOTPROD.
  set(GGML_NATIVE OFF CACHE BOOL "" FORCE)
  if(RDT_ENABLE_ARM_DOTPROD)
    include(CheckCXXSourceCompiles)
    set(_RDT_SAVED_REQUIRED_FLAGS "${CMAKE_REQUIRED_FLAGS}")
    string(APPEND CMAKE_REQUIRED_FLAGS " -march=armv8.2-a+dotprod")
    unset(RDT_COMPILER_SUPPORTS_ARM_DOTPROD CACHE)
    check_cxx_source_compiles(
      "#include <arm_neon.h>
       int main() {
         int8x16_t a = vdupq_n_s8(0), b = vdupq_n_s8(0);
         int32x4_t sum = vdupq_n_s32(0);
         sum = vdotq_s32(sum, a, b);
         return vgetq_lane_s32(sum, 0);
       }"
      RDT_COMPILER_SUPPORTS_ARM_DOTPROD
    )
    set(CMAKE_REQUIRED_FLAGS "${_RDT_SAVED_REQUIRED_FLAGS}")
    unset(_RDT_SAVED_REQUIRED_FLAGS)
    if(NOT RDT_COMPILER_SUPPORTS_ARM_DOTPROD)
      message(FATAL_ERROR
        "The Linux ARM64 compiler cannot build the optional ARM dot-product worker")
    endif()
    set(GGML_MACHINE_SUPPORTS_dotprod ON CACHE BOOL "" FORCE)
    foreach(feature i8mm sve sme)
      set("GGML_MACHINE_SUPPORTS_${feature}" OFF CACHE BOOL "" FORCE)
    endforeach()
    message(STATUS "RDT Linux ARM dot-product compiler check passed")
  else()
    foreach(feature dotprod i8mm sve sme)
      set("GGML_MACHINE_SUPPORTS_${feature}" OFF CACHE BOOL "" FORCE)
    endforeach()
    message(STATUS "RDT Linux portable ARM64 baseline worker")
  endif()
elseif(CMAKE_SYSTEM_NAME STREQUAL "Linux"
       AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(x86_64|amd64|AMD64)$")
  if(RDT_ENABLE_ARM_DOTPROD)
    message(FATAL_ERROR
      "RDT_ENABLE_ARM_DOTPROD requires MSVC ARM64 or Linux ARM64 with GCC/Clang")
  endif()
  set(GGML_NATIVE OFF CACHE BOOL "" FORCE)
  # GGML 0.26 derives its option defaults from GGML_NATIVE_DEFAULT, which
  # remains ON on a native x64 runner even when GGML_NATIVE is forced OFF.
  # Explicitly pin every optional x86 feature OFF for the x86-64-v1 worker.
  foreach(feature SSE42 AVX AVX_VNNI AVX2 BMI2 FMA F16C AVX512
                  AVX512_VBMI AVX512_VNNI AVX512_BF16
                  AMX_TILE AMX_INT8 AMX_BF16)
    set("GGML_${feature}" OFF CACHE BOOL "" FORCE)
  endforeach()
  message(STATUS "RDT portable x86-64-v1 baseline worker")
else()
  if(RDT_ENABLE_ARM_DOTPROD)
    message(FATAL_ERROR
      "RDT_ENABLE_ARM_DOTPROD requires MSVC ARM64 or Linux ARM64 with GCC/Clang")
  endif()
  set(GGML_NATIVE OFF CACHE BOOL "" FORCE)
endif()
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
if(RDT_ENABLE_VULKAN)
  if(NOT RDT_WHISPER_CPP_SOURCE_IS_GIT)
    message(FATAL_ERROR "RDT Vulkan selector mapping requires the pinned whisper.cpp Git checkout.")
  endif()
  if(NOT EXISTS "${_RDT_VK_PATCH}")
    message(FATAL_ERROR "RDT_ENABLE_VULKAN requires the repository-owned physical-selector patch.")
  endif()

  if(NOT _RDT_VK_ALREADY_PATCHED)
    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${_RDT_VK_APPLY_ROOT}" apply ${_RDT_VK_APPLY_PREFIX}
        --check --whitespace=error "${_RDT_VK_PATCH}"
      RESULT_VARIABLE _RDT_VK_APPLY_CHECK_RESULT
      ERROR_VARIABLE _RDT_VK_APPLY_CHECK_ERROR
    )
    if(NOT _RDT_VK_APPLY_CHECK_RESULT EQUAL 0)
      message(FATAL_ERROR "Pinned GGML does not accept the exact RDT Vulkan selector patch: ${_RDT_VK_APPLY_CHECK_ERROR}")
    endif()

    execute_process(
      COMMAND "${GIT_EXECUTABLE}" -C "${_RDT_VK_APPLY_ROOT}" apply ${_RDT_VK_APPLY_PREFIX}
        --whitespace=error "${_RDT_VK_PATCH}"
      RESULT_VARIABLE _RDT_VK_APPLY_RESULT
      ERROR_VARIABLE _RDT_VK_APPLY_ERROR
    )
    if(NOT _RDT_VK_APPLY_RESULT EQUAL 0)
      message(FATAL_ERROR "Could not apply the RDT Vulkan selector patch: ${_RDT_VK_APPLY_ERROR}")
    endif()

    set(_RDT_VK_ALREADY_PATCHED TRUE)
    file(READ "${_RDT_VK_SOURCE_FILE}" _RDT_VK_SOURCE_TEXT)
    foreach(_RDT_VK_MARKER
        "RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_V1"
        "RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_PROC_V1"
        "RDT_WHISPER_VULKAN_PHYSICAL_IDENTITY_V1"
        "RDT_WHISPER_VULKAN_PHYSICAL_IDENTITY_PROC_V1"
        "rdt_whisper_vk_physical_device_identity"
        "rdt_whisper_vk_physical_device_index"
        "ggml_backend_vk_reg_get_proc_address")
      string(FIND "${_RDT_VK_SOURCE_TEXT}" "${_RDT_VK_MARKER}" _RDT_VK_MARKER_POSITION)
      if(_RDT_VK_MARKER_POSITION EQUAL -1)
        message(FATAL_ERROR "Applied RDT Vulkan source patch is incomplete; missing ${_RDT_VK_MARKER}.")
      endif()
    endforeach()
    rdt_assert_exact_vulkan_selector_status()
    rdt_verify_exact_vulkan_selector_diff()
  endif()

  message(STATUS "RDT Vulkan physical-device selector mapping verified")
endif()

add_subdirectory("${WHISPER_CPP_SOURCE}" whisper.cpp)

if(MSVC AND CMAKE_GENERATOR_PLATFORM STREQUAL "ARM64"
   AND RDT_ENABLE_ARM_DOTPROD)
  # Apply the ARMv8.2 target to the actual GGML CPU implementation,
  # not just to the compiler capability test.
  if(NOT TARGET ggml-cpu)
    message(FATAL_ERROR
      "Optimized ARM build expected the ggml-cpu target, but it was not created")
  endif()
  target_compile_options(ggml-cpu PRIVATE /arch:armv8.2)
  message(STATUS "RDT ARM dot-product target enabled on ggml-cpu")
elseif(CMAKE_SYSTEM_NAME STREQUAL "Linux"
       AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(aarch64|arm64|ARM64)$"
       AND RDT_ENABLE_ARM_DOTPROD)
  # Scope ARMv8.2 instructions to GGML's CPU implementation so the entire
  # worker does not need to assume the optimized CPU feature set.
  if(NOT TARGET ggml-cpu)
    message(FATAL_ERROR
      "RDT Linux ARM dot-product build expected the ggml-cpu target, but it was not created")
  endif()
  target_compile_options(ggml-cpu PRIVATE -march=armv8.2-a+dotprod)
  message(STATUS "RDT Linux ARM dot-product target enabled on ggml-cpu")
endif()

add_executable(rdt_whisper_worker rdt_whisper_worker.cpp)
target_compile_features(rdt_whisper_worker PRIVATE cxx_std_17)
target_include_directories(rdt_whisper_worker PRIVATE "${WHISPER_CPP_SOURCE}/ggml/include")
target_link_libraries(rdt_whisper_worker PRIVATE whisper)
target_compile_definitions(rdt_whisper_worker PRIVATE
  RDT_WHISPER_CPP_COMMIT="${RDT_WHISPER_CPP_COMMIT}"
  RDT_ENABLE_CUDA=$<BOOL:${RDT_ENABLE_CUDA}>
  RDT_ENABLE_VULKAN=$<BOOL:${RDT_ENABLE_VULKAN}>
)
if(MSVC)
  target_compile_options(rdt_whisper_worker PRIVATE /W4 /permissive- /EHsc)
  target_compile_definitions(rdt_whisper_worker PRIVATE _CRT_SECURE_NO_WARNINGS NOMINMAX WIN32_LEAN_AND_MEAN)
endif()
set_target_properties(rdt_whisper_worker PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
  RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_BINARY_DIR}/bin"
  RUNTIME_OUTPUT_DIRECTORY_RELWITHDEBINFO "${CMAKE_BINARY_DIR}/bin"
  RUNTIME_OUTPUT_DIRECTORY_MINSIZEREL "${CMAKE_BINARY_DIR}/bin")
