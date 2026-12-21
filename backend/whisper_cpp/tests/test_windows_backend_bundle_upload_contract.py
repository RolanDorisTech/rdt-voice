from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = (
    ROOT / ".github/workflows/windows-x64-installer.yml",
    ROOT / ".github/workflows/windows-arm64-installer.yml",
)


def _package_steps(workflow_path):
    data = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    jobs = data.get("jobs") or {}
    assert "package" in jobs, f"{workflow_path.name}: package job missing"
    return jobs["package"].get("steps", [])


def _index(steps, predicate, label, workflow):
    matches = [
        index for index, step in enumerate(steps)
        if predicate(step)
    ]
    assert len(matches) == 1, (
        f"{workflow}: expected one {label} step, found {len(matches)}"
    )
    return matches[0]


@pytest.mark.parametrize(
    "workflow_path",
    WORKFLOWS,
    ids=("windows-x64", "windows-arm64"),
)
def test_bundle_fallback_build_is_gated_by_verified_stage(workflow_path):
    steps = _package_steps(workflow_path)
    build_index = _index(
        steps,
        lambda step: step.get("id") == "backend-bundle-build",
        "backend bundle build",
        workflow_path.name,
    )
    create_index = _index(
        steps,
        lambda step: step.get("id") == "backend-bundle-create",
        "backend bundle manifest creation",
        workflow_path.name,
    )

    build_if = str(steps[build_index].get("if", ""))
    create_if = str(steps[create_index].get("if", ""))

    assert "steps.backend-bundle-stage.outcome != 'success'" in build_if
    assert "steps.backend-bundle-stage.outcome != 'success'" in create_if
    assert "steps.backend-bundle-build.outcome == 'success'" in create_if
    assert build_index < create_index


@pytest.mark.parametrize(
    "workflow_path",
    WORKFLOWS,
    ids=("windows-x64", "windows-arm64"),
)
def test_bundle_is_uploaded_before_install_qualification(workflow_path):
    steps = _package_steps(workflow_path)

    candidate = _index(
        steps,
        lambda step: step.get("id") == "backend-bundle-candidate",
        "bundle candidate discovery",
        workflow_path.name,
    )
    download = _index(
        steps,
        lambda step: step.get("id") == "backend-bundle-download",
        "bundle download",
        workflow_path.name,
    )
    stage = _index(
        steps,
        lambda step: step.get("id") == "backend-bundle-stage",
        "bundle staging",
        workflow_path.name,
    )
    build = _index(
        steps,
        lambda step: step.get("id") == "backend-bundle-build",
        "bundle fallback build",
        workflow_path.name,
    )
    create = _index(
        steps,
        lambda step: step.get("id") == "backend-bundle-create",
        "bundle creation",
        workflow_path.name,
    )
    upload = _index(
        steps,
        lambda step: step.get("name") == "Upload reusable native backend bundle",
        "bundle upload",
        workflow_path.name,
    )
    qualification = _index(
        steps,
        lambda step: "install and qualify" in str(step.get("name", "")).lower(),
        "installed package qualification",
        workflow_path.name,
    )

    assert candidate < download < stage < build < create < upload < qualification

    upload_step = steps[upload]
    assert upload_step.get("uses") == "actions/upload-artifact@v7.0.2"

    upload_if = str(upload_step.get("if", ""))
    assert "steps.backend-bundle-stage.outcome == 'success'" in upload_if
    assert "steps.backend-bundle-create.outcome == 'success'" in upload_if
    assert "||" in upload_if

    settings = upload_step.get("with") or {}
    artifact_name = str(settings.get("name", ""))
    assert artifact_name.startswith("rdt-connect-backend-bundle-windows-")
    assert "github.run_id" in artifact_name
    assert "github.run_attempt" in artifact_name
    assert str(settings.get("retention-days", "")) == "90"
