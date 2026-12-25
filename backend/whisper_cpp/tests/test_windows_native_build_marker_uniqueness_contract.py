"""Protect Windows installer marker and release-manifest consistency."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def assert_workflow_marker(
    workflow_name: str,
    architecture: str,
    expected_marker: str,
    retired_marker: str,
) -> None:
    source = (
        ROOT / ".github" / "workflows" / workflow_name
    ).read_text(encoding="utf-8")

    assert re.fullmatch(r"[1-3][A-KM-Z][0-9]{2}", expected_marker)

    step_label = (
        f"- name: Stamp isolated Windows build version "
        f"({expected_marker} namespace)"
    )
    stamp = (
        f"node scripts/stamp-platform-build.cjs "
        f"windows {expected_marker}"
    )
    manifest = (
        f"'--platform', 'windows', '--architecture', "
        f"'{architecture}', '--marker', '{expected_marker}'"
    )

    assert source.count(step_label) == 1
    assert source.count(stamp) == 1
    assert source.count(manifest) == 1
    assert source.count(expected_marker) == 3
    assert expected_marker != retired_marker
    assert retired_marker not in source


def test_windows_x64_uses_next_unique_marker_in_all_declarations() -> None:
    assert_workflow_marker(
        "windows-x64-installer.yml", "x64", "3A05", "3A03"
    )


def test_windows_arm64_uses_next_unique_marker_in_all_declarations() -> None:
    assert_workflow_marker(
        "windows-arm64-installer.yml", "ARM64", "2A09", "2A07"
    )


def test_windows_architecture_markers_are_distinct() -> None:
    assert "3A05" != "2A09"
