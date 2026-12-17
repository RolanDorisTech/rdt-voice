from pathlib import Path
import subprocess

ROOT = Path.cwd()
WORKFLOW = ROOT / ".github/workflows/publish-windows-updater-feed.yml"
SOURCE = WORKFLOW.read_text(encoding="utf-8")
STAR = chr(42)
SLASH = chr(92)

def bash_asset_matches(value, suffix, escaped=False): return subprocess.run(["bash", "-c", '[[ "$1" == ' + (SLASH if escaped else "") + STAR + suffix + ' ]]', "bash", value], check=False).returncode == 0
def bash_target_matches(value, family, escaped=False): return subprocess.run(["bash", "-c", '[[ "$1" == ' + family + "-" + (SLASH if escaped else "") + STAR + ' ]]', "bash", value], check=False).returncode == 0
def test_asset_suffix_patterns_match_valid_filenames(): assert all(bash_asset_matches("RDTConnect" + suffix, suffix) and not bash_asset_matches("RDTConnect" + suffix, suffix, True) and ('[[ "$ASSET" == ' + STAR + suffix + " ]]") in SOURCE for suffix in (".app.tar.gz", ".exe", ".AppImage"))
def test_windows_linux_family_patterns_match_all_targets(): assert all(bash_target_matches(target, family) and not bash_target_matches(target, family, True) for target, family in (("windows-aarch64", "windows"), ("windows-x86_64", "windows"), ("linux-aarch64", "linux"), ("linux-x86_64", "linux"))) and ('if [[ "$TARGET" == windows-' + STAR + ' || "$TARGET" == linux-' + STAR + " ]]; then") in SOURCE
def test_checksum_sidecars_remain_required(): assert 'patterns+=(--pattern "$ASSET.sha256" --pattern "$ASSET.sig.sha256")' in SOURCE
def test_unsupported_target_uses_active_case_fallback(): assert any(line.strip() == STAR + ")" for line in SOURCE.splitlines()) and not any(line.strip() == SLASH + STAR + ")" for line in SOURCE.splitlines())
def test_architecture_specific_feed_paths_remain_separate(): assert all(('"' + target + '": "' + feed + '"') in SOURCE for target, feed in (("windows-aarch64", "rdt_connect/updates/dev/windows/aarch64/latest.json"), ("windows-x86_64", "rdt_connect/updates/dev/windows/x86_64/latest.json"), ("linux-aarch64", "rdt_connect/updates/dev/linux/aarch64/latest.json"), ("linux-x86_64", "rdt_connect/updates/dev/linux/x86_64/latest.json")))
