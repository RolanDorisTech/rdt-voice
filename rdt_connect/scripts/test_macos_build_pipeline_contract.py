from pathlib import Path
import json
import unittest
import importlib.util
import tempfile

ROOT = Path(__file__).resolve().parents[1]


class MacOSBuildPipelineContractTests(unittest.TestCase):
    def test_release_pipeline_uses_custom_dmg_after_shader_deduplication(self):
        script = (ROOT / "scripts/build-macos-with-marker.sh").read_text(encoding="utf-8")
        builder = (ROOT / "scripts/build-custom-dmg.py").read_text(encoding="utf-8")
        app_build = script.index('npm run tauri -- build --bundles app')
        dedupe = script.index('dedupe-macos-mlx-metallib.py" "$APP_BUNDLE"', app_build)
        verify_app = script.index('"$APP_BUNDLE" --verify-only', dedupe)
        app_only_exit = script.index('if [[ "$APP_ONLY" == "1" ]]')
        custom_bundle = script.index('python3 "$ROOT/scripts/build-custom-dmg.py"')
        self.assertLess(app_build, dedupe)
        self.assertLess(dedupe, verify_app)
        self.assertLess(verify_app, custom_bundle)
        self.assertLess(app_only_exit, custom_bundle)
        self.assertNotIn('bundle --bundles dmg', script)
        self.assertIn(
            'Path("mlx.metallib"): "mlx/mlx.metallib"',
            (ROOT / "scripts/dedupe-macos-mlx-metallib.py").read_text(encoding="utf-8"),
        )
        self.assertIn(
            'Path("mlx/lib/mlx.metallib"): "../mlx.metallib"',
            (ROOT / "scripts/dedupe-macos-mlx-metallib.py").read_text(encoding="utf-8"),
        )
        self.assertIn('dedupe-macos-mlx-metallib.py', builder)
        self.assertIn('"--verify-only"', builder)
        self.assertIn('"--max-app-mib"', builder)

    def test_candidate_build_outputs_are_redirectable(self):
        script = (ROOT / "scripts/build-macos-with-marker.sh").read_text(encoding="utf-8")
        prepare = (ROOT / "scripts/prepare-macos-bundle.sh").read_text(encoding="utf-8")
        self.assertIn('RDT_CARGO_TARGET_DIR:-$ROOT/build/rdt-connect-${MARKER}-cargo-target', script)
        self.assertIn('refusing to use the protected historical src-tauri/target directory', script)
        self.assertIn('export CARGO_TARGET_DIR RDT_MACOS_BUILD_STAGING_ROOT', script)
        self.assertIn('RDT_MACOS_BUILD_STAGING_ROOT:-$PROJECT_DIR/build', prepare)
        self.assertIn('RESOURCES="$PROJECT_DIR/src-tauri/resources"', prepare)

    def test_custom_visual_inspection_build_skips_updater_signing(self):
        package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        command = package["scripts"]["build:desktop:custom-dmg:macos"]
        self.assertIn('RDT_SKIP_UPDATER_ARTIFACTS=1', command)
        self.assertIn('RDT_BUILD_APP_ONLY=1', command)

    def test_candidate_copy_preserves_source_and_excludes_existing_build_artifacts(self):
        script_path = ROOT / "scripts/create-macos-candidate-copy.py"
        spec = importlib.util.spec_from_file_location("candidate_copy", script_path)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "candidate"
            (source / "rdt_connect").mkdir(parents=True)
            (source / "backend/apple").mkdir(parents=True)
            (source / "rdt_connect/package.json").write_text("{}")
            (source / "backend/apple/server.py").write_text("# active backend")
            (source / "rdt_connect/build/old-target").mkdir(parents=True)
            (source / "rdt_connect/build/old-target/output").write_text("preserve outside")
            (source / "rdt_connect/node_modules").mkdir(parents=True)
            (source / "rdt_connect/node_modules/typescript").mkdir()
            module.create_candidate(source, destination)
            self.assertTrue((destination / "backend/apple/server.py").is_file())
            self.assertFalse((destination / "rdt_connect/build").exists())
            self.assertTrue((destination / "rdt_connect/node_modules").is_symlink())
            self.assertTrue((source / "rdt_connect/build/old-target/output").is_file())
            with self.assertRaises(RuntimeError):
                module.create_candidate(source, destination)


    def test_backend_provenance_is_locked_through_packaging(self):
        prepare = (ROOT / "scripts/prepare-macos-bundle.sh").read_text(encoding="utf-8")
        preserve = (ROOT / "scripts/prepare-macos-bundle-preserve.sh").read_text(encoding="utf-8")
        build = (ROOT / "scripts/build-macos-with-marker.sh").read_text(encoding="utf-8")

        for packager in (prepare, preserve):
            self.assertIn('backend/apple/server.py', packager)
            self.assertIn('RDT_VOICE_BACKEND_SOURCE', packager)
            self.assertIn('verify-macos-backend-provenance.py" create', packager)
            self.assertIn('--source "$CONNECT_BACKEND_SOURCE"', packager)
            self.assertIn('--patcher "$SCRIPT_DIR/patch_desktop_backend.py"', packager)
            self.assertIn('--staged "$STAGE/server.py"', packager)

        self.assertIn('backend/apple/server.py', build)
        self.assertIn('RDT_VOICE_BACKEND_SOURCE', build)
        self.assertIn('python3 "$PROVENANCE_TOOL" verify \\\n', build)
        self.assertIn('python3 "$PROVENANCE_TOOL" verify-app-copy \\\n', build)
        self.assertIn('--source "$CONNECT_BACKEND_SOURCE"', build)
        self.assertIn('--source-resource-dir "$ROOT/src-tauri/resources/rdt_voice_backend"', build)
        self.assertIn('src-tauri/resources/rdt_voice_backend', build)
        self.assertIn('--resource-dir "$APP_RESOURCES/rdt_voice_backend"', build)
        self.assertEqual(build.count('python3 "$PROVENANCE_TOOL" verify \\\n'), 1)



    def test_macOS_packagers_require_staged_hush_contract_before_pyinstaller(self):
        for name in ("prepare-macos-bundle.sh", "prepare-macos-bundle-preserve.sh"):
            script = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            transform = script.index('"$PY" "$SCRIPT_DIR/patch_desktop_backend.py"')
            hush_check = script.index('test-hush-private-mode-contract.py" --staged-server')
            pyinstaller = script.index('"$PY" -m PyInstaller')
            self.assertLess(transform, hush_check)
            self.assertLess(hush_check, pyinstaller)

    def test_macOS_packagers_require_authoritative_sequence_marker(self):
        for name in ("prepare-macos-bundle.sh", "prepare-macos-bundle-preserve.sh"):
            script = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertIn('MARKER_FILE="$SCRIPT_DIR/build-id-sequence.txt"', script)
            self.assertIn('SEQUENCE_MARKER="$(tr -d', script)
            self.assertIn('=~ ^1[A-KM-Z][0-9]{2}$', script)
            self.assertIn('"$RDT_BUILD_ID" != "$SEQUENCE_MARKER"', script)
            self.assertIn('export RDT_BUILD_ID="$SEQUENCE_MARKER"', script)
            self.assertIn('inherited RDT_BUILD_ID conflicts', script)




    def test_app_size_gate_uses_the_620mb_finder_ceiling_without_old_560mib_warning(self):
        script = (ROOT / "scripts/build-macos-with-marker.sh").read_text(encoding="utf-8")
        builder = (ROOT / "scripts/build-custom-dmg.py").read_text(encoding="utf-8")
        self.assertIn('--max-app-mib "590"', script)
        self.assertNotIn("--target-app-mib", script)
        self.assertNotIn("560", script)
        self.assertIn('"590",', builder)

    def test_compile_time_image_preflight_runs_before_tauri_compilation(self):
        script = (ROOT / "scripts/build-macos-with-marker.sh").read_text(encoding="utf-8")
        self.assertIn("preflight-macos-compile-assets.py", script)
        self.assertLess(
            script.index("preflight-macos-compile-assets.py"),
            script.index("npm run tauri -- build --bundles app"),
        )
        preflight = ROOT / "scripts/preflight-macos-compile-assets.py"
        self.assertTrue(preflight.is_file())


    def test_compile_input_guard_uses_canonical_parent_model_lock(self):
        script = (ROOT / "scripts/build-macos-with-marker.sh").read_text(encoding="utf-8")
        self.assertIn('"$ROOT/../backend/rdt_model_lock.json"', script)
        self.assertNotIn('"$ROOT/backend/rdt_model_lock.json"', script)

    def test_configured_macos_info_plist_exists_and_is_valid(self):
        import json
        import plistlib
        from pathlib import Path

        desktop = Path(__file__).resolve().parents[1]
        config = json.loads(
            (desktop / "src-tauri/tauri.conf.json").read_text(encoding="utf-8")
        )
        relative = config["bundle"]["macOS"].get("infoPlist")
        self.assertIsInstance(relative, str)
        plist_path = desktop / "src-tauri" / relative
        self.assertTrue(
            plist_path.is_file(),
            f"Configured macOS Info.plist is missing: {plist_path}",
        )
        with plist_path.open("rb") as stream:
            value = plistlib.load(stream)
        self.assertIsInstance(value, dict)


    def test_preserve_packager_uses_canonical_source_assets_and_verifies_candidate_assets(self):
        preserve = (ROOT / "scripts/prepare-macos-bundle-preserve.sh").read_text(encoding="utf-8")

        logical_lines = []
        pending = ""
        for raw_line in preserve.splitlines():
            line = raw_line.strip()
            if line.endswith("\\"):
                pending += line[:-1] + " "
            else:
                logical_lines.append(pending + line)
                pending = ""
        if pending:
            logical_lines.append(pending)

        normalized = " ".join(" ".join(logical_lines).split())

        self.assertIn('if [[ ! -d "$REPO_ROOT/assets" || -L "$REPO_ROOT/assets" ]]; then', normalized)
        self.assertIn('if [[ ! -s "$REPO_ROOT/assets/rdt_logo_BIG_yellow_halo_trans_bg.png" || -L "$REPO_ROOT/assets/rdt_logo_BIG_yellow_halo_trans_bg.png" ]]; then', normalized)
        self.assertNotIn('if [[ ! -d "$RESOURCES/rdt_voice_web/assets" ]]', normalized)
        self.assertNotIn('cp -R "$REPO_ROOT/assets/." "$WEB/assets/"', normalized)

        self.assertIn('"$PY" "$SCRIPT_DIR/stage-macos-voice-assets.py"', normalized)
        self.assertIn('"$REPO_ROOT" "$VOICE_WEB_SOURCE" "$WEB" "$NEXT_RESOURCES/rdt_voice_web_manifest.json"', normalized)
        self.assertIn('"$VOICE_WEB_SOURCE" "$WEB" "$WEB/assets"', normalized)
        self.assertLess(normalized.index("stage-macos-voice-assets.py"), normalized.index("verify-alpha-r99-staging.py"))


    def test_offline_runtime_index_provenance_failure_reports_expected_and_actual_hashes(self):
        helper = (ROOT / "scripts/prepare-offline-runtime.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("actual_index_sha256 = sha256(index_path)", helper)
        self.assertIn("if actual_index_sha256 != source_index_sha256:", helper)
        self.assertIn("expected manifest SHA-256={source_index_sha256}", helper)
        self.assertIn("actual staged SHA-256={actual_index_sha256}", helper)
        self.assertIn("path={index_path}", helper)


    def test_preserve_packager_uses_manifest_pinned_asset_stager(self):
        preserve = (ROOT / "scripts/prepare-macos-bundle-preserve.sh").read_text(encoding="utf-8")

        logical_lines = []
        pending = ""
        for raw_line in preserve.splitlines():
            line = raw_line.strip()
            if line.endswith("\\"):
                pending += line[:-1] + " "
            else:
                logical_lines.append(pending + line)
                pending = ""
        if pending:
            logical_lines.append(pending)

        normalized = " ".join(" ".join(logical_lines).split())

        stage_call = (
            '"$PY" "$SCRIPT_DIR/stage-macos-voice-assets.py" '
            '"$REPO_ROOT" "$VOICE_WEB_SOURCE" "$WEB" '
            '"$NEXT_RESOURCES/rdt_voice_web_manifest.json"'
        )
        self.assertIn(stage_call, normalized)
        self.assertNotIn('cp -R "$REPO_ROOT/assets/." "$WEB/assets/"', normalized)
        self.assertNotIn("TAURI_CLI", normalized)
        self.assertNotIn("node_modules/.bin/tauri", normalized)
        self.assertIn('"$VOICE_WEB_SOURCE" "$WEB" "$WEB/assets"', normalized)
        self.assertLess(normalized.index(stage_call), normalized.index("prepare-offline-runtime.py"))
        self.assertLess(normalized.index(stage_call), normalized.index("verify-alpha-r99-staging.py"))

    def test_manifest_asset_stager_preserves_voice_logo_and_copies_connect_support_only(self):
        stager_path = ROOT / "scripts/stage-macos-voice-assets.py"
        spec = importlib.util.spec_from_file_location("stage_macos_voice_assets", stager_path)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)

        support_names = (
            "RDT_Connect_Installation_Guide.png",
            "rdt-connect-server-running.png",
            "rdt-connect-server-stopped.png",
            "rdt-connect-windows-installation.png",
            "rdt-voice-EasySetup.png",
            "rdt-voice-ui.png",
            "rdt_logo_BIG_yellow_halo_trans_bg.png",
        )

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repo = base / "repo"
            voice = base / "voice"
            web = base / "web"
            manifest_path = base / "manifest.json"
            (repo / "assets").mkdir(parents=True)
            (voice / "assets").mkdir(parents=True)
            web.mkdir()

            (voice / "assets/logo.png").write_bytes(b"pinned Voice logo")
            (voice / "assets/opencc-js-1.4.2-full.js").write_bytes(b"pinned OpenCC asset")
            (repo / "assets/logo.png").write_bytes(b"unlisted Connect logo must not overlay Voice")
            (repo / "assets/badges").mkdir()
            (repo / "assets/badges/windows.svg").write_text("<svg/>", encoding="utf-8")

            alpha = {
                "assets/logo.png": module.sha256(voice / "assets/logo.png"),
                "assets/opencc-js-1.4.2-full.js": module.sha256(
                    voice / "assets/opencc-js-1.4.2-full.js"
                ),
            }
            support = {}
            for name in support_names:
                content = ("Connect support " + name).encode("utf-8")
                (repo / "assets" / name).write_bytes(content)
                support["assets/" + name] = module.sha256(repo / "assets" / name)

            manifest_path.write_text(
                json.dumps({
                    "alpha_source_files": alpha,
                    "connect_support_files": support,
                }),
                encoding="utf-8",
            )
            result = module.stage_assets(repo, voice, web, manifest_path)

            self.assertEqual(result["alpha_assets"], 2)
            self.assertEqual(result["connect_support_assets"], 7)
            self.assertEqual(
                (web / "assets/logo.png").read_bytes(),
                b"pinned Voice logo",
            )
            self.assertTrue((web / "assets/opencc-js-1.4.2-full.js").is_file())
            self.assertFalse((web / "assets/badges/windows.svg").exists())
            for name in support_names:
                self.assertEqual(
                    module.sha256(repo / "assets" / name),
                    module.sha256(web / "assets" / name),
                )

    def test_manifest_asset_stager_rejects_conflicting_asset_overlay(self):
        stager_path = ROOT / "scripts/stage-macos-voice-assets.py"
        spec = importlib.util.spec_from_file_location("stage_macos_voice_assets_conflict", stager_path)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repo = base / "repo"
            voice = base / "voice"
            web = base / "web"
            manifest_path = base / "manifest.json"
            (repo / "assets").mkdir(parents=True)
            (voice / "assets").mkdir(parents=True)
            web.mkdir()
            (voice / "assets/logo.png").write_bytes(b"Voice logo")
            (repo / "assets/logo.png").write_bytes(b"different Connect logo")
            manifest_path.write_text(
                json.dumps({
                    "alpha_source_files": {
                        "assets/logo.png": module.sha256(voice / "assets/logo.png")
                    },
                    "connect_support_files": {
                        "assets/logo.png": module.sha256(repo / "assets/logo.png")
                    },
                }),
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit):
                module.stage_assets(repo, voice, web, manifest_path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
