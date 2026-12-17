from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
PATCH = ROOT / "backend/whisper_cpp/worker/patches/ggml-vulkan-physical-selector-v1.patch"
CMAKE = ROOT / "backend/whisper_cpp/worker/CMakeLists.txt"
LINUX_HELPER = ROOT / "backend/whisper_cpp/scripts/build-linux-worker.sh"
WORKER = ROOT / "backend/whisper_cpp/worker/rdt_whisper_worker.cpp"


def test_upstream_patch_maps_backend_index_to_raw_physical_ordinal():
    patch = PATCH.read_text(encoding="utf-8")
    assert "RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_V1" in patch
    assert "vk_instance.device_indices[backend_device_index]" in patch
    assert "static_cast<size_t>(-1)" in patch
    assert "rdt_whisper_vk_physical_device_index" in patch


def test_upstream_patch_registers_named_proc_address():
    patch = PATCH.read_text(encoding="utf-8")
    assert "RDT_WHISPER_VULKAN_PHYSICAL_SELECTOR_PROC_V1" in patch
    assert "ggml_backend_vk_reg_get_proc_address" in patch
    assert 'name, "rdt_whisper_vk_physical_device_index"' in patch
    assert "get_proc_address" in patch


def test_cmake_hook_verifies_and_applies_patch_before_upstream_add_subdirectory():
    cmake = CMAKE.read_text(encoding="utf-8")
    hook = cmake.index("RDT Vulkan physical-device selector mapping verified")
    dependency = cmake.index('add_subdirectory("${WHISPER_CPP_SOURCE}" whisper.cpp)')
    assert hook < dependency
    assert "cat-file -t HEAD:ggml" in cmake
    assert 'STREQUAL "tree"' in cmake
    assert 'STREQUAL "commit"' in cmake
    assert "rev-parse HEAD:ggml" in cmake
    assert "--check --whitespace=error" in cmake
    assert "--reverse --check --whitespace=error" in cmake
    assert "_RDT_VK_ACTUAL_DIFF" in cmake


def test_selector_patch_application_is_scoped_to_vulkan_variant():
    cmake = CMAKE.read_text(encoding="utf-8")
    linux_builder = (ROOT / "rdt_connect/scripts/prepare-linux-worker.sh").read_text(encoding="utf-8")
    windows_builder = (ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1").read_text(encoding="utf-8")

    shared_library_gate = cmake.index('set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)')
    vulkan_gate = cmake.index("if(RDT_ENABLE_VULKAN)", shared_library_gate)
    upstream_add = cmake.index('add_subdirectory("${WHISPER_CPP_SOURCE}" whisper.cpp)')
    vulkan_block = cmake[vulkan_gate:upstream_add]

    apply_command = 'COMMAND "${GIT_EXECUTABLE}" -C "${_RDT_VK_APPLY_ROOT}" apply'
    assert vulkan_block.count(apply_command) == 2
    assert vulkan_block.index(apply_command) < vulkan_block.rindex(apply_command)
    assert 'RDT Vulkan physical-device selector mapping verified' in vulkan_block
    assert vulkan_block.rstrip().endswith("endif()")

    assert '-DRDT_ENABLE_VULKAN="$vulkan"' in linux_builder
    assert '"-DRDT_ENABLE_VULKAN=$Vulkan"' in windows_builder
    assert '-S "$REPO_ROOT/backend/whisper_cpp/worker"' in linux_builder
    assert "backend/whisper_cpp/worker" in windows_builder


def test_linux_helper_allows_only_pristine_or_exact_reversible_patch():
    script = LINUX_HELPER.read_text(encoding="utf-8")
    assert "cat-file -t HEAD:ggml" in script
    assert '" M ggml/src/ggml-vulkan/ggml-vulkan.cpp"' in script
    assert '" m ggml"' in script
    assert '" M src/ggml-vulkan/ggml-vulkan.cpp"' in script
    assert "actual_diff" in script and "patch_text" in script
    assert "--reverse --check --whitespace=error" in script
    assert "byte-for-byte" in script


def test_worker_uses_mapping_proc_and_fails_closed():
    worker = WORKER.read_text(encoding="utf-8")
    assert "ggml_backend_reg_get_proc_address(" in worker
    assert '"rdt_whisper_vk_physical_device_index"' in worker
    assert "selector_index = get_physical_device_index(index);" in worker
    assert "std::numeric_limits<size_t>::max()" in worker
    assert "vulkan_physical_selector_mapping_unavailable" in worker
    assert "vulkan_physical_selector_mapping_invalid" in worker


def test_vulkan_uuid_export_markers_are_required_by_cmake():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    patch = (
        root / "worker" / "patches"
        / "ggml-vulkan-physical-selector-v1.patch"
    ).read_text(encoding="utf-8")
    cmake = (root / "worker" / "CMakeLists.txt").read_text(encoding="utf-8")
    worker = (root / "worker" / "rdt_whisper_worker.cpp").read_text(
        encoding="utf-8"
    )

    for marker in (
        "RDT_WHISPER_VULKAN_PHYSICAL_IDENTITY_V1",
        "RDT_WHISPER_VULKAN_PHYSICAL_IDENTITY_PROC_V1",
        "rdt_whisper_vk_physical_device_identity",
        "deviceUUID",
        "vendorID",
        "deviceID",
        "driverID",
        "driverVersion",
    ):
        assert marker in patch
    assert "vulkan-device-uuid" in worker
    assert 'std::cout << "DEVICE\\t4\\t"' in worker
    assert cmake.count("RDT_WHISPER_VULKAN_PHYSICAL_IDENTITY_V1") == 2
    assert cmake.count("RDT_WHISPER_VULKAN_PHYSICAL_IDENTITY_PROC_V1") == 2
    assert cmake.count("rdt_whisper_vk_physical_device_identity") == 2


def test_vulkan_pci_bdf_remains_preferred_over_uuid_fallback():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    worker = (root / 'worker' / 'rdt_whisper_worker.cpp').read_text(encoding='utf-8')
    pci_bdf_check = worker.index('if (props.device_id && std::regex_match(props.device_id, pci_bdf))')
    uuid_fallback = worker.index('} else if (have_vulkan_identity && rdt_vulkan_uuid_nonzero(vulkan_uuid))')
    assert pci_bdf_check < uuid_fallback
    assert 'if (out.provider == "vulkan" && out.identity_kind != "pci-bdf")' in worker
