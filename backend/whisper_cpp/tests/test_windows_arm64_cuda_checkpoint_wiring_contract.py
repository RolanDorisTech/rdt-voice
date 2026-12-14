from pathlib import Path


def test_arm64_cuda_build_passes_checkpoint_identity():
    lines = Path(
        ".github/workflows/windows-arm64-installer.yml"
    ).read_text(encoding="utf-8").splitlines()

    matches = [
        i for i, line in enumerate(lines)
        if "-InputsManifestPath" in line
        and "steps.cuda-inputs.outputs.path" in line
    ]
    assert len(matches) == 1
    assert lines[matches[0]].rstrip().endswith("`")
    assert "-CheckpointIdentityPath" in lines[matches[0] + 1]


def test_arm64_cuda_build_script_verifies_restored_checkpoint():
    script = Path(
        ".github/scripts/build-windows-arm64-cuda-worker.ps1"
    ).read_text(encoding="utf-8")
    assert "[string]$CheckpointIdentityPath" in script
    assert "windows_arm64_cuda_build_checkpoint.py" in script
    assert "python $checkpointHelper verify `" in script
    assert "--identity $CheckpointIdentityPath `" in script
