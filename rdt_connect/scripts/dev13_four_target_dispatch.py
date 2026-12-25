from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TARGETS = (
    ("windows-arm64", ".github/workflows/windows-arm64-installer.yml", None),
    ("windows-x64", ".github/workflows/windows-x64-installer.yml", None),
    ("linux-arm64", ".github/workflows/linux-native-qualification.yml", "arm64"),
    ("linux-x64", ".github/workflows/linux-native-qualification.yml", "x64"),
)

REPO = "RolanDorisTech/rdt-voice"
EXPECTED_BRANCH_PREFIX = "work/"
ARCH_ALIASES = {
    "arm64": "arm64",
    "aarch64": "arm64",
    "linuxarm64": "arm64",
    "linuxaarch64": "arm64",
    "linuxarm64sbsa": "arm64",
    "arm64sbsa": "arm64",
    "x64": "x64",
    "x8664": "x64",
    "amd64": "x64",
    "linuxx64": "x64",
    "linuxx8664": "x64",
    "linuxamd64": "x64",
}


class DispatchError(RuntimeError):
    pass


def norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def arch_class(value: Any) -> str | None:
    token = norm(value)
    if token in ARCH_ALIASES:
        return ARCH_ALIASES[token]

    # Workflow input names often prefix the architecture with selectors
    # such as run_linux_, build_target_, or linux_architecture_.
    # Recognize the architecture token inside those names too.
    has_arm64 = "arm64" in token or "aarch64" in token
    has_x64 = any(part in token for part in ("x8664", "amd64", "x64"))

    if has_arm64 and has_x64:
        return None
    if has_arm64:
        return "arm64"
    if has_x64:
        return "x64"
    return None


def _input_type(spec: dict[str, Any]) -> str:
    return str(spec.get("type", "string")).lower()


def find_linux_arch_selector(inputs: dict[str, Any]) -> dict[str, Any]:
    choices: list[dict[str, Any]] = []
    for name, spec in inputs.items():
        if _input_type(spec) != "choice":
            continue
        options = spec.get("options", [])
        if not isinstance(options, list):
            continue
        classes = {arch_class(option) for option in options}
        if {"arm64", "x64"}.issubset(classes):
            choices.append({"kind": "choice", "name": name, "options": options})

    if len(choices) == 1:
        return choices[0]
    if len(choices) > 1:
        preferred = [
            item for item in choices
            if any(word in norm(item["name"]) for word in ("arch", "target", "platform"))
        ]
        if len(preferred) == 1:
            return preferred[0]
        raise DispatchError(
            "Linux workflow has multiple architecture choice inputs; "
            "cannot choose safely: " + ", ".join(x["name"] for x in choices)
        )

    boolean_inputs = {
        name: spec for name, spec in inputs.items()
        if _input_type(spec) == "boolean"
        and any(word in norm(name) for word in ("linux", "arch", "target"))
    }
    arm = [
        name for name in boolean_inputs
        if arch_class(name) == "arm64"
    ]
    x64 = [
        name for name in boolean_inputs
        if arch_class(name) == "x64"
    ]
    if len(arm) == 1 and len(x64) == 1:
        return {
            "kind": "boolean-pair",
            "arm64": arm[0],
            "x64": x64[0],
        }

    raise DispatchError(
        "Linux workflow does not expose one unambiguous architecture selector. "
        "No Linux dispatches will be submitted."
    )


def choose_arch_option(options: list[Any], architecture: str) -> str:
    matches = [
        str(option) for option in options
        if arch_class(option) == architecture
    ]
    linux_matches = [x for x in matches if "linux" in norm(x)]
    if len(linux_matches) == 1:
        return linux_matches[0]
    if len(linux_matches) > 1:
        sbsa = [x for x in linux_matches if "sbsa" in norm(x)]
        if architecture == "arm64" and len(sbsa) == 1:
            return sbsa[0]
        raise DispatchError(
            f"Architecture selector has multiple Linux {architecture} choices: "
            f"{linux_matches}"
        )
    if len(matches) == 1:
        return matches[0]
    raise DispatchError(
        f"Cannot select one {architecture} choice from {options!r}"
    )


def parse_fallback(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def resolve_expression(
    value: Any,
    values: dict[str, str],
    schemas: dict[str, dict[str, Any]],
) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    match = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", raw)
    if not match:
        return raw

    expression = match.group(1).strip()
    pieces = re.split(r"\s*\|\|\s*", expression, maxsplit=1)
    reference = pieces[0].strip()
    if reference.startswith("inputs."):
        key = reference[len("inputs."):]
        resolved = values.get(key)
        if resolved is None:
            resolved = schemas.get(key, {}).get("default")
        if resolved is not None and str(resolved).lower() not in ("", "false", "null"):
            return str(resolved)
    elif reference in ("false", "true"):
        return reference
    else:
        raise DispatchError(
            f"Cannot safely resolve GitHub expression: {raw}"
        )

    if len(pieces) == 2:
        fallback = parse_fallback(pieces[1])
        if fallback:
            return fallback
    return None


def truth(value: Any) -> bool:
    return str(value).strip().lower() in ("true", "1", "yes", "on")


def build_dispatch_values(
    inputs: dict[str, Any],
    target: str,
    architecture: str | None,
    selector: dict[str, Any] | None,
) -> dict[str, str]:
    values: dict[str, str] = {}
    selector_values: dict[str, str] = {}

    if architecture and selector:
        if selector["kind"] == "choice":
            selector_values[selector["name"]] = choose_arch_option(
                selector["options"], architecture
            )
        else:
            selector_values[selector["arm64"]] = str(architecture == "arm64").lower()
            selector_values[selector["x64"]] = str(architecture == "x64").lower()

    for name, spec in inputs.items():
        key = norm(name)

        if name in selector_values:
            value = selector_values[name]
        elif key == "reuseonly":
            value = "true"
        elif "require" in key and "cache" in key and (
            "hit" in key or "component" in key
        ):
            value = "true"
        elif "allow" in key and any(
            item in key for item in ("build", "compile", "rebuild")
        ):
            value = "false"
        elif any(item in key for item in ("publish", "release", "deploy", "promote")):
            value = "false"
        elif "default" in spec:
            value = str(spec["default"])
        elif str(spec.get("required", "false")).lower() == "true":
            raise DispatchError(
                f"{target}: required workflow input {name!r} has no default "
                "and no safe target-specific value."
            )
        else:
            continue

        values[name] = value

    return values


def load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as exc:
        raise DispatchError("PyYAML is required to inspect GitHub workflows.") from exc

    if not path.is_file():
        raise DispatchError(f"Workflow file not found: {path}")
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    if not isinstance(data, dict):
        raise DispatchError(f"Invalid workflow YAML: {path}")
    return data


def workflow_inputs(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    on = doc.get("on", {})
    dispatch = on.get("workflow_dispatch") if isinstance(on, dict) else None
    if not isinstance(dispatch, dict):
        raise DispatchError("Workflow has no workflow_dispatch trigger.")
    inputs = dispatch.get("inputs", {})
    if not isinstance(inputs, dict):
        raise DispatchError("workflow_dispatch.inputs is not a mapping.")
    call = on.get("workflow_call", {}) if isinstance(on, dict) else {}
    call_inputs = call.get("inputs", {}) if isinstance(call, dict) else {}
    if not isinstance(call_inputs, dict):
        call_inputs = {}
    return inputs, call_inputs


def job_input_values(doc: dict[str, Any], key: str) -> list[Any]:
    result = []
    for job in doc.get("jobs", {}).values():
        if not isinstance(job, dict):
            continue
        values = job.get("with", {})
        if isinstance(values, dict):
            for name, value in values.items():
                if norm(name) == norm(key):
                    result.append(value)
    return result


def gate_values(
    key: str,
    dispatch_values: dict[str, str],
    dispatch_schema: dict[str, Any],
    call_schema: dict[str, Any],
    doc: dict[str, Any],
) -> list[str]:
    found: list[str] = []
    for schema in (dispatch_schema, call_schema):
        for name, spec in schema.items():
            if norm(name) != norm(key):
                continue
            value = dispatch_values.get(name)
            if value is None:
                value = spec.get("default")
            if value is not None:
                found.append(str(value))

    combined_schema = dict(call_schema)
    combined_schema.update(dispatch_schema)
    for raw in job_input_values(doc, key):
        value = resolve_expression(raw, dispatch_values, combined_schema)
        if value is not None:
            found.append(value)
    return found


def validate_policy(
    target: str,
    values: dict[str, str],
    dispatch_schema: dict[str, Any],
    call_schema: dict[str, Any],
    doc: dict[str, Any],
) -> None:
    reuse = gate_values("reuse_only", values, dispatch_schema, call_schema, doc)
    if not reuse or any(not truth(x) for x in reuse):
        raise DispatchError(
            f"{target}: cannot prove reuse_only=true across the workflow."
        )

    # Any exposed fresh-build/compile permission must be explicitly false.
    for schema in (dispatch_schema, call_schema):
        for name, spec in schema.items():
            key = norm(name)
            if "allow" in key and any(
                token in key for token in ("build", "compile", "rebuild")
            ):
                effective = values.get(name, spec.get("default"))
                if effective is not None and truth(effective):
                    raise DispatchError(
                        f"{target}: {name} resolves to true; refusing fresh build."
                    )

    for job in doc.get("jobs", {}).values():
        if not isinstance(job, dict):
            continue
        with_values = job.get("with", {})
        if not isinstance(with_values, dict):
            continue
        schema = dict(call_schema)
        schema.update(dispatch_schema)
        for name, raw in with_values.items():
            key = norm(name)
            if "allow" in key and any(
                token in key for token in ("build", "compile", "rebuild")
            ):
                effective = resolve_expression(raw, values, schema)
                if effective is None or truth(effective):
                    raise DispatchError(
                        f"{target}: job input {name} does not resolve to false."
                    )

    if target == "windows-arm64":
        cache = gate_values(
            "require_worker_component_cache_hits",
            values, dispatch_schema, call_schema, doc,
        )
        if not cache or any(not truth(x) for x in cache):
            raise DispatchError(
                "Windows ARM64: cannot prove exact worker-component cache hits "
                "are required."
            )

        cuda = gate_values(
            "allow_arm64_cuda_worker_build",
            values, dispatch_schema, call_schema, doc,
        )
        if not cuda or any(truth(x) for x in cuda):
            raise DispatchError(
                "Windows ARM64: fresh CUDA worker build is not provably disabled."
            )


def discover(root: Path) -> list[dict[str, Any]]:
    plans: list[dict[str, Any]] = []
    linux_selector = None
    linux_doc = None
    linux_dispatch = None
    linux_call = None

    for target, relative, architecture in TARGETS:
        path = root / relative
        if relative == ".github/workflows/linux-native-qualification.yml":
            if linux_doc is None:
                linux_doc = load_yaml(path)
                linux_dispatch, linux_call = workflow_inputs(linux_doc)
                linux_selector = find_linux_arch_selector(linux_dispatch)
            doc = linux_doc
            dispatch_schema = linux_dispatch
            call_schema = linux_call
            selector = linux_selector
        else:
            doc = load_yaml(path)
            dispatch_schema, call_schema = workflow_inputs(doc)
            selector = None

        values = build_dispatch_values(
            dispatch_schema, target, architecture, selector
        )
        validate_policy(
            target, values, dispatch_schema, call_schema, doc
        )

        plans.append({
            "target": target,
            "workflow": relative,
            "architecture": architecture,
            "inputs": values,
            "linux_selector": selector if architecture else None,
        })

    return plans


ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))"
)


def strip_terminal_escapes(value: str) -> str:
    """Remove ANSI CSI/OSC terminal formatting before machine parsing."""
    return ANSI_ESCAPE_RE.sub("", value)


def run_json(gh: str, root: Path, args: list[str]) -> Any:
    result = subprocess.run(
        [gh, *args], cwd=root, text=True, capture_output=True
    )
    if result.returncode:
        raise DispatchError(
            f"gh {' '.join(args[:5])} failed:\n"
            f"{result.stderr[-1600:]}"
        )
    try:
        clean_stdout = strip_terminal_escapes(result.stdout)
        return json.loads(clean_stdout)
    except json.JSONDecodeError as exc:
        stdout_preview = strip_terminal_escapes(result.stdout)[:500].replace("\n", "\\n")
        stderr_preview = strip_terminal_escapes(result.stderr)[:500].replace("\n", "\\n")
        raise DispatchError(
            f"GitHub CLI returned invalid JSON for: {' '.join(args[:4])}; "
            f"stdout={stdout_preview!r}; stderr={stderr_preview!r}"
        ) from exc


def filter_workflow_runs(
    payload: Any, workflow: str, branch: str
) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise DispatchError("Actions API response is not a JSON object.")
    rows = payload.get("workflow_runs")
    if not isinstance(rows, list):
        raise DispatchError(
            "Actions API response is missing its workflow_runs array."
        )

    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("path") != workflow:
            continue
        if row.get("head_branch") != branch:
            continue
        if row.get("event") != "workflow_dispatch":
            continue
        result.append(row)
    return result

def gh_text(gh: str, root: Path, args: list[str]) -> str:
    result = subprocess.run(
        [gh, *args], cwd=root, text=True, capture_output=True
    )
    if result.returncode:
        raise DispatchError(
            f"gh {' '.join(args[:5])} failed:\n{result.stderr[-2000:]}"
        )
    return result.stdout.strip()


def run_rows(
    gh: str, root: Path, workflow: str, branch: str
) -> list[dict[str, Any]]:
    # Use the REST endpoint for a specific workflow file. This avoids
    # depending on gh run list's CLI JSON formatting and --workflow parsing.
    workflow_file = Path(workflow).name
    payload = run_json(gh, root, [
        "api",
        f"repos/{REPO}/actions/workflows/{workflow_file}/runs",
        "-X", "GET",
        "-f", f"branch={branch}",
        "-f", "event=workflow_dispatch",
        "-F", "per_page=100",
    ])
    return filter_workflow_runs(payload, workflow, branch)

def register_run(
    gh: str,
    root: Path,
    plan: dict[str, Any],
    branch: str,
    commit: str,
    seen: set[str],
) -> dict[str, Any]:
    args = [
        "workflow", "run", plan["workflow"],
        "--repo", REPO, "--ref", branch,
    ]
    for name, value in plan["inputs"].items():
        args.extend(["-f", f"{name}={value}"])

    gh_text(gh, root, args)
    started = time.monotonic()

    for tick in range(60):
        rows = run_rows(gh, root, plan["workflow"], branch)
        matches = [
            row for row in rows
            if str(row["databaseId"]) not in seen
            and row.get("headSha") == commit
            and row.get("headBranch") == branch
            and row.get("event") == "workflow_dispatch"
        ]
        if len(matches) == 1:
            row = matches[0]
            seen.add(str(row["databaseId"]))
            return {
                "target": plan["target"],
                "workflow": plan["workflow"],
                "architecture": plan["architecture"],
                "inputs": plan["inputs"],
                "run_id": str(row["databaseId"]),
                "url": row.get("url", ""),
                "commit": commit,
                "branch": branch,
            }
        if len(matches) > 1:
            raise DispatchError(
                f"{plan['target']}: multiple new run IDs matched the same dispatch."
            )
        elapsed = int(time.monotonic() - started)
        print(
            f"\rRegister {plan['target']}: {elapsed}s",
            end="", flush=True,
        )
        time.sleep(3)

    raise DispatchError(
        f"{plan['target']}: dispatch accepted but no unique run ID registered. "
        "Do not dispatch it again automatically."
    )


def monitor_runs(
    gh: str, root: Path, records: list[dict[str, Any]], audit: Path
) -> None:
    pending = {record["run_id"]: record for record in records}
    started = time.monotonic()
    last_state: dict[str, str] = {}

    while pending:
        for run_id, record in list(pending.items()):
            state = run_json(gh, root, [
                "run", "view", run_id, "--repo", REPO,
                "--json", "status,conclusion,jobs",
            ])
            status = state["status"]
            conclusion = state.get("conclusion") or ""
            summary = "; ".join(
                f"{job['name']}={job['status']}/{job.get('conclusion') or 'pending'}"
                for job in state.get("jobs", [])
            )
            if last_state.get(run_id) != summary:
                print(f"\n{record['target']} [{run_id}]: {summary}")
                last_state[run_id] = summary

            elapsed = int(time.monotonic() - started)
            mm, ss = divmod(elapsed, 60)
            print(
                f"\rFour independent Actions runs [{'#' * (elapsed % 20):<20}] "
                f"{mm:02d}:{ss:02d}; active={len(pending)}",
                end="", flush=True,
            )

            if status == "completed":
                record["status"] = status
                record["conclusion"] = conclusion
                if conclusion != "success":
                    failed_log = audit / f"{record['target']}-failed.log"
                    with failed_log.open("w", encoding="utf-8") as output:
                        subprocess.run(
                            [gh, "run", "view", run_id,
                             "--repo", REPO, "--log-failed"],
                            cwd=root, stdout=output, stderr=subprocess.STDOUT,
                        )
                    record["failure_log"] = str(failed_log)
                del pending[run_id]

        time.sleep(15)

    print()
    artifacts: list[dict[str, Any]] = []
    for record in records:
        result = run_json(gh, root, [
            "api", f"repos/{REPO}/actions/runs/{record['run_id']}/artifacts?per_page=100",
        ])
        current = [
            {
                "id": item["id"],
                "name": item["name"],
                "size_bytes": item["size_in_bytes"],
                "expired": item["expired"],
            }
            for item in result.get("artifacts", [])
            if not item.get("expired")
        ]
        record["artifacts"] = current
        artifacts.extend(
            {"target": record["target"], **item} for item in current
        )

    (audit / "artifact-inventory.json").write_text(
        json.dumps(artifacts, indent=2) + "\n", encoding="utf-8"
    )
    (audit / "four-target-runs.json").write_text(
        json.dumps(records, indent=2) + "\n", encoding="utf-8"
    )

    print("\n========== FOUR INDEPENDENT RUN RESULTS ==========")
    for record in records:
        print(
            f"{record['target']}: {record['conclusion']} | "
            f"run={record['run_id']} | {record['url']}"
        )
        for item in record.get("artifacts", []):
            print(
                f"  {item['name']} | id={item['id']} | "
                f"{item['size_bytes']:,} bytes"
            )

    failed = [r for r in records if r.get("conclusion") != "success"]
    print(f"\nEvidence: {audit}")
    if failed:
        raise DispatchError(
            "One or more target workflows failed. Failure logs are archived."
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Dispatch and qualify four independent Dev13 W/L workflows."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--dispatch", action="store_true")
    parser.add_argument("--ref", required=True)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--audit", type=Path)
    args = parser.parse_args()

    root = args.repo_root.resolve()
    branch = subprocess.check_output(
        ["/usr/bin/git", "branch", "--show-current"],
        cwd=root, text=True,
    ).strip()
    if args.ref != branch:
        raise DispatchError(
            f"Requested ref {args.ref!r} is not the checked-out branch {branch!r}."
        )
    if not branch.startswith(EXPECTED_BRANCH_PREFIX):
        raise DispatchError("Refusing to dispatch from a non-work feature branch.")

    gh = __import__("shutil").which("gh")
    if not gh:
        raise DispatchError("GitHub CLI (gh) is unavailable.")

    plans = discover(root)
    print("Verified four separate workflow_dispatch plans:")
    for item in plans:
        arch = f" ({item['architecture']})" if item["architecture"] else ""
        print(f"  {item['target']}{arch}: {item['workflow']}")
        for name, value in item["inputs"].items():
            print(f"    {name}={value}")

    if args.preflight:
        print("\nPREFLIGHT PASS: no workflows were dispatched.")
        return 0

    tracked_changes = subprocess.check_output(
        ["/usr/bin/git", "diff", "--name-only"],
        cwd=root, text=True,
    ).strip()
    staged_changes = subprocess.check_output(
        ["/usr/bin/git", "diff", "--cached", "--name-only"],
        cwd=root, text=True,
    ).strip()
    if tracked_changes or staged_changes:
        raise DispatchError(
            "Tracked worktree/index changes exist; refusing dispatch."
        )

    for relative in (
        "rdt_connect/scripts/dev13_four_target_dispatch.py",
        "rdt_connect/scripts/test_dev13_four_target_dispatch.py",
    ):
        tracked = subprocess.run(
            ["/usr/bin/git", "ls-files", "--error-unmatch", relative],
            cwd=root, text=True, capture_output=True,
        )
        if tracked.returncode:
            raise DispatchError(
                f"Dispatcher source/test is not committed: {relative}"
            )

    remote = subprocess.check_output(
        ["/usr/bin/git", "ls-remote", "origin", f"refs/heads/{branch}"],
        cwd=root, text=True,
    ).strip()
    local_commit = subprocess.check_output(
        ["/usr/bin/git", "rev-parse", "HEAD"],
        cwd=root, text=True,
    ).strip()
    if not remote or remote.split()[0] != local_commit:
        raise DispatchError(
            "Remote branch SHA does not match local HEAD; refusing dispatch."
        )

    audit = args.audit or (
        Path.home()
        / "archive/rdt/rdt-archive/rdt-connect-wl"
        / "qualification-runs"
        / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    )
    audit.mkdir(parents=True, exist_ok=False)
    plan_record = {
        "repo": REPO,
        "branch": branch,
        "commit": local_commit,
        "dispatches": plans,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    (audit / "discovery-and-dispatch-plan.json").write_text(
        json.dumps(plan_record, indent=2) + "\n", encoding="utf-8"
    )

    records = []
    seen_by_workflow: dict[str, set[str]] = {}
    for plan in plans:
        workflow = plan["workflow"]
        seen = seen_by_workflow.setdefault(
            workflow,
            {
                str(row["databaseId"])
                for row in run_rows(gh, root, workflow, branch)
            },
        )
        record = register_run(
            gh, root, plan, branch, local_commit, seen
        )
        records.append(record)
        print(
            f"\nDISPATCHED {record['target']}: "
            f"run={record['run_id']} | {record['url']}"
        )

    (audit / "four-target-runs.json").write_text(
        json.dumps(records, indent=2) + "\n", encoding="utf-8"
    )
    monitor_runs(gh, root, records, audit)
    print("\nAll four independent workflow runs completed successfully.")
    print("No public release, updater promotion, merge, or deployment was performed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except DispatchError as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        raise SystemExit(2)
