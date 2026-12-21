import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
PINS = json.loads(
    (ROOT / "backend/whisper_cpp/engine-pins.json").read_text(encoding="utf-8")
)
FETCH_HELPER = (
    ROOT / ".github/scripts/fetch-pinned-whisper-source.ps1"
).read_text(encoding="utf-8")
WINDOWS_X64 = (
    ROOT / ".github/workflows/windows-x64-installer.yml"
).read_text(encoding="utf-8")
WINDOWS_ARM64 = (
    ROOT / ".github/workflows/windows-arm64-installer.yml"
).read_text(encoding="utf-8")
URL_PATTERN = (
    r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?"
)


def test_windows_x64_build_commands_preserve_direct_console_output(): assert "Tee-Object" not in WINDOWS_X64 and "2>&1 |" not in WINDOWS_X64 and re.search(r"(?m)^\s*npm ci\s*$", WINDOWS_X64) and re.search(r"(?m)^\s*npm run build\s*$", WINDOWS_X64) and "npm run tauri -- build --target x86_64-pc-windows-msvc --config src-tauri/tauri.windows.conf.json" in WINDOWS_X64


def test_windows_arm64_build_commands_preserve_direct_console_output(): assert "Tee-Object" not in WINDOWS_ARM64 and "2>&1 |" not in WINDOWS_ARM64 and re.search(r"(?m)^\s*npm ci\s*$", WINDOWS_ARM64) and re.search(r"(?m)^\s*npm run build\s*$", WINDOWS_ARM64) and "npm run tauri -- build --target aarch64-pc-windows-msvc --config src-tauri/tauri.windows.conf.json" in WINDOWS_ARM64


def test_pinned_whisper_repository_url_and_commit_are_valid(): assert re.fullmatch(URL_PATTERN, PINS["source_repository"]) and re.fullmatch(r"[0-9a-f]{40}", PINS["source_commit"])


def test_pinned_whisper_repository_url_rejects_noncanonical_urls(): assert all(re.fullmatch(URL_PATTERN, value) is None for value in ("http://github.com/ggml-org/whisper.cpp", "https://notgithub.com/ggml-org/whisper.cpp", "https://github.com/ggml-org/whisper.cpp/tree/main", "https://github.com/ggml-org/whisper.cpp/", "https://github.com/ggml-org/whisper.cpp?download=1", "https://user@github.com/ggml-org/whisper.cpp"))


def test_powershell_fetch_helper_separates_repository_and_commit_validation(): assert r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?$" in FETCH_HELPER and "$sourceCommit -notmatch '^[0-9a-f]{40}$'" in FETCH_HELPER and "Pinned whisper.cpp repository URL is invalid:" in FETCH_HELPER and "Pinned whisper.cpp commit identity is invalid:" in FETCH_HELPER and "git clone --filter=blob:none --no-checkout $sourceUrl $Destination" in FETCH_HELPER and "git -C $Destination checkout --detach $sourceCommit" in FETCH_HELPER
