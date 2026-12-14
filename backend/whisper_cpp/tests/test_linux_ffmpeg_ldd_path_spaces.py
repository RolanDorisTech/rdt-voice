from pathlib import Path
import runpy


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / ".github/scripts/verify-packaged-linux-ffmpeg.py"
PARSER = runpy.run_path(str(SCRIPT))["_parse_ldd_dependency"]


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
