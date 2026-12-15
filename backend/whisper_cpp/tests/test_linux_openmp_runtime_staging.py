import hashlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
HELPER_PATH = ROOT / "backend/linux/scripts/stage_openmp_runtime.py"
SPEC = importlib.util.spec_from_file_location("rdt_openmp_runtime", HELPER_PATH)
OPENMP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(OPENMP)


def make_verify_tree(tmp_path):
    stage_root = tmp_path / "backend"
    notices_root = tmp_path / "notices"
    library = stage_root / "lib" / OPENMP.SONAME
    consumer = stage_root / "bin" / "worker.so"
    notice = notices_root / OPENMP.NOTICE_RELATIVE_PATH

    library.parent.mkdir(parents=True)
    consumer.parent.mkdir(parents=True)
    notice.parent.mkdir(parents=True)
    library.write_bytes(b"synthetic private OpenMP ELF payload")
    consumer.write_bytes(b"synthetic ELF consumer")
    notice.write_text("GNU OpenMP license notice\n", encoding="utf-8")

    manifest = {
        "schema": "rdt-linux-openmp-runtime-v1",
        "architecture": "amd64",
        "elf_machine": OPENMP.ARCHES["amd64"][1],
        "library_path": "lib/" + OPENMP.SONAME,
        "library_sha256": OPENMP.sha256_file(library),
        "notice_path": OPENMP.NOTICE_RELATIVE_PATH.as_posix(),
        "notice_sha256": OPENMP.sha256_file(notice),
        "consumers": [{"path": "bin/worker.so", "rpath": "$ORIGIN/../lib"}],
    }
    (stage_root / OPENMP.MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    return stage_root, notices_root, library, consumer, manifest


def patch_verify_tools(monkeypatch, library):
    machine = OPENMP.ARCHES["amd64"][1]
    monkeypatch.setattr(
        OPENMP,
        "detect_target_architecture",
        lambda: ("amd64", machine),
    )
    monkeypatch.setattr(
        OPENMP,
        "readelf_header",
        lambda path: "Machine: " + machine,
    )

    def dynamic(path):
        if Path(path) == library:
            return "(SONAME) Library soname: [" + OPENMP.SONAME + "]"
        return "(NEEDED) Shared library: [" + OPENMP.SONAME + "]"

    monkeypatch.setattr(OPENMP, "readelf_dynamic", dynamic)
    calls = []

    def fake_run(argv, env=None, allow_failure=False):
        calls.append((list(argv), env))
        if argv[0] == "patchelf":
            return "$ORIGIN/../lib"
        if argv[0] == "ldd":
            return OPENMP.SONAME + " => " + str(library) + " (0x123456)"
        raise AssertionError("Unexpected verification command: " + str(argv))

    monkeypatch.setattr(OPENMP, "run_command", fake_run)
    return calls


def test_parse_elf_machine_extracts_machine_name():
    assert OPENMP.parse_elf_machine(
        "ELF Header:\n  Machine: Advanced Micro Devices X86-64\n"
    ) == "Advanced Micro Devices X86-64"


def test_parse_elf_machine_rejects_missing_machine():
    with pytest.raises(ValueError, match="Machine"):
        OPENMP.parse_elf_machine("ELF Header:\n  Class: ELF64\n")


def test_parse_elf_dynamic_extracts_needed_and_soname():
    dynamic = (
        "(NEEDED) Shared library: [libgomp.so.1]\n"
        "(NEEDED) Shared library: [libc.so.6]\n"
        "(SONAME) Library soname: [libgomp.so.1]\n"
    )
    needed, soname = OPENMP.parse_elf_dynamic(dynamic)
    assert needed == {"libgomp.so.1", "libc.so.6"}
    assert soname == OPENMP.SONAME


def test_parse_dpkg_owners_keeps_architecture_qualified_owner():
    owners = OPENMP.parse_dpkg_owners(
        "libgomp1:amd64: /usr/lib/x86_64-linux-gnu/libgomp.so.1\n"
        "libgomp1:amd64: /usr/share/doc/libgomp1/copyright\n"
    )
    assert owners == ["libgomp1:amd64"]


def test_parse_ldd_resolution_handles_private_and_missing_libraries():
    resolved = OPENMP.parse_ldd_resolution(
        "libgomp.so.1 => /opt/rdt/lib/libgomp.so.1 (0x1234)\n"
    )
    assert resolved == Path("/opt/rdt/lib/libgomp.so.1")
    assert OPENMP.parse_ldd_resolution("libgomp.so.1 => not found\n") is None
    assert OPENMP.parse_ldd_resolution("libc.so.6 => /lib/libc.so.6\n") is None


def test_origin_rpath_is_relative_to_consumer_directory(tmp_path):
    stage = tmp_path / "backend"
    consumer = stage / "bin" / "worker.so"
    assert OPENMP.origin_rpath(stage, consumer) == "$ORIGIN/../lib"


def test_clean_loader_environment_removes_preload_and_library_path(monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/untrusted")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/untrusted.so")
    environment = OPENMP._clean_loader_environment()
    assert "LD_LIBRARY_PATH" not in environment
    assert "LD_PRELOAD" not in environment
    assert os.environ["LD_LIBRARY_PATH"] == "/tmp/untrusted"


def test_direct_consumers_select_only_elf_files_needing_libgomp(tmp_path, monkeypatch):
    stage = tmp_path / "backend"
    stage.mkdir()
    consumer = stage / "worker.so"
    unrelated = stage / "unrelated.so"
    target = stage / "target.so"
    link = stage / "worker-link.so"
    consumer.write_bytes(b"worker")
    unrelated.write_bytes(b"unrelated")
    target.write_bytes(b"target")
    link.symlink_to(consumer)

    monkeypatch.setattr(
        OPENMP,
        "is_elf",
        lambda path: Path(path).name in {"worker.so", "unrelated.so", "target.so"},
    )
    monkeypatch.setattr(
        OPENMP,
        "readelf_dynamic",
        lambda path: (
            "(NEEDED) Shared library: [libgomp.so.1]"
            if Path(path).name == "worker.so"
            else "(NEEDED) Shared library: [libc.so.6]"
        ),
    )
    assert OPENMP._direct_consumers(stage) == [consumer]


def test_update_notice_index_records_license_once(tmp_path):
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "NOTICE-MANIFEST.json").write_text(
        json.dumps({"files": [], "notice_file_count": 0}),
        encoding="utf-8",
    )
    (notices / "BUILD-NOTICES.md").write_text("# Build notices\n", encoding="utf-8")
    license_source = tmp_path / "copyright"
    license_source.write_text("GNU license text\n", encoding="utf-8")

    first_path, first_hash = OPENMP.update_notice_index(
        notices, license_source, "libgomp1:amd64", "1.0"
    )
    second_path, second_hash = OPENMP.update_notice_index(
        notices, license_source, "libgomp1:amd64", "1.0"
    )
    manifest = json.loads((notices / "NOTICE-MANIFEST.json").read_text(encoding="utf-8"))
    build_notices = (notices / "BUILD-NOTICES.md").read_text(encoding="utf-8")

    assert first_path == second_path
    assert first_hash == second_hash == hashlib.sha256(b"GNU license text\n").hexdigest()
    assert len([row for row in manifest["files"] if row["path"] == "openmp/libgomp1-copyright"]) == 1
    assert build_notices.count(OPENMP.NOTICE_HEADING) == 1


def test_verify_runtime_resolves_consumer_to_private_library(tmp_path, monkeypatch):
    stage, notices, library, consumer, _manifest = make_verify_tree(tmp_path)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/untrusted")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/untrusted.so")
    calls = patch_verify_tools(monkeypatch, library)

    result = OPENMP.verify_runtime(stage, notices)

    assert result["schema"] == "rdt-linux-openmp-runtime-v1"
    ldd_calls = [item for item in calls if item[0][0] == "ldd"]
    assert len(ldd_calls) == 1
    assert "LD_LIBRARY_PATH" not in ldd_calls[0][1]
    assert "LD_PRELOAD" not in ldd_calls[0][1]
    assert consumer.is_file()


def test_verify_runtime_rejects_unsafe_private_library_path(tmp_path, monkeypatch):
    stage, notices, library, _consumer, manifest = make_verify_tree(tmp_path)
    manifest["library_path"] = "../outside/libgomp.so.1"
    (stage / OPENMP.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(
        OPENMP,
        "detect_target_architecture",
        lambda: ("amd64", OPENMP.ARCHES["amd64"][1]),
    )
    with pytest.raises(RuntimeError, match="Unsafe OpenMP library path"):
        OPENMP.verify_runtime(stage, notices)


def test_verify_runtime_rejects_private_library_digest_mismatch(tmp_path, monkeypatch):
    stage, notices, library, _consumer, manifest = make_verify_tree(tmp_path)
    manifest["library_sha256"] = "0" * 64
    (stage / OPENMP.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(
        OPENMP,
        "detect_target_architecture",
        lambda: ("amd64", OPENMP.ARCHES["amd64"][1]),
    )
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        OPENMP.verify_runtime(stage, notices)


def test_stage_runtime_copies_library_and_writes_verified_manifest(tmp_path, monkeypatch):
    stage = tmp_path / "backend"
    notices = tmp_path / "notices"
    consumer = stage / "bin" / "worker.so"
    source = tmp_path / "system-libgomp.so.1"
    license_source = tmp_path / "copyright"
    consumer.parent.mkdir(parents=True)
    stage.mkdir(exist_ok=True)
    notices.mkdir()
    consumer.write_bytes(b"consumer ELF")
    source.write_bytes(b"source OpenMP runtime")
    license_source.write_text("license\n", encoding="utf-8")
    notice_path = notices / OPENMP.NOTICE_RELATIVE_PATH
    notice_hash = hashlib.sha256(b"license\n").hexdigest()

    monkeypatch.setattr(
        OPENMP,
        "detect_target_architecture",
        lambda: ("amd64", OPENMP.ARCHES["amd64"][1]),
    )
    monkeypatch.setattr(
        OPENMP,
        "locate_target_runtime",
        lambda architecture, machine: (source, "libgomp1:amd64", "1.0", license_source),
    )
    monkeypatch.setattr(OPENMP, "_direct_consumers", lambda root: [consumer])
    monkeypatch.setattr(OPENMP.shutil, "which", lambda name: "/usr/bin/patchelf")

    commands = []

    def fake_run(argv, env=None, allow_failure=False):
        commands.append(list(argv))
        return ""

    monkeypatch.setattr(OPENMP, "run_command", fake_run)
    monkeypatch.setattr(
        OPENMP,
        "update_notice_index",
        lambda root, license, package, version: (notice_path, notice_hash),
    )
    monkeypatch.setattr(
        OPENMP,
        "verify_runtime",
        lambda root, notice_root: json.loads(
            (Path(root) / OPENMP.MANIFEST_NAME).read_text(encoding="utf-8")
        ),
    )

    manifest = OPENMP.stage_runtime(stage, notices)
    private_library = stage / "lib" / OPENMP.SONAME

    assert private_library.read_bytes() == source.read_bytes()
    assert manifest["architecture"] == "amd64"
    assert manifest["source_package"] == "libgomp1:amd64"
    assert manifest["library_sha256"] == OPENMP.sha256_file(private_library)
    assert manifest["consumers"] == [
        {"path": "bin/worker.so", "rpath": "$ORIGIN/../lib"}
    ]
    assert any(command[1] == "--add-rpath" for command in commands)


def test_find_runtime_license_file_uses_gcc_base_shared_notice(tmp_path):
    gcc_base = tmp_path / "gcc-14-base"
    gcc_base.mkdir()
    copyright_file = gcc_base / "copyright"
    copyright_file.write_text(
        "GCC copyright notice including libgomp runtime terms\\n",
        encoding="utf-8",
    )

    found = OPENMP.find_runtime_license_file(
        "/usr/share/doc/libgomp1\\n",
        docs_root=tmp_path,
    )
    assert found == copyright_file.resolve()


def test_find_runtime_license_file_returns_none_when_no_notice_exists(tmp_path):
    assert OPENMP.find_runtime_license_file(
        "/usr/share/doc/libgomp1\\n",
        docs_root=tmp_path,
    ) is None


@pytest.mark.skipif(platform.system() != "Linux", reason="Requires native Debian Linux tooling")
def test_native_linux_stages_and_loads_private_openmp_runtime(tmp_path):
    for executable in ("gcc", "patchelf", "dpkg", "dpkg-query", "readelf", "ldd"):
        assert shutil.which(executable), "Missing native qualification tool: " + executable

    stage = tmp_path / "backend"
    notices = tmp_path / "notices"
    consumer_dir = stage / "bin"
    consumer_dir.mkdir(parents=True)
    notices.mkdir()
    consumer_source = consumer_dir / "openmp-probe.c"
    consumer = consumer_dir / "openmp-probe.so"
    consumer_source.write_text(
        "#include <omp.h>\n"
        "int rdt_openmp_probe(void) { return omp_get_max_threads(); }\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "gcc",
            "-shared",
            "-fPIC",
            "-fopenmp",
            "-o",
            str(consumer),
            str(consumer_source),
        ],
        check=True,
    )
    consumer_source.unlink()
    (notices / "NOTICE-MANIFEST.json").write_text(
        json.dumps({"files": [], "notice_file_count": 0}),
        encoding="utf-8",
    )
    (notices / "BUILD-NOTICES.md").write_text("# Build notices\n", encoding="utf-8")

    manifest = OPENMP.stage_runtime(stage, notices)
    verified = OPENMP.verify_runtime(stage, notices)
    private_library = stage / manifest["library_path"]

    assert manifest["architecture"] == OPENMP.detect_target_architecture()[0]
    assert manifest["consumers"]
    assert private_library.is_file()
    assert verified["library_sha256"] == OPENMP.sha256_file(private_library)
    assert OPENMP.parse_ldd_resolution(
        OPENMP.run_command(["ldd", consumer], env=OPENMP._clean_loader_environment())
    ).resolve() == private_library.resolve()

def test_native_workflow_executes_openmp_module_with_valid_step_indentation():
    workflow_path = ROOT / ".github/workflows/linux-native-qualification.yml"
    assert workflow_path.is_file()
    lines = workflow_path.read_text(encoding="utf-8").splitlines()

    step_name = "- name: Run native Linux OpenMP private-runtime staging tests"
    matches = [i for i, line in enumerate(lines) if line.strip() == step_name]
    assert len(matches) == 1

    start = matches[0]
    indent = len(lines[start]) - len(lines[start].lstrip())
    assert start + 5 < len(lines)

    dependency_name = "- name: Install isolated Linux regression-test dependencies"
    dependency_matches = [i for i, line in enumerate(lines) if line.strip() == dependency_name]
    assert len(dependency_matches) == 1
    dependency_index = dependency_matches[0]
    assert dependency_index < start
    assert len(lines[dependency_index]) - len(lines[dependency_index].lstrip()) == indent

    expected = [
        ("shell: bash", indent + 2),
        ("run: |", indent + 2),
        ("set -euo pipefail", indent + 4),
    ]
    for offset, (content, wanted_indent) in enumerate(expected, 1):
        line = lines[start + offset]
        assert line.strip() == content
        assert len(line) - len(line.lstrip()) == wanted_indent

    export_line = lines[start + 4]
    pytest_line = lines[start + 5]
    assert export_line.strip().startswith("export PYTHONPATH=")
    assert len(export_line) - len(export_line.lstrip()) == indent + 4
    assert "$RUNNER_TEMP/rdt-test-deps:" in export_line
    assert "$GITHUB_WORKSPACE/backend/whisper_cpp" in export_line

    command_prefix = chr(34) + "$RUNNER_TEMP/rdt-python/bin/python" + chr(34)
    assert pytest_line.strip().startswith(command_prefix)
    assert len(pytest_line) - len(pytest_line.lstrip()) == indent + 4
    assert "-m pytest --color=yes -v" in pytest_line
    assert "test_linux_openmp_runtime_staging.py" in pytest_line

def test_clean_container_docker_script_is_multiline_and_shell_syntax_valid():
    from pathlib import Path
    import subprocess
    import yaml

    workflow = Path(__file__).resolve().parents[3] / ".github/workflows/linux-native-qualification.yml"
    document = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    steps = [
        step
        for job in document["jobs"].values()
        for step in job.get("steps", [])
    ]
    anchor = "ubuntu:24.04 bash -euo pipefail -c "
    matches = [step for step in steps if anchor in step.get("run", "")]
    assert len(matches) == 1

    run = matches[0]["run"]
    start = run.index(anchor) + len(anchor)
    quote = chr(39)
    assert run[start:start + 2] == quote + "\n"

    closing = "\n  " + quote
    end = run.rfind(closing)
    assert end > start + 2
    inner = run[start + 2:end]

    assert inner.startswith("    bash /workspace/.github/scripts/ubuntu-apt.sh update\n")
    assert "CLEAN_CONTAINER_PREINSTALL_PRIVATE_OPENMP=PASS" in inner
    assert "CLEAN_CONTAINER_INSTALLED_PRIVATE_OPENMP=PASS" in inner
    assert "printf " in inner
    assert "%s" + chr(92) + "n" in inner
    assert "$DEPENDS" in inner
    assert "patchelf ca-certificates" in inner
    assert inner.count("dpkg-query -W") >= 2
    assert "qualify-packaged-linux-backend.py" in inner

    subprocess.run(["bash", "-n"], input=inner, text=True, check=True)
