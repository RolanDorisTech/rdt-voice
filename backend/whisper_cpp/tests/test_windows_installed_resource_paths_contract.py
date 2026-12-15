import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
QUALIFIER = ROOT / "rdt_connect/scripts/qualify-windows-installed-package.ps1"
WINDOWS_CONFIG = ROOT / "rdt_connect/src-tauri/tauri.windows.conf.json"


def test_windows_qualifier_matches_tauri_resource_destination_paths():
    script = QUALIFIER.read_text(encoding="utf-8")
    config = json.loads(WINDOWS_CONFIG.read_text(encoding="utf-8"))
    resources = config["bundle"]["resources"]

    backend_destination = resources["resources/rdt_voice_backend"]
    frontend_destination = resources["resources/rdt_voice_web"]
    notices_destination = resources["resources/windows-third-party-notices"]

    assert backend_destination == "rdt_voice_backend"
    assert frontend_destination == "rdt_voice_web"
    assert notices_destination == "third_party_notices"

    assert (
        f'$backendRoot = Join-Path $installRoot "{backend_destination}"'
        in script
    )
    expected_frontend = (
        f'$frontend = Join-Path $installRoot "{frontend_destination}'
        + chr(92) + 'index.html"'
    )
    assert expected_frontend in script
    assert (
        f'$notices = Join-Path $installRoot "{notices_destination}"'
        in script
    )
    assert '(Join-Path $installRoot "resources")' not in script


def test_missing_frontend_failure_emits_installed_tree_diagnostics():
    script = QUALIFIER.read_text(encoding="utf-8")
    assert "INSTALLED_RESOURCE_DIAGNOSTIC_ROOT=" in script
    assert "INSTALLED_RESOURCE_DIRECTORY_MISSING=" in script
    assert "FRONTEND_INDEX_CANDIDATE=" in script
    assert "FRONTEND_INDEX_CANDIDATE_COUNT=" in script
    assert 'throw "INSTALLED_FRONTEND_ENTRY_MISSING"' in script
