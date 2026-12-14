import copy
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SRC_TAURI = ROOT / "rdt_connect/src-tauri"
COMMON_CONFIG = SRC_TAURI / "tauri.conf.json"
LINUX_CONFIG = SRC_TAURI / "tauri.linux.conf.json"
BUILD_RS = SRC_TAURI / "build.rs"
OLD_RESTORER = SRC_TAURI / "build_support/linux_resource_symlinks.rs"
OLD_RESTORER_TEST = SRC_TAURI / "tests/linux_resource_symlinks.rs"
WORKFLOW = ROOT / ".github/workflows/linux-native-qualification.yml"

RESOURCE_KEY = "resources/rdt_voice_backend"
RESOURCE_SOURCE = "resources/rdt_voice_backend"
RESOURCE_DESTINATION = "/usr/lib/RDT Connect/rdt_voice_backend"

EXPECTED_LINKS = (
    "libavcodec.so -> libavcodec.so.63.24.100",
    "libavcodec.so.63 -> libavcodec.so.63.24.100",
    "libavdevice.so -> libavdevice.so.63.5.100",
    "libavdevice.so.63 -> libavdevice.so.63.5.100",
    "libavfilter.so -> libavfilter.so.12.8.100",
    "libavfilter.so.12 -> libavfilter.so.12.8.100",
    "libavformat.so -> libavformat.so.63.5.100",
    "libavformat.so.63 -> libavformat.so.63.5.100",
)

def merge_patch(target, patch):
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    if not isinstance(target, dict):
        target = {}
    else:
        target = copy.deepcopy(target)

    for key, value in patch.items():
        if value is None:
            target.pop(key, None)
        else:
            target[key] = merge_patch(target.get(key), value)
    return target


def test_linux_overlay_removes_only_backend_from_regular_resources():
    common = json.loads(COMMON_CONFIG.read_text(encoding="utf-8"))
    overlay = json.loads(LINUX_CONFIG.read_text(encoding="utf-8"))
    original = common["bundle"]["resources"]
    assert original[RESOURCE_KEY] == "rdt_voice_backend"
    assert overlay["bundle"]["resources"][RESOURCE_KEY] is None

    resolved = merge_patch(common, overlay)
    actual = resolved["bundle"]["resources"]
    # Apply every Linux overlay resource directive: null removes a common
    # resource, while non-null entries add or replace Linux-only mappings.
    expected = dict(original)
    for key, value in overlay["bundle"]["resources"].items():
        if value is None:
            expected.pop(key, None)
        else:
            expected[key] = value

    assert actual == expected
    assert RESOURCE_KEY not in actual
    assert actual["resources/linux-third-party-notices"] == "third_party_notices"
    assert "resources/third_party_notices" not in actual


def test_deb_custom_directory_mapping_uses_installed_backend_path():
    linux = json.loads(LINUX_CONFIG.read_text(encoding="utf-8"))
    files = linux["bundle"]["linux"]["deb"]["files"]
    assert files[RESOURCE_DESTINATION] == RESOURCE_SOURCE


def test_appimage_custom_directory_mapping_uses_usr_path():
    linux = json.loads(LINUX_CONFIG.read_text(encoding="utf-8"))
    files = linux["bundle"]["linux"]["appimage"]["files"]
    assert files[RESOURCE_DESTINATION] == RESOURCE_SOURCE
    assert RESOURCE_DESTINATION.startswith("/usr/")


def test_obsolete_post_tauri_build_hook_is_removed():
    source = BUILD_RS.read_text(encoding="utf-8")
    assert "tauri_build::build();" in source
    assert "linux_resource_symlinks" not in source
    assert not OLD_RESTORER.exists()
    assert not OLD_RESTORER_TEST.exists()


def test_deb_qualification_checks_real_symlink_types_and_targets():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    verifier_path = ROOT / ".github/scripts/verify-packaged-linux-ffmpeg.py"
    verifier = verifier_path.read_text(encoding="utf-8")
    helper_path = ROOT / ".github/scripts/repair-packaged-linux-ffmpeg-symlinks.py"
    helper = helper_path.read_text(encoding="utf-8")

    extraction = workflow.index('dpkg-deb -x "$DEB" "$PRE_INSTALL_ROOT"')
    preinstall = workflow.index("--phase preinstall --inventory-only")
    apt_install = workflow.index('bash /workspace/.github/scripts/ubuntu-apt.sh install -y --no-install-recommends "$DEB"')
    assert extraction < preinstall < apt_install

    prefix = "python3 .github/scripts/repair-packaged-linux-ffmpeg-symlinks.py "
    commands = [
        line.strip().split()[2]
        for line in workflow.splitlines()
        if line.strip().startswith(prefix)
    ]
    assert commands == ["repair", "verify", "verify-listing", "verify"]
    assert "rdt-linux-backend-bundle.json" in helper
    assert "def verify_symlinks(" in helper
    assert "def verify_inventory(" in verifier
    assert "path.is_symlink()" in verifier
    assert "for ffmpeg_link in" not in workflow

def test_appimage_qualification_checks_symlink_inventory():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    helper_path = ROOT / ".github/scripts/repair-packaged-linux-ffmpeg-symlinks.py"
    helper = helper_path.read_text(encoding="utf-8")

    inventory = workflow.index(
        'unsquashfs -ll -offset "$APPIMAGE_OFFSET" "$APPIMAGE"'
    )
    check = workflow.index(
        "repair-packaged-linux-ffmpeg-symlinks.py verify-listing"
    )
    pass_marker = workflow.index("APPIMAGE_PRIVATE_FFMPEG_SYMLINKS=PASS")

    assert inventory < check < pass_marker
    assert '--listing "$RUNNER_TEMP/rdt-linux-qualification/appimage-files.txt"' in workflow
    assert "def verify_appimage_listing(" in helper
    assert "rdt-linux-backend-bundle.json" in helper

def test_generated_backend_is_prepared_before_tauri_packaging():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    prepare = workflow.index("bash rdt_connect/scripts/prepare-linux-bundle.sh")
    executable_check = workflow.index(
        "test -x rdt_connect/src-tauri/resources/rdt_voice_backend/rdt_voice_backend"
    )
    tauri_build = workflow.index(
        "npx --no-install tauri build --config src-tauri/tauri.linux.conf.json"
    )
    assert prepare < executable_check < tauri_build


def test_linux_prepare_promotes_the_complete_backend_tree():
    prepare = ROOT / "rdt_connect/scripts/prepare-linux-bundle.sh"
    workflow = WORKFLOW.read_text(encoding="utf-8")
    source = prepare.read_text(encoding="utf-8")
    assert 'TARGET="${RESOURCE_ROOT}/rdt_voice_backend"' in source
    assert 'mv -- "${STAGE_ROOT}" "${TARGET}"' in source
    assert "RDT_REQUIRE_CUDA=ON RDT_REQUIRE_VULKAN=ON" in workflow
    assert "prepare-linux-bundle.sh" in workflow


def test_preinstall_and_installed_ffmpeg_verification_remain_strict():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    verifier_path = ROOT / ".github/scripts/verify-packaged-linux-ffmpeg.py"
    verifier = verifier_path.read_text(encoding="utf-8")

    extraction = workflow.index(
        'dpkg-deb -x "$DEB" "$PRE_INSTALL_ROOT"'
    )
    preinstall = workflow.index("--phase preinstall --inventory-only")
    apt_install = workflow.index(
        'bash /workspace/.github/scripts/ubuntu-apt.sh install -y --no-install-recommends "$DEB"'
    )

    verifier_calls = [
        match.start()
        for match in __import__("re").finditer(
            r"verify-packaged-linux-ffmpeg\.py", workflow
        )
    ]
    post_install_calls = [position for position in verifier_calls if position > apt_install]

    assert extraction < preinstall < apt_install
    assert post_install_calls
    assert (
        "phase: str = 'installed'" in verifier
        or 'phase: str = "installed"' in verifier
        or "--phase installed" in workflow[apt_install:]
    )
    assert "path.is_symlink()" in verifier
    assert "os.readlink(path)" in verifier
    assert "inventory mismatch" in verifier.lower()

def test_deb_repack_restores_symlinks_in_final_archive():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    helper_path = ROOT / ".github/scripts/repair-packaged-linux-ffmpeg-symlinks.py"
    helper = helper_path.read_text(encoding="utf-8")
    helper_command = ".github/scripts/repair-packaged-linux-ffmpeg-symlinks.py"

    repair = workflow.index(f"python3 {helper_command} repair")
    rebuild = workflow.index(
        'dpkg-deb --root-owner-group --build "$DEB_SYMLINK_REBUILD_ROOT" "$DEB_REBUILT"'
    )
    archive_extract = workflow.index(
        'dpkg-deb --extract "$DEB" "$DEB_ARCHIVE_VERIFY_ROOT"'
    )
    archive_verify = workflow.index(
        f"python3 {helper_command} verify ",
        archive_extract,
    )
    archive_pass = workflow.index(
        "DEB_ARCHIVE_PRIVATE_FFMPEG_SYMLINKS=PASS",
        archive_verify,
    )

    appimage_inventory = workflow.index(
        'unsquashfs -ll -offset "$APPIMAGE_OFFSET" "$APPIMAGE"',
        archive_pass,
    )
    appimage_verify = workflow.index(
        f"python3 {helper_command} verify-listing",
        appimage_inventory,
    )
    final_extract = workflow.index(
        'dpkg-deb -x "$DEB" "$RUNNER_TEMP/rdt-linux-deb-root"',
        appimage_verify,
    )
    final_verify = workflow.index(
        f"python3 {helper_command} verify ",
        final_extract,
    )
    final_pass = workflow.index(
        "DEB_PRIVATE_FFMPEG_SYMLINKS=PASS",
        final_verify,
    )

    assert repair < rebuild < archive_extract < archive_verify < archive_pass
    assert archive_pass < appimage_inventory < appimage_verify
    assert appimage_verify < final_extract < final_verify < final_pass
    assert f"python3 {helper_command} repair" in workflow
    assert '--package-root "$DEB_SYMLINK_REBUILD_ROOT"' in workflow
    assert "rdt-linux-backend-bundle.json" in helper
    assert "filecmp.cmp" in helper
    assert "DEB_FFMPEG_SYMLINK_MDSUMS=PASS" in helper
    assert "for ffmpeg_link in" not in workflow
    assert 'DEB_IDENTITY_BEFORE="$(dpkg-deb --field "$DEB" Package Version Architecture Depends)"' in workflow
    assert 'DEB_IDENTITY_AFTER="$(dpkg-deb --field "$DEB_REBUILT" Package Version Architecture Depends)"' in workflow
    assert 'test "$DEB_IDENTITY_BEFORE" = "$DEB_IDENTITY_AFTER"' in workflow

def test_current_ffmpeg_alias_contract_covers_all_reported_aliases():
    assert len(EXPECTED_LINKS) == 8
    assert "libavfilter.so -> libavfilter.so.12.8.100" in EXPECTED_LINKS
    assert "libavformat.so -> libavformat.so.63.5.100" in EXPECTED_LINKS


# Expose module-level contract functions to native unittest discovery.
import unittest as _rdt_unittest_discovery

def load_tests(loader, standard_tests, pattern):
    for _rdt_test_function in (
        test_linux_overlay_removes_only_backend_from_regular_resources,
        test_deb_custom_directory_mapping_uses_installed_backend_path,
        test_appimage_custom_directory_mapping_uses_usr_path,
        test_obsolete_post_tauri_build_hook_is_removed,
        test_deb_qualification_checks_real_symlink_types_and_targets,
        test_appimage_qualification_checks_symlink_inventory,
        test_generated_backend_is_prepared_before_tauri_packaging,
        test_linux_prepare_promotes_the_complete_backend_tree,
        test_deb_repack_restores_symlinks_in_final_archive,
        test_current_ffmpeg_alias_contract_covers_all_reported_aliases,
        test_preinstall_and_installed_ffmpeg_verification_remain_strict,
    ):
        standard_tests.addTest(
            _rdt_unittest_discovery.FunctionTestCase(
                _rdt_test_function,
                description=_rdt_test_function.__name__,
            )
        )
    return standard_tests


import unittest as _unittest
from pathlib import Path as _Path


class LinuxInstalledCpuInferenceFlowContractTests(_unittest.TestCase):
    def test_clean_native_container_qualifies_installed_cpu_worker(self):
        root = _Path(__file__).resolve().parents[3]
        workflow = (
            root / ".github/workflows/linux-native-qualification.yml"
        ).read_text(encoding="utf-8")
        qualifier = (
            root / ".github/scripts/qualify-packaged-linux-backend.py"
        ).read_text(encoding="utf-8")

        marker = (
            "      - name: Install Debian package in a clean native "
            "container and run real inference"
        )
        start = workflow.index(marker)
        next_step = workflow.find("\n      - name:", start + len(marker))
        self.assertGreater(next_step, start)
        install_step = workflow[start:next_step]

        self.assertIn(
            'bash /workspace/.github/scripts/ubuntu-apt.sh install -y --no-install-recommends "$DEB"',
            install_step,
        )
        self.assertIn(
            'WORKER="$BACKEND_DIR/rdt_whisper_worker"',
            install_step,
        )
        self.assertIn('test -x "$WORKER"', install_step)
        self.assertIn('--worker "$WORKER"', install_step)
        self.assertIn('--fixture /fixture.wav', install_step)
        self.assertIn('--timeout-seconds 900', install_step)
        self.assertIn(
            "python3 /workspace/.github/scripts/"
            "qualify-packaged-linux-backend.py",
            install_step,
        )
        self.assertIn("if command -v ffmpeg", install_step)

        self.assertIn(
            '"RDT_WHISPER_WORKER_EXE": str(worker)',
            qualifier,
        )
        self.assertIn("verify_model_in_directory", qualifier)
        self.assertIn('base + "/v1/audio/transcriptions"', qualifier)
        self.assertIn('eng.get("inference_verified")', qualifier)
        self.assertIn('if "cpu" not in provider:', qualifier)
        self.assertIn(
            'report["actual_inference_completed"] = True',
            qualifier,
        )
        self.assertLess(
            qualifier.index('base + "/v1/audio/transcriptions"'),
            qualifier.index('if "cpu" not in provider:'),
        )
