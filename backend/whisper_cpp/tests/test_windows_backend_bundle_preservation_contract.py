from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = (
    ROOT / ".github/workflows/windows-x64-installer.yml",
    ROOT / ".github/workflows/windows-arm64-installer.yml",
)


def test_valid_backend_bundle_upload_survives_prior_step_failure():
    for workflow in WORKFLOWS:
        data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        steps = data["jobs"]["package"]["steps"]
        upload_index = next(
            i for i, step in enumerate(steps)
            if step.get("name") == "Upload reusable native backend bundle"
        )
        upload = steps[upload_index]
        condition = str(upload.get("if", ""))

        assert "!cancelled()" in condition
        assert "backend-bundle-stage.outcome == 'success'" in condition
        assert "backend-bundle-create.outcome == 'success'" in condition
        assert upload.get("uses") == "actions/upload-artifact@v7.0.2"
        assert str(upload.get("with", {}).get("retention-days")) == "90"
        assert upload.get("with", {}).get("compression-level") == 0

        create_index = next(
            i for i, step in enumerate(steps)
            if step.get("id") == "backend-bundle-create"
        )
        qualify_index = next(
            i for i, step in enumerate(steps)
            if "Install and qualify" in str(step.get("name", ""))
        )
        assert create_index < upload_index < qualify_index
