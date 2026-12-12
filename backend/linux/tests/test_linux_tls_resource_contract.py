import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


class LinuxTlsTauriResourceContractTests(unittest.TestCase):
    def test_private_ffmpeg_loops_keep_executable_marker_unique(self):
        builder = (
            ROOT / "backend/linux/scripts/build-linux-ffmpeg.sh"
        ).read_text(encoding="utf-8")

        self.assertEqual(
            builder.count('  done <<<"$DEPENDENCIES"'),
            1,
        )
        self.assertEqual(
            builder.count("""  done < <(printf '%s\\n' "$DEPENDENCIES")"""),
            1,
        )
        self.assertIn("PRIVATE_FFMPEG_DEPENDENCY_COUNT=0", builder)
        self.assertIn("PRIVATE_FFMPEG_SHARED_LIBRARY_RPATH_COUNT=", builder)

    def test_private_ffmpeg_shared_objects_receive_sibling_origin_rpath(self):
        helper = (
            ROOT / "backend/linux/scripts/set-private-ffmpeg-rpath.sh"
        ).read_text(encoding="utf-8")
        builder = (
            ROOT / "backend/linux/scripts/build-linux-ffmpeg.sh"
        ).read_text(encoding="utf-8")

        self.assertIn('elif (($# == 2)) && [[ "$1" == "--library" ]]; then', helper)
        self.assertIn("PRIVATE_RPATH='$ORIGIN'", helper)
        self.assertIn("PRIVATE_RPATH='$ORIGIN/../lib'", helper)
        self.assertIn("grep -Fq '(SONAME)'", helper)
        self.assertIn(
            '"$SCRIPT_DIR/set-private-ffmpeg-rpath.sh" --library "$library"',
            builder,
        )
        self.assertIn("PRIVATE_FFMPEG_SHARED_LIBRARY_RPATH_COUNT=", builder)
        self.assertIn("PRIVATE_FFMPEG_SHARED_LIBRARY_DEPENDENCIES=PASS", builder)

    def test_linux_rpath_gate_proves_shared_library_dependency_resolution(self):
        workflow = (
            ROOT / ".github/workflows/linux-native-qualification.yml"
        ).read_text(encoding="utf-8")
        start = workflow.index(
            "      - name: Prove executable and shared-library ORIGIN DT_RPATH"
        )
        end = workflow.index("  select_linux_matrix:", start)
        step = workflow[start:end]

        self.assertIn('--library "$TEST_ROOT/lib/libprobe-consumer.so"', step)
        self.assertIn("env -u LD_LIBRARY_PATH ldd", step)
        self.assertIn("libprobe-dependency.so", step)
        self.assertIn("grep -Fq '[$ORIGIN]'", step)

    def test_linux_override_maps_the_notice_directory(self):
        config = json.loads(
            (ROOT / "rdt_connect/src-tauri/tauri.linux.conf.json").read_text(
                encoding="utf-8"
            )
        )
        resources = config["bundle"]["resources"]
        self.assertEqual(
            resources["resources/linux-third-party-notices"],
            "third_party_notices",
        )
        self.assertIsNone(resources["resources/third_party_notices"])

    def test_rust_test_step_creates_and_cleans_both_temporary_resources(self):
        workflow = (
            ROOT / ".github/workflows/linux-native-qualification.yml"
        ).read_text(encoding="utf-8")
        start = workflow.index(
            "      - name: Run shared Rust Linux TLS tests"
        )
        end = workflow.index(
            "      - name: Fetch and validate pinned whisper.cpp source",
            start,
        )
        step = workflow[start:end]

        self.assertIn(
            'TEMP_LINUX_NOTICES="$RESOURCE_ROOT/linux-third-party-notices"',
            step,
        )
        self.assertIn(
            'trap \'rm -rf -- "$TEMP_BACKEND" "$TEMP_LINUX_NOTICES"\' EXIT',
            step,
        )
        self.assertIn(
            'mkdir -p "$TEMP_BACKEND" "$TEMP_LINUX_NOTICES"',
            step,
        )
        self.assertIn(
            '> "$TEMP_LINUX_NOTICES/.qualification-placeholder"',
            step,
        )
        self.assertIn(
            "python3 backend/linux/tests/test_linux_tls_resource_contract.py -v",
            step,
        )


    def test_deep_link_trait_import_matches_supported_desktop_targets(self):
        import re
        source = (ROOT / "rdt_connect/src-tauri/src/main.rs").read_text(
            encoding="utf-8"
        )
        self.assertRegex(
            source,
            r'#\[cfg\(any\(target_os = "macos", windows, target_os = "linux"\)\)\]\s*use tauri_plugin_deep_link::DeepLinkExt;',
        )

    def test_about_item_is_guarded_for_macos(self):
        import re
        source = (ROOT / "rdt_connect/src-tauri/src/main.rs").read_text(
            encoding="utf-8"
        )
        self.assertRegex(
            source,
            r'#\[cfg\(target_os = "macos"\)\]\s+let about_item = MenuItem::with_id\(app, "tray-about-app"',
        )


    def test_sha256_file_helper_is_available_to_linux_tls(self):
        import re
        source = (ROOT / "rdt_connect/src-tauri/src/main.rs").read_text(
            encoding="utf-8"
        )
        self.assertRegex(
            source,
            r'#\[cfg\(any\(windows, target_os = "linux"\)\)\]\s*fn sha256_file_hex\(',
        )
        tls = (ROOT / "rdt_connect/src-tauri/src/linux_tls.rs").read_text(
            encoding="utf-8"
        )
        self.assertIn("sha256_file_hex", tls)

    def test_macos_about_handlers_are_gated(self):
        import re
        source = (ROOT / "rdt_connect/src-tauri/src/main.rs").read_text(
            encoding="utf-8"
        )
        for arm in ('"about-app" => {', '"tray-about-app" => {'):
            self.assertRegex(
                source,
                r'#\[cfg\(target_os = "macos"\)\]\s*'
                + re.escape(arm),
            )


if __name__ == "__main__":
    unittest.main()
