import json
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = (
    ROOT / ".github/workflows/windows-x64-installer.yml",
    ROOT / ".github/workflows/windows-arm64-installer.yml",
)
STEP_NAME = (
    "Verify generated Windows frontend resource payload before NSIS packaging"
)


def test_both_windows_workflows_verify_frontend_payload_before_nsis():
    for workflow in WORKFLOWS:
        data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        steps = data["jobs"]["package"]["steps"]
        names = [str(step.get("name", "")) for step in steps]

        build_index = names.index("Build frontend")
        verify_index = names.index(STEP_NAME)
        nsis_index = next(
            i for i, name in enumerate(names)
            if "Build Windows" in name and "NSIS installer" in name
        )
        assert build_index < verify_index < nsis_index

        step = steps[verify_index]
        assert step.get("shell") == "pwsh"
        run = str(step.get("run", ""))
        for marker in (
            "index.html",
            "worker.js",
            "models.manifest.json",
            "*pcm*worklet*",
            "rdt_voice_web_manifest.json",
            "WINDOWS_FRONTEND_PREBUNDLE_OK",
            "WINDOWS_FRONTEND_INDEX_SHA256",
        ):
            assert marker in run


def test_windows_tauri_frontend_resources_keep_expected_targets():
    config = json.loads(
        (ROOT / "rdt_connect/src-tauri/tauri.windows.conf.json")
        .read_text(encoding="utf-8")
    )
    resources = config["bundle"]["resources"]
    assert resources["resources/rdt_voice_web"] == "rdt_voice_web"
    assert (
        resources["resources/rdt_voice_web_manifest.json"]
        == "rdt_voice_web_manifest.json"
    )
