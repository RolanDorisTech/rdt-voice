from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from backend.linux.media_tools import resolve_media_tool


REPO = Path(__file__).resolve().parents[3]


class LinuxFfmpegBundleContractTests(unittest.TestCase):
    def test_explicit_override_wins(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            override = str(Path(temp) / "custom-ffmpeg")
            previous = os.environ.get("FFMPEG_PATH")
            os.environ["FFMPEG_PATH"] = override
            try:
                actual = resolve_media_tool(
                    "ffmpeg",
                    "FFMPEG_PATH",
                    frozen=True,
                    executable=Path(temp) / "app",
                    path_lookup=lambda _: "/usr/bin/ffmpeg",
                )
            finally:
                if previous is None:
                    os.environ.pop("FFMPEG_PATH", None)
                else:
                    os.environ["FFMPEG_PATH"] = previous
            self.assertEqual(actual, override)

    def test_frozen_app_prefers_bundled_executable(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            executable = root / "rdt_voice_backend"
            packaged = root / "ffmpeg" / "bin" / "ffmpeg"
            packaged.parent.mkdir(parents=True)
            executable.write_text("", encoding="utf-8")
            packaged.write_text("#!/bin/sh\n", encoding="utf-8")
            packaged.chmod(0o755)

            actual = resolve_media_tool(
                "ffmpeg",
                "UNSET_MEDIA_TOOL_OVERRIDE",
                frozen=True,
                executable=executable,
                path_lookup=lambda _: "/usr/bin/ffmpeg",
            )
            self.assertEqual(Path(actual).resolve(), packaged.resolve())

    def test_development_mode_uses_path_fallback(self) -> None:
        actual = resolve_media_tool(
            "ffmpeg",
            "UNSET_MEDIA_TOOL_OVERRIDE",
            frozen=False,
            path_lookup=lambda _: "/usr/bin/ffmpeg",
        )
        self.assertEqual(actual, "/usr/bin/ffmpeg")

    def test_ffmpeg_builder_manifest_inventories_symlinks(self) -> None:
        script = (REPO / "backend/linux/scripts/build-linux-ffmpeg.sh").read_text(encoding="utf-8")
        self.assertIn("runtime_symlinks = []", script)
        self.assertIn("link_target = os.readlink(path)", script)
        self.assertIn('"link_target": link_target', script)
        self.assertIn('"resolved_path": resolved_relative', script)
        self.assertIn('"resolved_sha256": digest(resolved)', script)
        self.assertIn('"runtime_symlink_count": len(runtime_symlinks)', script)

    def test_linux_packager_verifies_ffmpeg_manifest_and_symlinks(self) -> None:
        script = (REPO / "rdt_connect/scripts/prepare-linux-bundle.sh").read_text(encoding="utf-8")
        self.assertIn('"${FFMPEG_NOTICE_ROOT}"', script)
        self.assertIn("ffmpeg_build_manifest_path", script)
        self.assertIn("actual_symlinks", script)
        self.assertIn("expected_symlinks != actual_symlinks", script)
        self.assertIn("symlink target is not relocatable", script)
        self.assertIn("PurePosixPath(target).is_absolute()", script)
        self.assertIn("manifest root must be a JSON object", script)
        self.assertIn('type(ffmpeg_build_manifest.get("runtime_file_count")) is not int', script)
        self.assertIn('type(ffmpeg_build_manifest.get("runtime_size_bytes")) is not int', script)
        self.assertIn("safe_relative_path", script)
        self.assertIn("valid_sha256", script)
        self.assertIn("runtime_file_count", script)
        self.assertIn("runtime_symlink_count", script)
        self.assertIn("duplicate or malformed file record", script)
        self.assertIn("duplicate or malformed symlink record", script)
        self.assertIn('"type": "symlink"', script)
        self.assertIn("'symlink_count': len(ffmpeg_symlinks)", script)

    def test_linux_native_workflow_installs_binutils(self) -> None:
        workflow = (
            REPO / ".github/workflows/linux-native-qualification.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("binutils", workflow)

    def test_linux_cuda_worker_is_required_in_native_package_inventories(self) -> None:
        from pathlib import Path

        root = Path(__file__).resolve().parents[3]
        workflow = (
            root / ".github/workflows/linux-native-qualification.yml"
        ).read_text(encoding="utf-8")
        lines = workflow.splitlines()

        resource_checks = [
            line for line in lines
            if "test -x" in line
            and "resources/rdt_voice_backend/rdt_whisper_worker_cuda" in line
        ]
        packaged_inventory = [
            line for line in lines
            if "expected-packaged-worker-inventory.txt" in line
            and "rdt_whisper_worker_cuda" in line
        ]
        installed_inventory = [
            line for line in lines
            if "expected-installed-worker-inventory.txt" in line
            and "rdt_whisper_worker_cuda" in line
        ]

        self.assertEqual(len(resource_checks), 1, resource_checks)
        self.assertEqual(len(packaged_inventory), 1, packaged_inventory)
        self.assertEqual(len(installed_inventory), 1, installed_inventory)


    def test_missing_tool_returns_none(self) -> None:
        actual = resolve_media_tool(
            "ffprobe",
            "UNSET_MEDIA_TOOL_OVERRIDE",
            frozen=False,
            path_lookup=lambda _: None,
        )
        self.assertIsNone(actual)

    def test_linux_builder_pins_and_disables_gpl_and_nonfree(self) -> None:
        script = (
            REPO / "backend/linux/scripts/build-linux-ffmpeg.sh"
        ).read_text(encoding="utf-8")
        self.assertIn('VERSION="9.1"', script)
        self.assertIn("--disable-gpl", script)
        self.assertIn("--disable-nonfree", script)
        self.assertIn("--enable-shared", script)
        self.assertIn("--disable-static", script)
        self.assertIn(
            "FCF986EA15E6E293A5644F10B4322F04D67658D8",
            script,
        )
        self.assertIn('gpg --batch --with-colons --fingerprint --list-keys', script)
        self.assertIn('ACTUAL_PRIMARY_FINGERPRINT', script)
        self.assertIn('EXPECTED_PRIMARY_FINGERPRINT', script)
        self.assertIn('gpg --batch --status-fd 1 --verify "$SIGNATURE" "$TARBALL"', script)
        self.assertIn('$1 == "[GNUPG:]" && $2 == "VALIDSIG"', script)
        self.assertIn('primary = (NF >= 12 ? toupper($12) : signer)', script)
        self.assertIn('FFMPEG_SIGNATURE_PRIMARY_KEY_MATCH=PASS', script)
        self.assertIn("readelf -d", script)
        self.assertIn("readlink -e --", script)
        self.assertIn("FFMPEG_DEP_PATTERN", script)
        self.assertIn("FFmpeg library resolved outside private prefix", script)
        self.assertIn("broken or external FFmpeg library symlink", script)
        self.assertIn("PRIVATE_FFMPEG_ELF_DEPENDENCIES=PASS", script)
        self.assertIn("env -u LD_LIBRARY_PATH PATH=/usr/bin:/bin", script)
        self.assertIn("'$ORIGIN/../lib'", script)

    def test_linux_packager_invokes_existing_ffmpeg_builder_path(self) -> None:
        packager = (
            REPO / "rdt_connect/scripts/prepare-linux-bundle.sh"
        ).read_text(encoding="utf-8")
        builder = REPO / "backend/linux/scripts/build-linux-ffmpeg.sh"
        self.assertTrue(builder.is_file(), "pinned Linux FFmpeg builder must exist")
        self.assertTrue(os.access(builder, os.X_OK), "Linux FFmpeg builder must be executable")
        self.assertIn(
            '"${REPO_ROOT}/backend/linux/scripts/build-linux-ffmpeg.sh"',
            packager,
        )
        self.assertNotIn(
            '"${REPO_ROOT}/rdt_connect/scripts/build-linux-ffmpeg.sh"',
            packager,
        )

    def test_linux_packager_requires_bundled_ffmpeg_and_ffprobe(self) -> None:
        script = (
            REPO / "rdt_connect/scripts/prepare-linux-bundle.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("build-linux-ffmpeg.sh", script)
        self.assertIn('stage/"ffmpeg"', script)
        self.assertIn("ffprobe", script)
        self.assertIn("LINUX_BUNDLED_FFMPEG_SMOKE=PASS", script)


if __name__ == "__main__":
    unittest.main(verbosity=2)


def test_linux_appimage_launch_smoke_is_bounded_and_desktop_ready():
    import re
    from pathlib import Path

    repo = Path(__file__).resolve().parents[3]
    workflow = (repo / ".github/workflows/linux-native-qualification.yml").read_text(
        encoding="utf-8"
    )

    build_step = "      - name: Build Linux Debian and signed AppImage artifacts (no publish)"
    launch_step = "      - name: Launch signed Linux AppImage under Xvfb"
    deb_step = "      - name: Install Debian package in a clean native container and run real inference"

    assert workflow.count(build_step) == 1
    assert workflow.count(launch_step) == 1
    assert workflow.count(deb_step) == 1
    assert workflow.index(build_step) < workflow.index(launch_step)
    assert workflow.index(launch_step) < workflow.index(deb_step)
    assert re.search(r"(?m)^\s*minisign\s+-V\b", workflow[:workflow.index(launch_step)])

    start = workflow.index(launch_step)
    remaining = workflow[start + len(launch_step):]
    next_step = re.search(r"(?m)^      - name:", remaining)
    smoke = remaining[:next_step.start()] if next_step else remaining

    required = (
        "sudo bash .github/scripts/ubuntu-apt.sh install --no-install-recommends --yes xvfb xauth dbus-x11",
        "APPIMAGES=(rdt_connect/src-tauri/target/**/bundle/appimage/*.AppImage)",
        'if [[ "${#APPIMAGES[@]}" -ne 1 ]]',
        '[[ ! -s "$APPIMAGE" || ! -x "$APPIMAGE" ]]',
        "timeout --signal=TERM --kill-after=5s 20s",
        "xvfb-run --auto-servernum",
        "dbus-run-session -- env",
        "APPIMAGE_EXTRACT_AND_RUN=1",
        "WEBKIT_DISABLE_COMPOSITING_MODE=1",
        "LIBGL_ALWAYS_SOFTWARE=1",
        "APPIMAGE_STATUS=$?",
        '[[ "$APPIMAGE_STATUS" -ne 124 ]]',
        "PASS: signed AppImage remained running under Xvfb for 20 seconds.",
    )
    for item in required:
        assert item in smoke, f"Missing AppImage launch requirement: {item}"

    assert "2>&1" not in smoke
    assert "| tee " not in smoke
