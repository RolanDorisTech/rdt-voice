from pathlib import Path

import pytest
import yaml

from rdt_connect.scripts import native_backend_bundle_artifact as artifact


ROOT = Path(__file__).resolve().parents[3]
REPOSITORY = "RolanDorisTech/rdt-voice"
GIT_REF = "refs/heads/codex/r99-lf-linux-component-cache-20261211"
COMMIT_SHA = "139c95091bd60a0bca4bd6bb35e747e657b54a8b"
CALLER_WORKFLOW = (
    REPOSITORY
    + "/.github/workflows/windows-linux-native-qualification.yml@"
    + GIT_REF
)
WORKFLOWS = (
    ".github/workflows/linux-native-qualification.yml",
    ".github/workflows/windows-x64-installer.yml",
    ".github/workflows/windows-arm64-installer.yml",
)


def configure_provenance(monkeypatch, workflow):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_REF", GIT_REF)
    monkeypatch.setenv("GITHUB_SHA", COMMIT_SHA)
    monkeypatch.setenv("GITHUB_WORKFLOW_REF", CALLER_WORKFLOW)
    monkeypatch.setenv("RDT_WORKFLOW_FILE_PATH", workflow)
    monkeypatch.setenv("RDT_WORKFLOW_REPOSITORY", REPOSITORY)
    monkeypatch.setenv(
        "RDT_WORKFLOW_REF",
        f"{REPOSITORY}/{workflow}@{GIT_REF}",
    )
    monkeypatch.setenv("RDT_WORKFLOW_SHA", COMMIT_SHA)


@pytest.mark.parametrize("workflow", WORKFLOWS)
def test_resolver_uses_explicit_called_workflow_identity(monkeypatch, workflow):
    configure_provenance(monkeypatch, workflow)
    assert artifact._current_workflow_path() == workflow


def test_resolver_rejects_orchestrator_identity_as_called_workflow(monkeypatch):
    workflow = WORKFLOWS[1]
    configure_provenance(monkeypatch, workflow)
    monkeypatch.setenv("RDT_WORKFLOW_REF", CALLER_WORKFLOW)
    with pytest.raises(artifact.BundleArtifactError):
        artifact._current_workflow_path()


def test_resolver_rejects_mismatched_commit_provenance(monkeypatch):
    workflow = WORKFLOWS[0]
    configure_provenance(monkeypatch, workflow)
    monkeypatch.setenv("RDT_WORKFLOW_SHA", "0" * 40)
    with pytest.raises(artifact.BundleArtifactError):
        artifact._current_workflow_path()


@pytest.mark.parametrize("workflow", WORKFLOWS)
def test_every_bundle_helper_step_has_called_workflow_identity(workflow):
    document = yaml.safe_load(
        (ROOT / workflow).read_text(encoding="utf-8")
    )
    steps = [
        step
        for job in document["jobs"].values()
        for step in job.get("steps", [])
        if "native_backend_bundle_artifact.py" in str(step.get("run", ""))
    ]
    expected_step_counts = {
        ".github/workflows/linux-native-qualification.yml": 6,
        ".github/workflows/windows-x64-installer.yml": 4,
        ".github/workflows/windows-arm64-installer.yml": 4,
    }
    assert len(steps) == expected_step_counts[workflow]

    expected_ref = (
        "${{ format('{0}/" + workflow
        + "@{1}', github.repository, github.ref) }}"
    )
    expected = {
        "RDT_WORKFLOW_FILE_PATH": workflow,
        "RDT_WORKFLOW_REPOSITORY": "${{ github.repository }}",
        "RDT_WORKFLOW_REF": expected_ref,
        "RDT_WORKFLOW_SHA": "${{ github.sha }}",
    }
    for step in steps:
        env = step.get("env") or {}
        for key, value in expected.items():
            assert env.get(key) == value, (
                f"{workflow}: {step.get('name', step.get('id'))}: "
                f"{key} expected {value!r}, got {env.get(key)!r}"
            )
