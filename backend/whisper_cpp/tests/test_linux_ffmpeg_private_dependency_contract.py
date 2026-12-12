import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "backend" / "linux" / "scripts" / "build-linux-ffmpeg.sh"


def script_text():
    return SCRIPT.read_text(encoding="utf-8")


def extract_block(source, start_marker, end_marker):
    if source.count(start_marker) == 1 and source.count(end_marker) == 1:
        start = source.index(start_marker)
        end = source.index(end_marker, start)
        return source[start:end + len(end_marker)]
    raise AssertionError(
        f"Expected exactly one occurrence of script block markers: "
        f"{start_marker!r}, {end_marker!r}"
    )


class LinuxFFmpegPrivateDependencyContractTests(unittest.TestCase):
    def test_private_library_root_is_canonical_and_confined_to_prefix(self):
        source = script_text()
        self.assertIn(
            'PRIVATE_FFMPEG_PREFIX="$(readlink -e -- "$PREFIX" || true)"',
            source,
        )
        self.assertIn(
            'PRIVATE_FFMPEG_LIB_DIR="$(readlink -e -- "$PREFIX/lib" || true)"',
            source,
        )
        self.assertIn(
            'if [[ -n "$PRIVATE_FFMPEG_PREFIX" && -n "$PRIVATE_FFMPEG_LIB_DIR" ]]; then',
            source,
        )
        self.assertIn(
            'case "$PRIVATE_FFMPEG_LIB_DIR" in\n  "$PRIVATE_FFMPEG_PREFIX"/lib)',
            source,
        )

    def test_loader_dependency_is_canonicalized_before_containment_check(self):
        source = script_text()
        resolution = (
            'resolved_dependency="$(readlink -e -- "$dependency_path" || true)"'
        )
        containment = 'case "$resolved_dependency" in'
        self.assertIn(resolution, source)
        self.assertIn(containment, source)
        self.assertLess(source.index(resolution), source.index(containment))
        self.assertNotIn('case "$dependency_path" in', source)
        self.assertIn('"$PRIVATE_FFMPEG_LIB_DIR"/*)', source)

    def test_private_symlink_closure_uses_canonical_targets(self):
        source = script_text()
        self.assertIn(
            'resolved_link="$(readlink -e -- "$link" || true)"',
            source,
        )
        self.assertIn(
            'case "$resolved_link" in\n    "$PRIVATE_FFMPEG_LIB_DIR"/*)',
            source,
        )
        self.assertIn('if [[ -f "$resolved_link" ]]; then', source)

    @unittest.skipUnless(
        sys.platform.startswith("linux"),
        "GNU readlink -e integration test requires Linux",
    )
    def test_shell_dependency_accepts_bin_parent_component(self):
        source = script_text()
        pattern_match = re.search(
            r"^FFMPEG_DEP_PATTERN='([^']+)'$",
            source,
            re.MULTILINE,
        )
        self.assertIsNotNone(pattern_match)

        dependency_block = extract_block(
            source,
            "  PRIVATE_FFMPEG_DEPENDENCY_COUNT=0\n",
            '  done <<<"$DEPENDENCIES"',
        )

        with tempfile.TemporaryDirectory(prefix="rdt-ffmpeg-private-") as temp:
            prefix = Path(temp) / "ffmpeg"
            binary_dir = prefix / "bin"
            library_dir = prefix / "lib"
            binary_dir.mkdir(parents=True)
            library_dir.mkdir()

            library_file = library_dir / "libavdevice.so.63"
            library_file.write_bytes(b"private-ffmpeg-library-fixture")

            loader_path = binary_dir / ".." / "lib" / library_file.name
            environment = os.environ.copy()
            environment["PREFIX"] = str(prefix)
            environment["DEPENDENCIES"] = (
                f"libavdevice.so.63 => {loader_path} (0x1234)"
            )

            harness = "\n".join([
                "set -euo pipefail",
                'PRIVATE_FFMPEG_PREFIX="$(readlink -e -- "$PREFIX" || true)"',
                'PRIVATE_FFMPEG_LIB_DIR="$(readlink -e -- "$PREFIX/lib" || true)"',
                f"FFMPEG_DEP_PATTERN={shlex.quote(pattern_match.group(1))}",
                dependency_block,
                'printf "PRIVATE_FFMPEG_DEPENDENCY_COUNT=%s\\n" '
                '"$PRIVATE_FFMPEG_DEPENDENCY_COUNT"',
            ])

            result = subprocess.run(
                ["bash", "-c", harness],
                env=environment,
                text=True,
                capture_output=True,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PRIVATE_FFMPEG_DEPENDENCY_COUNT=1", result.stdout)

    @unittest.skipUnless(
        sys.platform.startswith("linux"),
        "GNU readlink -e integration test requires Linux",
    )
    def test_shell_dependency_rejects_external_library(self):
        source = script_text()
        pattern_match = re.search(
            r"^FFMPEG_DEP_PATTERN='([^']+)'$",
            source,
            re.MULTILINE,
        )
        self.assertIsNotNone(pattern_match)

        dependency_block = extract_block(
            source,
            "  PRIVATE_FFMPEG_DEPENDENCY_COUNT=0\n",
            '  done <<<"$DEPENDENCIES"',
        )

        with tempfile.TemporaryDirectory(prefix="rdt-ffmpeg-external-") as temp:
            root = Path(temp)
            prefix = root / "ffmpeg"
            (prefix / "bin").mkdir(parents=True)
            (prefix / "lib").mkdir()
            external_dir = root / "external"
            external_dir.mkdir()

            external_file = external_dir / "libavdevice.so.63"
            external_file.write_bytes(b"external-library-fixture")

            environment = os.environ.copy()
            environment["PREFIX"] = str(prefix)
            environment["DEPENDENCIES"] = (
                f"libavdevice.so.63 => {external_file} (0x1234)"
            )

            harness = "\n".join([
                "set -euo pipefail",
                'PRIVATE_FFMPEG_PREFIX="$(readlink -e -- "$PREFIX" || true)"',
                'PRIVATE_FFMPEG_LIB_DIR="$(readlink -e -- "$PREFIX/lib" || true)"',
                f"FFMPEG_DEP_PATTERN={shlex.quote(pattern_match.group(1))}",
                dependency_block,
            ])

            result = subprocess.run(
                ["bash", "-c", harness],
                env=environment,
                text=True,
                capture_output=True,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn(
                "STOP: FFmpeg library resolved outside private prefix",
                result.stdout + result.stderr,
            )

    @unittest.skipUnless(
        sys.platform.startswith("linux"),
        "GNU readlink -e integration test requires Linux",
    )
    def test_shell_symlink_closure_rejects_external_target(self):
        source = script_text()
        prefix_block = extract_block(
            source,
            'PRIVATE_FFMPEG_PREFIX="$(readlink -e -- "$PREFIX" || true)"',
            'done < <(find "$PREFIX/lib" -type l -print0)',
        )

        with tempfile.TemporaryDirectory(prefix="rdt-ffmpeg-symlink-") as temp:
            root = Path(temp)
            prefix = root / "ffmpeg"
            library_dir = prefix / "lib"
            library_dir.mkdir(parents=True)

            external_file = root / "libavcodec.so.61"
            external_file.write_bytes(b"external-library-fixture")
            (library_dir / "libavcodec.so").symlink_to(external_file)

            environment = os.environ.copy()
            environment["PREFIX"] = str(prefix)

            result = subprocess.run(
                ["bash", "-c", prefix_block],
                env=environment,
                text=True,
                capture_output=True,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn(
                "STOP: broken or external FFmpeg library symlink",
                result.stdout + result.stderr,
            )

    @unittest.skipUnless(
        sys.platform.startswith("linux"),
        "GNU readlink -e integration test requires Linux",
    )
    def test_shell_prefix_rejects_lib_directory_symlink_escape(self):
        source = script_text()
        prefix_block = extract_block(
            source,
            'PRIVATE_FFMPEG_PREFIX="$(readlink -e -- "$PREFIX" || true)"',
            'done < <(find "$PREFIX/lib" -type l -print0)',
        )

        with tempfile.TemporaryDirectory(prefix="rdt-ffmpeg-libroot-") as temp:
            root = Path(temp)
            prefix = root / "ffmpeg"
            prefix.mkdir()
            external_lib = root / "external-lib"
            external_lib.mkdir()
            (prefix / "lib").symlink_to(external_lib, target_is_directory=True)

            environment = os.environ.copy()
            environment["PREFIX"] = str(prefix)

            result = subprocess.run(
                ["bash", "-c", prefix_block],
                env=environment,
                text=True,
                capture_output=True,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn(
                "STOP: private FFmpeg library directory is missing or resolves outside",
                result.stdout + result.stderr,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
