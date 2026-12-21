import re
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = {"X64": ROOT / ".github/workflows/windows-x64-installer.yml", "ARM64": ROOT / ".github/workflows/windows-arm64-installer.yml"}

def qualification_step(architecture): source = WORKFLOWS[architecture].read_text(encoding="utf-8"); script = source.index("qualify-windows-installed-package.ps1"); starts = list(re.finditer(r"(?m)^[ \t]*-[ \t]*name:", source[:script])); assert starts, f"{architecture}: no workflow step found before qualifier invocation"; start = starts[-1].start(); following = re.search(r"(?m)^[ \t]*-[ \t]*name:", source[script:]); end = script + following.start() if following else len(source); return source[start:end]

@pytest.mark.parametrize("architecture", ("X64", "ARM64"))
def test_native_installer_invokes_updated_installed_package_qualifier(architecture): step = qualification_step(architecture); assert "shell: pwsh" in step.lower(), f"{architecture}: qualifier step must execute using native PowerShell"; assert "qualify-windows-installed-package.ps1" in step, f"{architecture}: qualifier invocation is missing"
