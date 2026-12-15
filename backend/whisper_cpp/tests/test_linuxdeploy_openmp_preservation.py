import os
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/linux-native-qualification.yml"
WRAPPER = ROOT / ".github/scripts/rdt-linuxdeploy-patchelf.sh"


def make_fake_patchelf(tmp_path):
    fake = tmp_path / "fake-patchelf"
    log = tmp_path / "patchelf-calls.txt"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "printf '%s\\n' \"$*\" >> \"$RDT_PATCHELF_TEST_LOG\"\n"
        "if [[ \"${1:-}\" == \"--print-rpath\" ]]; then\n"
        "  printf '%s' \"${RDT_PATCHELF_TEST_RPATH:-}\"\n"
        "  exit 0\n"
        "fi\n"
        "if [[ \"${1:-}\" == \"--print-needed\" ]]; then\n"
        "  if [[ \"${RDT_PATCHELF_TEST_FAIL_NEEDED:-0}\" == \"1\" ]]; then\n"
        "    exit 23\n"
        "  fi\n"
        "  printf '%s\\n' \"${RDT_PATCHELF_TEST_NEEDED:-libc.so.6}\"\n"
        "  exit 0\n"
        "fi\n"
        "if [[ \"${1:-}\" == \"--version\" ]]; then\n"
        "  printf 'fake-patchelf 1.0\\n'\n"
        "fi\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return fake, log


def invoke_wrapper(fake, log, *args, extra_env=None):
    environment = os.environ.copy()
    environment["RDT_LINUXDEPLOY_REAL_PATCHELF"] = str(fake)
    environment["RDT_PATCHELF_TEST_LOG"] = str(log)
    if extra_env:
        environment.update(extra_env)
    return subprocess.run(
        [str(WRAPPER), *args],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


def read_calls(log):
    if not log.exists():
        return []
    return log.read_text(encoding="utf-8").splitlines()


def test_private_libgomp_empty_rpath_gets_strip_guard_without_file_mutation(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/lib/libgomp.so.1"
    target.parent.mkdir(parents=True)
    original = b"original private libgomp bytes\x00\x01"
    target.write_bytes(original)

    result = invoke_wrapper(
        fake,
        log,
        "--print-rpath",
        str(target),
        extra_env={"RDT_PATCHELF_TEST_RPATH": ""},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == "$ORIGIN\n"
    assert "RDT_LINUXDEPLOY_OPENMP_PRINT_RPATH=PASS" in result.stderr
    assert read_calls(log) == [f"--print-rpath {target}"]
    assert target.read_bytes() == original


def test_private_libgomp_existing_origin_rpath_is_reported_unchanged(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/lib/libgomp.so.1"

    result = invoke_wrapper(
        fake,
        log,
        "--print-rpath",
        str(target),
        extra_env={"RDT_PATCHELF_TEST_RPATH": "$ORIGIN"},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == "$ORIGIN\n"


def test_private_libgomp_absolute_original_rpath_fails_closed(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/lib/libgomp.so.1"

    result = invoke_wrapper(
        fake,
        log,
        "--print-rpath",
        str(target),
        extra_env={"RDT_PATCHELF_TEST_RPATH": "/usr/lib"},
    )

    assert result.returncode != 0
    assert "unsafe_original_libgomp_rpath" in result.stderr


def test_private_libgomp_rpath_write_is_skipped(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/lib/libgomp.so.1"
    target.parent.mkdir(parents=True)
    original = b"original private libgomp bytes"
    target.write_bytes(original)

    result = invoke_wrapper(fake, log, "--set-rpath", "$ORIGIN", str(target))

    assert result.returncode == 0, result.stderr
    assert "RDT_LINUXDEPLOY_OPENMP_SET_RPATH_SKIPPED=PASS" in result.stderr
    assert "RDT_LINUXDEPLOY_OPENMP_PRESERVED=PASS library=" in result.stderr
    assert read_calls(log) == []
    assert target.read_bytes() == original


def test_private_libgomp_unexpected_requested_rpath_fails_closed(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/lib/libgomp.so.1"
    target.parent.mkdir(parents=True)
    original = b"original private libgomp bytes"
    target.write_bytes(original)

    result = invoke_wrapper(fake, log, "--set-rpath", "/usr/lib", str(target))

    assert result.returncode != 0
    assert "unsafe_requested_libgomp_rpath" in result.stderr
    assert target.read_bytes() == original
    assert read_calls(log) == []


def test_unknown_private_libgomp_mutation_fails_closed(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/lib/libgomp.so.1"
    target.parent.mkdir(parents=True)
    original = b"original private libgomp bytes"
    target.write_bytes(original)

    result = invoke_wrapper(fake, log, "--shrink-rpath", str(target))

    assert result.returncode != 0
    assert "unsupported_private_libgomp_operation" in result.stderr
    assert target.read_bytes() == original
    assert read_calls(log) == []


def test_private_libgomp_guard_writes_machine_readable_trace(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/lib/libgomp.so.1"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"original private libgomp bytes")
    trace = tmp_path / "patchelf-trace.log"
    extra_env = {
        "RDT_LINUXDEPLOY_PATCHELF_TRACE": str(trace),
        "RDT_PATCHELF_TEST_RPATH": "",
    }

    print_result = invoke_wrapper(
        fake, log, "--print-rpath", str(target), extra_env=extra_env
    )
    assert print_result.returncode == 0, print_result.stderr

    set_result = invoke_wrapper(
        fake, log, "--set-rpath", "$ORIGIN", str(target), extra_env=extra_env
    )
    assert set_result.returncode == 0, set_result.stderr

    records = trace.read_text(encoding="utf-8").splitlines()
    assert len(records) == 2
    assert "RDT_LINUXDEPLOY_OPENMP_PRINT_RPATH=PASS" in records[0]
    assert "RDT_LINUXDEPLOY_OPENMP_SET_RPATH_SKIPPED=PASS" in records[1]
    assert all(str(target) in record for record in records)


def test_every_direct_libgomp_consumer_keeps_its_existing_rpath(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    consumer = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/rdt_whisper_worker"

    result = invoke_wrapper(
        fake,
        log,
        "--set-rpath",
        "$ORIGIN/lib:$ORIGIN",
        str(consumer),
        extra_env={"RDT_PATCHELF_TEST_NEEDED": "libgomp.so.1\nlibc.so.6"},
    )

    assert result.returncode == 0, result.stderr
    assert "RDT_LINUXDEPLOY_OPENMP_PRESERVED=PASS consumer=" in result.stderr
    calls = read_calls(log)
    assert len(calls) == 1
    assert calls[0].startswith("--print-needed ")


def test_non_openmp_elf_rpath_write_delegates_to_real_patchelf(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/ffmpeg/libavcodec.so"

    result = invoke_wrapper(
        fake,
        log,
        "--set-rpath",
        "$ORIGIN",
        str(target),
        extra_env={"RDT_PATCHELF_TEST_NEEDED": "libc.so.6\nlibm.so.6"},
    )

    assert result.returncode == 0, result.stderr
    assert read_calls(log) == [
        f"--print-needed {target}",
        f"--set-rpath $ORIGIN {target}",
    ]
    assert "RDT_LINUXDEPLOY_OPENMP_PRESERVED" not in result.stderr


def test_consumer_dependency_inspection_failure_fails_closed(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/rdt_whisper_worker"

    result = invoke_wrapper(
        fake,
        log,
        "--set-rpath",
        "$ORIGIN",
        str(target),
        extra_env={"RDT_PATCHELF_TEST_FAIL_NEEDED": "1"},
    )

    assert result.returncode != 0
    assert "needed_libraries_read_failed" in result.stderr
    assert all("--set-rpath" not in call for call in read_calls(log))


def test_other_patchelf_operations_are_delegated(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    target = tmp_path / "AppDir/usr/lib/RDT Connect/rdt_voice_backend/rdt_whisper_worker"

    result = invoke_wrapper(fake, log, "--print-rpath", str(target))

    assert result.returncode == 0, result.stderr
    assert read_calls(log) == [f"--print-rpath {target}"]


def test_missing_real_patchelf_fails_closed(tmp_path):
    environment = os.environ.copy()
    environment["RDT_LINUXDEPLOY_REAL_PATCHELF"] = str(tmp_path / "missing")

    result = subprocess.run(
        [str(WRAPPER), "--version"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode == 127
    assert "RDT_LINUXDEPLOY_PATCHELF_ERROR" in result.stderr


def test_bare_patchelf_path_shim_protects_nested_plugin_library(tmp_path):
    fake, log = make_fake_patchelf(tmp_path)
    shim_dir = tmp_path / 'bin'
    shim_dir.mkdir()
    shim = shim_dir / 'patchelf'
    shim.symlink_to(WRAPPER)
    target = tmp_path / 'AppDir/usr/lib/RDT Connect/rdt_voice_backend/lib/libgomp.so.1'
    target.parent.mkdir(parents=True)
    original = b'original private libgomp bytes'
    target.write_bytes(original)
    trace = tmp_path / 'nested-plugin-patchelf-trace.log'
    environment = os.environ.copy()
    environment.update({
        'RDT_LINUXDEPLOY_REAL_PATCHELF': str(fake),
        'RDT_PATCHELF_TEST_LOG': str(log),
        'RDT_PATCHELF_TEST_RPATH': '',
        'RDT_LINUXDEPLOY_PATCHELF_TRACE': str(trace),
        'PATH': str(shim_dir) + os.pathsep + environment.get('PATH', ''),
    })
    print_result = subprocess.run(
        ['patchelf', '--print-rpath', str(target)],
        text=True, capture_output=True, env=environment, check=False,
    )
    assert print_result.returncode == 0, print_result.stderr
    assert print_result.stdout == '$ORIGIN\n'
    assert 'RDT_LINUXDEPLOY_OPENMP_PRINT_RPATH=PASS' in print_result.stderr
    set_result = subprocess.run(
        ['patchelf', '--set-rpath', '$ORIGIN', str(target)],
        text=True, capture_output=True, env=environment, check=False,
    )
    assert set_result.returncode == 0, set_result.stderr
    assert 'RDT_LINUXDEPLOY_OPENMP_SET_RPATH_SKIPPED=PASS' in set_result.stderr
    assert 'RDT_LINUXDEPLOY_OPENMP_PRESERVED=PASS' in set_result.stderr
    records = trace.read_text(encoding='utf-8').splitlines()
    assert len(records) == 2
    assert all(str(target) in record for record in records)
    calls = read_calls(log)
    assert calls == [f"--print-rpath {target}"]
    assert all(not call.startswith("--set-rpath ") for call in calls)
    assert target.read_bytes() == original


def test_linux_workflow_wires_wrapper_without_disabling_all_stripping():
    source = WORKFLOW.read_text(encoding="utf-8")
    build_step = source.index(
        "Build Linux Debian and signed AppImage artifacts (no publish)"
    )
    next_step = source.find("\n      - name:", build_step + 1)
    step_text = source[build_step:] if next_step == -1 else source[build_step:next_step]

    assert "PATCHELF: ${{ github.workspace }}/.github/scripts/rdt-linuxdeploy-patchelf.sh" in step_text
    assert "RDT_LINUXDEPLOY_REAL_PATCHELF: /usr/bin/patchelf" in step_text
    assert "RDT_LINUXDEPLOY_PATCHELF_TRACE: ${{ runner.temp }}/rdt-linuxdeploy-patchelf-trace.log" in step_text
    assert 'chmod +x "$PATCHELF"' in step_text
    assert 'test -x "$RDT_LINUXDEPLOY_REAL_PATCHELF"' in step_text
    assert 'ln -s "$PATCHELF" "$RDT_LINUXDEPLOY_BIN/patchelf"' in step_text
    assert 'export PATH="$RDT_LINUXDEPLOY_BIN:$PATH"' in step_text
    assert 'test "$(command -v patchelf)" = "$RDT_LINUXDEPLOY_BIN/patchelf"' in step_text
    assert step_text.index('ln -s "$PATCHELF" "$RDT_LINUXDEPLOY_BIN/patchelf"') < step_text.index(
        "(cd rdt_connect && npx --no-install tauri build"
    )
    assert step_text.index('export PATH="$RDT_LINUXDEPLOY_BIN:$PATH"') < step_text.index(
        "(cd rdt_connect && npx --no-install tauri build"
    )
    assert "NO_STRIP" not in step_text
    assert 'if [[ ! -s "$RDT_LINUXDEPLOY_PATCHELF_TRACE" ]]; then' in step_text
    assert "RDT_LINUXDEPLOY_OPENMP_PRINT_RPATH=PASS" in step_text
    assert "RDT_LINUXDEPLOY_OPENMP_SET_RPATH_SKIPPED=PASS" in step_text
    normalized_step_text = " ".join(step_text.replace("\\", " ").split())
    assert "stage_openmp_runtime.py verify --stage-root" in normalized_step_text
