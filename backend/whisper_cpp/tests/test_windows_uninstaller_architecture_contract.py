from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
QUALIFIER = ROOT / "rdt_connect/scripts/qualify-windows-installed-package.ps1"


def test_pe_reader_recognizes_x86_nsis_launcher():
    source = QUALIFIER.read_text(encoding="utf-8")
    assert '0x014C { return "x86" }' in source


def test_nsis_uninstaller_accepts_x86_or_requested_architecture_only():
    source = QUALIFIER.read_text(encoding="utf-8")
    start = source.index("$uninstallerArch = Get-PeArchitecture $uninstaller")
    end = source.index("$uninstallExit = Invoke-BoundedNativeProcess", start)
    cleanup = source[start:end]
    assert "Get-PeArchitecture $uninstaller" in cleanup
    assert 'if ($uninstallerArch -notin @("x86", $requestedArch)) {' in cleanup
    assert 'throw "NSIS_UNINSTALLER_ARCHITECTURE_MISMATCH"' in cleanup


def test_installed_rdt_native_executables_remain_architecture_checked():
    source = QUALIFIER.read_text(encoding="utf-8")
    assert "$peArch = Get-PeArchitecture $path" in source
    assert "if ($peArch -ne $requestedArch)" in source

# Expose module-level contract functions to native unittest discovery.
import unittest as _rdt_unittest_discovery

def load_tests(loader, standard_tests, pattern):
    for _rdt_test_function in (
        test_pe_reader_recognizes_x86_nsis_launcher,
        test_nsis_uninstaller_accepts_x86_or_requested_architecture_only,
        test_installed_rdt_native_executables_remain_architecture_checked,
    ):
        standard_tests.addTest(
            _rdt_unittest_discovery.FunctionTestCase(
                _rdt_test_function,
                description=_rdt_test_function.__name__,
            )
        )
    return standard_tests
