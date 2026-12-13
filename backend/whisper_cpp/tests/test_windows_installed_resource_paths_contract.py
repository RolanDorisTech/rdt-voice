import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
QUALIFIER = ROOT / "rdt_connect/scripts/qualify-windows-installed-package.ps1"
WINDOWS_CONFIG = ROOT / "rdt_connect/src-tauri/tauri.windows.conf.json"


def test_windows_qualifier_matches_tauri_resource_directory():
    script = QUALIFIER.read_text(encoding="utf-8")
    config = json.loads(WINDOWS_CONFIG.read_text(encoding="utf-8"))
    resources = config["bundle"]["resources"]

    assert resources["resources/rdt_voice_backend"] == "rdt_voice_backend"
    assert resources["resources/rdt_voice_web"] == "rdt_voice_web"
    assert (
        resources["resources/windows-third-party-notices"]
        == "third_party_notices"
    )

    assert (
        '$backendRoot = Join-Path $installRoot "resources\\rdt_voice_backend"'
        in script
    )
    assert (
        '$frontend = Join-Path $installRoot "resources\\rdt_voice_web\\index.html"'
        in script
    )
    assert (
        '$notices = Join-Path $installRoot "resources\\third_party_notices"'
        in script
    )

def test_missing_frontend_failure_emits_installed_tree_diagnostics():
    script = QUALIFIER.read_text(encoding="utf-8")
    assert "INSTALLED_RESOURCE_DIAGNOSTIC_ROOT=" in script
    assert "INSTALLED_RESOURCE_DIRECTORY_MISSING=" in script
    assert "FRONTEND_INDEX_CANDIDATE=" in script
    assert "FRONTEND_INDEX_CANDIDATE_COUNT=" in script
    assert 'throw "INSTALLED_FRONTEND_ENTRY_MISSING"' in script
