from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
workflow_path = ROOT / ".github/workflows/linux-public-release.yml"
lock_workflow_path = ROOT / ".github/workflows/verify-actions-lock.yml"
action_lock_path = ROOT / ".github/workflows/actions.lock"

workflow = workflow_path.read_text(encoding="utf-8")
lock_workflow = lock_workflow_path.read_text(encoding="utf-8")
action_lock = action_lock_path.read_text(encoding="utf-8")

required = (
    'default: "50294460847"',
    "QUALIFICATION_RUN_ID: ${{ inputs.qualification_run_id }}",
    'QUALIFICATION_WORKFLOW_ID: "429808041"',
    "Windows and Linux four-target native qualification",
    ".github/workflows/windows-linux-native-qualification.yml",
    "Native Windows/Linux qualification",
    "189c72c0cf225197db3538935df041017607d031",
    "155133619885",
    "155133620696",
    "155133981306",
    "155134351185",
    "155232240808",
    "17236974124",
    "17237424556",
    "rdt-connect-linux-x64-qualification-50294460847-1",
    "rdt-connect-linux-ARM64-qualification-50294460847-1",
    "1484971895",
    "1707590621",
    "2027-03-18T12:23:04Z",
    "Run W/L hardware benchmark and OOM regression tests",
    "Require complete, independently verified Windows ARM64 worker set",
    "Report native platform results and fail closed",
    "expected_failed",
    "exact_success",
    "exact_failure",
    "both Linux jobs succeeded",
    "only the three pinned Windows/aggregate jobs failed",
    ".path == $path",
    "0.2.0-dev.12",
    "5L002",
    "4L002",
    "rdt-connect-v0.2.0-dev.12-5l002",
    "rdt-connect-v0.2.0-dev.12-4l002",
    "release-manifest.json",
    "minisign",
    ".sig",
    ".sha256",
    "--draft",
    "--workflow-name",
    "gh run download",
    "verify_release_artifact_manifest.py",
    "if: ${{ inputs.publish_release }}",
    "gh release create",
    "gh release download",
    "cmp -s",
)

missing = [item for item in required if item not in workflow]
if missing:
    sys.exit("FAIL: missing pinned promotion contract items: " + ", ".join(missing))

obsolete = (
    "49882243925",
    "57f8d18b2313bfde0f7b1b498ca80e2f6ab3a7db",
    "394730210",
    "RDT Connect Linux Native Qualification (manual)",
    ".github/workflows/linux-native-qualification.yml",
)
found = [item for item in obsolete if item in workflow]
if found:
    sys.exit("FAIL: obsolete qualification identity remains: " + ", ".join(found))

start = workflow.find("      - name: Validate exact qualification run and artifact identities")
end = workflow.find("      - name: Check out the exact qualified source", start + 1)
if start < 0 or end < 0:
    sys.exit("FAIL: run-validation step boundaries not found")
validation = workflow[start:end]

if ".path == $path" not in validation:
    sys.exit("FAIL: parent workflow API path check is missing")
if "exact_success" not in validation or "exact_failure" not in validation:
    sys.exit("FAIL: exact job/failure-step validation is missing")
if "expected_failed" not in validation:
    sys.exit("FAIL: exact failed-job allowlist is missing")

publish_index = workflow.find("publish_release:")
if publish_index < 0 or not re.search(
    r"(?m)^[ \t]+default:[ \t]*false[ \t]*$",
    workflow[publish_index:publish_index + 700],
):
    sys.exit("FAIL: publish_release must default to false")
if workflow.count("gh release create ") != 2:
    sys.exit("FAIL: expected exactly two Linux draft release creation commands")
if "if: ${{ inputs.publish_release }}" not in workflow:
    sys.exit("FAIL: publication is not behind the explicit publish_release input")

for forbidden in (
    "tauri build",
    "npm run tauri",
    "cargo build",
    "cmake --build",
    "actions/upload-artifact",
):
    if forbidden in workflow:
        sys.exit("FAIL: promotion workflow contains a build/upload command: " + forbidden)

if "actions/checkout@v7.0.1" not in workflow:
    sys.exit("FAIL: exact action-lock-pinned checkout action missing")
if ".github/workflows/linux-public-release.yml" not in action_lock:
    sys.exit("FAIL: Linux promotion workflow is absent from actions.lock")
if "check-linux-public-release-workflow-contract.py" not in lock_workflow:
    sys.exit("FAIL: static promotion contract is not wired into the action-lock workflow")
if lock_workflow.count("check-linux-public-release-workflow-contract.py") < 3:
    sys.exit("FAIL: action-lock workflow contract integration is incomplete")

print("PASS: parent workflow identity, metadata path and exact source run.")
print("PASS: two exact successful Linux jobs and only three pinned unrelated failures.")
print("PASS: both artifact IDs, names, sizes, expiry and source provenance.")
print("PASS: manifests, evidence, checksums, signatures and platform release markers.")
print("PASS: exact-byte draft releases, explicit publication gate and no rebuild.")
print("PASS: action lock and CI static contract integration.")
