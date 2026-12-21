"""Static regression contracts for the isolated non-MLX desktop backend.

These complement (not replace) native OS runtime/inference qualification.
They intentionally test public protocol/security contracts, not whole-file hashes.
"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
SERVER = (ROOT / "backend/windows/server.py").read_text(encoding="utf-8")
REGISTRY = (ROOT / "backend/whisper_cpp/model_registry.py").read_text(encoding="utf-8")
ENGINE = (ROOT / "backend/whisper_cpp/engine.py").read_text(encoding="utf-8")
WORKER = (ROOT / "backend/whisper_cpp/worker/rdt_whisper_worker.cpp").read_text(encoding="utf-8")


class WindowsBackendContractTests(unittest.TestCase):
    def test_arm64_msvc_worker_disables_build_host_optional_features(self):
        cmake = (ROOT / "backend/whisper_cpp/worker/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn('set(GGML_NATIVE ON CACHE BOOL "" FORCE)', cmake)
        self.assertIn("foreach(feature dotprod i8mm sve sme)", cmake)
        self.assertIn('set("GGML_MACHINE_SUPPORTS_${feature}" OFF CACHE BOOL "" FORCE)', cmake)

    def test_browser_api_and_response_fields_are_preserved(self):
        for route in (
            '@app.get("/health")', '@app.get("/v1/models")',
            '@app.post("/v1/browser-handoff")', '@app.post("/v1/browser-handoff/exchange")',
            '@app.post("/v1/audio/transcriptions")', '@app.get("/v1/transcription/progress/{job_id}")',
            '@app.get("/v1/recordings/list")', '@app.get("/v1/recordings/{recording_path:path}")',
            '@app.delete("/v1/recordings/{recording_path:path}")',
        ):
            self.assertIn(route, SERVER, route)
        for field in ('"segments"', '"text"', '"duration_original"', '"duration_filtered"'):
            self.assertIn(field, SERVER)
        self.assertIn('"engine_ready":bool(engine_status.get("ready"))', SERVER)

    def test_health_separates_worker_liveness_from_inference_qualification(self):
        self.assertIn("_ENGINE_INFERENCE_VERIFIED = False", SERVER)
        self.assertIn("def _mark_engine_inference_verified(engine: Any) -> None:", SERVER)

        health_start = SERVER.index('@app.get("/health")')
        health_end = SERVER.index("# RDT Connect browser handoff", health_start)
        health = SERVER[health_start:health_end]
        self.assertIn('engine_status["inference_verified"] = inference_verified', health)
        self.assertIn('if _ENGINE is not None and not inference_verified:', health)
        self.assertIn('provider="unknown", worker_variant="unknown"', health)
        self.assertIn('"engine_ready":bool(engine_status.get("ready"))', health)

        route_start = SERVER.index('@app.post("/v1/audio/transcriptions")')
        route = SERVER[route_start:]
        inference = route.index("result = engine.transcribe(")
        verified = route.index("_mark_engine_inference_verified(engine)", inference)
        failure_handler = route.index("except Exception as e:", verified)
        self.assertLess(inference, verified)
        self.assertLess(verified, failure_handler)

    def test_windows_transcription_disconnect_is_request_scoped_and_cleans_up(self):
        start = SERVER.index('@app.post("/v1/audio/transcriptions")')
        sync_start = SERVER.index("def _transcribe_sync(", start)
        wrapper = SERVER[start:sync_start]
        sync_end = SERVER.index("# Duration cache", sync_start)
        sync = SERVER[sync_start:sync_end]

        self.assertIn("async def trans(", wrapper)
        self.assertIn("await request.is_disconnected()", wrapper)
        self.assertIn("cancel_event.set()", wrapper)
        self.assertIn("await asyncio.to_thread(_cancel_worker_request, worker_request_id)", wrapper)
        self.assertIn("worker_request_id=worker_request_id", wrapper)
        self.assertIn("def _cancel_worker_request(request_id: str) -> bool:", SERVER)
        self.assertIn("request_id=worker_request_id", sync)
        self.assertIn("_run_ffmpeg_bounded(cmd, cancel_event, FFMPEG_TIMEOUT_SECONDS)", sync)
        self.assertIn("process.terminate()", SERVER)
        self.assertIn("process.kill()", SERVER)
        self.assertIn("_acquire_inference_lock(job_id, cancel_event)", sync)
        self.assertIn("if lock_acquired:\n                INFERENCE_LOCK.release()", sync)

        inference = sync.index("result = engine.transcribe(")
        cancelled_check = sync.index("_check_transcription_cancelled(job_id, cancel_event)", inference)
        verified = sync.index("_mark_engine_inference_verified(engine)", cancelled_check)
        self.assertLess(inference, cancelled_check)
        self.assertLess(cancelled_check, verified)
        self.assertIn("if cancel_event.is_set():", sync)

    def test_download_only_does_not_eagerly_import_worker(self):
        self.assertIn('if _args.download_model:', SERVER)
        self.assertIn('_download_model_only(_args.download_model)', SERVER)
        self.assertIn('from engine import PersistentWhisperEngine', SERVER)
        self.assertIn('The downloader imports only this registry', SERVER)
        self.assertLess(SERVER.index('if _args.download_model:'), SERVER.index('uvicorn.run(app'))

    def test_model_download_is_pinned_verified_and_atomic(self):
        self.assertIn('REVISION = "fb5ed9369c26eaf08392504d8446da431e0fffb9"', REGISTRY)
        self.assertIn('/resolve/{REVISION}/{spec[\'file\']}', REGISTRY)
        self.assertIn('digest.hexdigest() != expected_sha', REGISTRY)
        self.assertIn('transferred != expected_size', REGISTRY)
        self.assertIn('os.replace(part, destination)', REGISTRY)
        self.assertIn('RDT_MODEL_DOWNLOAD_STAGE:checking', REGISTRY)
        self.assertIn('RDT_MODEL_DOWNLOAD_META:', REGISTRY)
        self.assertIn('RDT_MODEL_DOWNLOAD_PROGRESS:', REGISTRY)
        self.assertIn('RDT_MODEL_DOWNLOAD_ERROR:', REGISTRY)

    def test_recording_open_is_audio_allowlisted_and_reparse_aware(self):
        self.assertIn('_AUDIO_RECORDING_EXTENSIONS =', SERVER)
        self.assertIn('def _validate_openable_recording', SERVER)
        self.assertIn('target.suffix.lower() not in _AUDIO_RECORDING_EXTENSIONS', SERVER)
        self.assertIn('FILE_ATTRIBUTE_REPARSE_POINT', SERVER)
        # Both open endpoints validate files before handing them to OS file handlers.
        self.assertIn('target = _validate_openable_recording(target)', SERVER)
        # Frozen Windows installs must use the FFmpeg/FFprobe copies staged
        # beside the backend executable, not a host PATH installation.
        self.assertIn('FFMPEG = resolve_media_tool("ffmpeg.exe", "FFMPEG_PATH")', SERVER)
        self.assertIn('FFPROBE = resolve_media_tool("ffprobe.exe", "FFPROBE_PATH")', SERVER)
        self.assertIn("_ffprobe_sibling.is_file()", SERVER)

    def test_worker_variant_is_reported_in_engine_and_fallback_health(self):
        from backend.whisper_cpp.engine import _worker_variant

        for worker, variant in (
            ("rdt_whisper_worker_cuda", "cuda"),
            ("rdt_whisper_worker_vulkan", "vulkan"),
            ("rdt_whisper_worker_dotprod", "arm-dotprod"),
            ("rdt_whisper_worker", "cpu"),
        ):
            self.assertEqual(_worker_variant(worker), variant)
        self.assertIn('"worker_variant": self.worker_variant', ENGINE)
        self.assertIn('"worker_variant": "unknown"', SERVER)
        self.assertIn('"engine":engine_status', SERVER)

    def test_worker_protocol_is_bounded_and_persistent(self):
        self.assertIn('MAX_IPC_LINE = 64 * 1024', ENGINE)
        self.assertIn('READY_TIMEOUT_SECONDS', ENGINE)
        self.assertIn(r'std::cout << "READY\t2\t"', WORKER)
        self.assertIn(
            'if len(parts) != 8 or parts[0] != "READY" or parts[1] != "2" or not all(parts[2:]):',
            ENGINE,
        )
        self.assertIn('whisper_init_from_file_with_params', WORKER)
        self.assertIn('whisper_full(ctx, params', WORKER)
        self.assertIn('params.abort_callback = abort_callback', WORKER)
        self.assertIn('whisper_free(ctx)', WORKER)
        self.assertIn('kMaxLine = 64 * 1024', WORKER)

    def test_windows_watchdog_does_not_use_posix_liveness_probe(self):
        start = SERVER.index('def _start_rdt_connect_parent_watchdog()')
        end = SERVER.index('\n_start_rdt_connect_parent_watchdog()', start)
        watchdog = SERVER[start:end]
        self.assertIn('if os.name == "nt":', watchdog)
        self.assertIn('return', watchdog)
        self.assertLess(watchdog.index('if os.name == "nt":'), watchdog.index('os.kill(parent_pid, 0)'))


    def test_installed_package_qualifier_is_native_and_fail_closed(self):
        qualifier_path = ROOT / "rdt_connect/scripts/qualify-windows-installed-package.ps1"
        self.assertTrue(qualifier_path.is_file())
        script = qualifier_path.read_text(encoding="utf-8")
        for required in (
            '[ValidateSet("X64", "ARM64")]',
            "RuntimeInformation]::OSArchitecture",
            "RuntimeInformation]::ProcessArchitecture",
            "$runtimeProcessArch -ne $requestedArch",
            "$runtimeOSArch -ne $requestedArch",
            "runner_process_architecture = $runtimeProcessArch",
            "runner_os_architecture = $runtimeOSArch",
            "function Get-PeArchitecture",
            "0x8664",
            "0xAA64",
            '"/S"',
            '"/D=$installRoot"',
            'rdt_voice_backend.exe',
            'rdt_whisper_worker.exe',
            'rdt_whisper_worker_cuda.exe',
            'rdt_whisper_worker_vulkan.exe',
            'rdt_whisper_worker_dotprod.exe',
            'ffmpeg.exe',
            'ffprobe.exe',
            'rdt_benchmark_fixture.wav',
            'RDT_VOICE_HTML = $frontend',
            'function Invoke-BoundedNativeProcess',
            'Kill($true)',
            'installed-qualification.json',
        ):
            self.assertIn(required, script, required)

    def test_installed_package_qualifier_uses_pinned_model_and_cpu_inference(self):
        script = (
            ROOT / "rdt_connect/scripts/qualify-windows-installed-package.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn('RDT_WHISPER_WORKER_EXE = $cpuWorker', script)
        self.assertIn('RDT_WHISPER_PROVIDER = "auto"', script)
        self.assertIn('"--download-model", $ModelId', script)
        self.assertIn("EXPECTEDMODELREVISION", script.replace("$ExpectedModelRevision", "EXPECTEDMODELREVISION"))
        self.assertIn("PINNED_MODEL_METADATA_OR_HASH_MISMATCH", script)
        self.assertIn('$base/v1/audio/transcriptions', script)
        self.assertIn("multilingual_smoke", script)
        self.assertIn("INSTALLED_CPU_TRANSCRIPT_QUALITY_MINIMUM_CONTENT_NOT_MET", script)
        self.assertIn("inference_verified", script)
        self.assertIn("worker_identity", script)
        self.assertIn('transcript_text_recorded = $false', script)
        self.assertIn("PASS_REAL_INSTALLED_CPU_INFERENCE", script)
        self.assertIn("$transcriptionStatusCode", script)
        self.assertNotIn("$installerPeArch", script)
        self.assertIn("cleanup_completed = $cleanupCompleted", script)
        self.assertIn('FAIL_CLEANUP', script)
        self.assertIn("candidate = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()", script)
        self.assertNotIn("candidate.engine_ready -eq $true", script)
        self.assertIn('"uninstall.exe"', script)
        self.assertNotIn('"unins000.exe"', script)
        self.assertIn('-Arguments @("/S")', script)
        self.assertIn('"NSIS_UNINSTALLER_EXIT_CODE_$uninstallExit"', script)

    def test_both_windows_installers_share_qualifier_and_upload_evidence(self):
        qualifier = "rdt_connect/scripts/qualify-windows-installed-package.ps1"
        for workflow_name, architecture in (
            ("windows-x64-installer.yml", "X64"),
            ("windows-arm64-installer.yml", "ARM64"),
        ):
            workflow = (ROOT / ".github/workflows" / workflow_name).read_text(encoding="utf-8")
            self.assertIn(qualifier, workflow)
            self.assertIn(f"-TargetArch {architecture}", workflow)
            self.assertIn("installed-qualification", workflow)
            self.assertIn("actions/upload-artifact@v7.0.2", workflow)
            self.assertIn("if: always()", workflow)


    def test_windows_worker_diagnostic_artifacts_warn_when_missing(self):
        from pathlib import Path
        import yaml

        root = Path(__file__).resolve().parents[3]
        cases = (
            (
                "windows-arm64-installer.yml",
                "windows-arm64-native-worker-diagnostics",
                "rdt-ARM64-worker-",
            ),
            (
                "windows-x64-installer.yml",
                "windows-x64-native-worker-diagnostics",
                "rdt-x64-worker-",
            ),
        )

        for filename, artifact_name, worker_prefix in cases:
            workflow = yaml.safe_load(
                (root / ".github/workflows" / filename).read_text(encoding="utf-8")
            )
            matching_steps = []

            for job in workflow["jobs"].values():
                for step in job.get("steps", []):
                    upload = step.get("with", {})
                    if upload.get("name") == artifact_name:
                        matching_steps.append(step)

            self.assertEqual(
                len(matching_steps),
                1,
                f"{filename}: expected exactly one {artifact_name} upload",
            )

            step = matching_steps[0]
            upload = step.get("with", {})
            upload_path = upload.get("path", "")

            self.assertIn("cmake-diagnostics", upload_path, filename)
            self.assertIn(worker_prefix, upload_path, filename)
            self.assertEqual(
                upload.get("if-no-files-found"),
                "warn",
                f"{filename}: {artifact_name}",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
