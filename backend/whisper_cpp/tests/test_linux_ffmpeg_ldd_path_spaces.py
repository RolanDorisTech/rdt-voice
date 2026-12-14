from pathlib import Path
import runpy


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / ".github/scripts/verify-packaged-linux-ffmpeg.py"
VERIFIER = runpy.run_path(str(SCRIPT))
PARSER = VERIFIER["_parse_ldd_dependency"]


def test_ldd_private_library_path_preserves_install_directory_spaces():
    line = (
        "libavdevice.so.63 => "
        "/usr/lib/RDT Connect/rdt_voice_backend/ffmpeg/bin/../lib/"
        "libavdevice.so.63 (0x00007f4ea3fcc000)"
    )
    match = PARSER(line)
    assert match is not None
    assert match.group(1) == "libavdevice.so.63"
    assert match.group(2) == (
        "/usr/lib/RDT Connect/rdt_voice_backend/ffmpeg/bin/../lib/"
        "libavdevice.so.63"
    )


def test_ldd_private_library_path_preserves_arm64_install_directory_spaces():
    line = (
        "libavcodec.so.63 => "
        "/usr/lib/RDT Connect/rdt_voice_backend/ffmpeg/bin/../lib/"
        "libavcodec.so.63 (0x0000ff2df8820000)"
    )
    match = PARSER(line)
    assert match is not None
    assert match.group(2).startswith("/usr/lib/RDT Connect/")
    assert match.group(2).endswith("/libavcodec.so.63")


def test_ldd_parser_ignores_unmapped_and_not_found_entries():
    assert PARSER("linux-vdso.so.1 (0x00007fff0000)") is None
    assert PARSER("libmissing.so => not found") is None


def test_system_glibc_dependencies_are_allowed_only_from_system_roots(tmp_path):
    system = tmp_path / "system-lib"
    application = tmp_path / "application-lib"
    system.mkdir()
    application.mkdir()

    libm = system / "libm.so.6"
    libc = system / "libc.so.6"
    libz = system / "libz.so.1"
    external_libm = application / "libm.so.6"
    external_libc = application / "libc.so.6"

    for path in (libm, libc, libz, external_libm, external_libc):
        path.touch()

    allowed = VERIFIER["_is_allowed_system_runtime_dependency"]
    assert allowed("libm.so.6", str(libm), (system,))
    assert allowed("libc.so.6", str(libc), (system,))
    assert not allowed("libm.so.6", str(external_libm), (system,))
    assert not allowed("libc.so.6", str(external_libc), (system,))
    assert not allowed("libz.so.1", str(libz), (system,))
    assert not allowed("libm.so.6", str(system / "missing-libm.so.6"), (system,))
