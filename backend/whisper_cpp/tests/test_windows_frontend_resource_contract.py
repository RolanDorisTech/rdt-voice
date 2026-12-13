import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_windows_tauri_bundle_explicitly_includes_generated_r99_web_resources():
    expected = {
        "resources/rdt_voice_web": "rdt_voice_web",
        "resources/rdt_voice_web_manifest.json": "rdt_voice_web_manifest.json",
    }
    for config_name in ("tauri.conf.json", "tauri.windows.conf.json"):
        config_path = ROOT / "rdt_connect" / "src-tauri" / config_name
        config = json.loads(config_path.read_text(encoding="utf-8"))
        resources = config["bundle"]["resources"]
        for source, destination in expected.items():
            assert resources.get(source) == destination, (
                f"{config_name} omits or misroutes {source}"
            )


def test_windows_bundle_preflight_requires_nonempty_generated_frontend():
    script = (
        ROOT / "rdt_connect" / "scripts" / "prepare-windows-bundle.ps1"
    ).read_text(encoding="utf-8")
    assert "$embeddedIndex = Join-Path $embeddedWeb 'index.html'" in script
    assert "Test-Path -LiteralPath $embeddedIndex -PathType Leaf" in script
    assert "(Get-Item -LiteralPath $embeddedIndex).Length -le 0" in script


def test_windows_installed_qualifier_keeps_strict_frontend_entry_check():
    script = (
        ROOT / "rdt_connect" / "scripts" / "qualify-windows-installed-package.ps1"
    ).read_text(encoding="utf-8")
    assert "Join-Path $installRoot" in script
    assert "rdt_voice_web" in script
    assert "index.html" in script
    assert "INSTALLED_FRONTEND_ENTRY_MISSING" in script
    assert "INSTALLED_FRONTEND_ENTRY_EMPTY" in script

def test_windows_x64_workflow_runs_the_native_installed_package_qualifier():
    workflow = (
        ROOT / ".github/workflows/windows-x64-installer.yml"
    ).read_text(encoding="utf-8")
    build_marker = "      - name: Build Windows x64 NSIS installer"
    qualify_marker = (
        "      - name: Install and qualify Windows X64 package contents"
    )
    assert build_marker in workflow
    assert qualify_marker in workflow
    assert workflow.index(build_marker) < workflow.index(qualify_marker)
    start = workflow.index(qualify_marker)
    end = workflow.find("\n      - name:", start + len(qualify_marker))
    assert end > start
    block = workflow[start:end]
    assert "qualify-windows-installed-package.ps1" in block
    assert "-TargetArch X64" in block
    assert "-InstallerDirectory" in block
    assert "x86_64-pc-windows-msvc" in block
    assert "-EvidenceDirectory" in block


def test_windows_arm64_workflow_runs_the_native_installed_package_qualifier():
    workflow = (
        ROOT / ".github/workflows/windows-arm64-installer.yml"
    ).read_text(encoding="utf-8")
    build_marker = "      - name: Build Windows ARM64 NSIS installer"
    qualify_marker = (
        "      - name: Install and qualify Windows ARM64 package contents"
    )
    assert build_marker in workflow
    assert qualify_marker in workflow
    assert workflow.index(build_marker) < workflow.index(qualify_marker)
    start = workflow.index(qualify_marker)
    end = workflow.find("\n      - name:", start + len(qualify_marker))
    assert end > start
    block = workflow[start:end]
    assert "qualify-windows-installed-package.ps1" in block
    assert "-TargetArch ARM64" in block
    assert "-InstallerDirectory" in block
    assert "aarch64-pc-windows-msvc" in block
    assert "-EvidenceDirectory" in block


# Expose module-level contract functions to native unittest discovery.
import unittest as _rdt_unittest_discovery

def load_tests(loader, standard_tests, pattern):
    for _rdt_test_function in (
        test_windows_tauri_bundle_explicitly_includes_generated_r99_web_resources,
        test_windows_bundle_preflight_requires_nonempty_generated_frontend,
        test_windows_installed_qualifier_keeps_strict_frontend_entry_check,
        test_windows_x64_workflow_runs_the_native_installed_package_qualifier,
        test_windows_arm64_workflow_runs_the_native_installed_package_qualifier,
    ):
        standard_tests.addTest(
            _rdt_unittest_discovery.FunctionTestCase(
                _rdt_test_function,
                description=_rdt_test_function.__name__,
            )
        )
    return standard_tests
