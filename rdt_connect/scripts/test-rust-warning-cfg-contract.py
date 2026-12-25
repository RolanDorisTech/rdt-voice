#!/usr/bin/env python3
from pathlib import Path
import re

root = Path(__file__).resolve().parents[1]
source = (root / "src-tauri" / "src" / "main.rs").read_text(encoding="utf-8")
lines = source.splitlines()

platform_cfg = '#[cfg(any(windows, target_os = "linux", test))]'
test_cfg = "#[cfg(test)]"

def assert_one_cfg(name: str, expected: str, declaration: str = "fn") -> None:
    pattern = re.compile(
        r"^[ \t]*" + re.escape(declaration) + r"\s+"
        + re.escape(name) + r"\s*(?:\(|\{)"
    )
    indexes = [index for index, line in enumerate(lines) if pattern.match(line)]
    assert len(indexes) == 1, f"{name}: expected exactly one declaration, got {len(indexes)}"

    index = indexes[0]
    start = index
    while start > 0 and lines[start - 1].lstrip().startswith("#["):
        start -= 1

    cfgs = [
        line.strip()
        for line in lines[start:index]
        if line.strip().startswith("#[cfg(")
    ]
    assert cfgs == [expected], f"{name}: expected [{expected}], got {cfgs}"
    print(f"PASS: {name} -> {expected}")

for name in (
    "first_start_path_is_symlink",
    "first_start_report_is_usable",
    "first_start_native_retry_state_path",
    "record_first_start_native_launch_failure",
):
    assert_one_cfg(name, platform_cfg)

for name in ("write_report", "valid_report"):
    assert_one_cfg(name, test_cfg)

assert_one_cfg(
    "windows_linux_first_start_profile_tests",
    test_cfg,
    declaration="mod",
)

print("PASS: all six helper cfgs and the test-only module contract.")
