from __future__ import annotations

import argparse
import json
import os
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
    fresh_builds_authorized: bool = False,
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
            value = "false" if fresh_builds_authorized else "true"
        elif "require" in key and "cache" in key and (
            "hit" in key or "component" in key
        ):
            value = "false" if fresh_builds_authorized else "true"
        elif "allow" in key and any(
            item in key for item in ("build", "compile", "rebuild")
        ):
            value = "true" if fresh_builds_authorized else "false"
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
    fresh_builds_authorized: bool = False,
) -> None:
    expected_reuse = not fresh_builds_authorized
    reuse = gate_values(
        "reuse_only", values, dispatch_schema, call_schema, doc
    )
    if not reuse or any(truth(value) != expected_reuse for value in reuse):
        expected = "false" if fresh_builds_authorized else "true"
        raise DispatchError(
            f"{target}: reuse_only must resolve to {expected}."
        )

    # Every exposed fresh worker-build permission must agree with the
    # explicit invocation mode. Defaults and reusable-workflow inputs count.
    for schema in (dispatch_schema, call_schema):
        for name, spec in schema.items():
            key = norm(name)
            if "allow" not in key or not any(
                token in key for token in ("build", "compile", "rebuild")
            ):
                continue
            effective = values.get(name, spec.get("default"))
            if effective is not None and truth(effective) != fresh_builds_authorized:
                raise DispatchError(
                    f"{target}: {name} does not match the authorized build mode."
                )

    combined_schema = dict(call_schema)
    combined_schema.update(dispatch_schema)
    for job in doc.get("jobs", {}).values():
        if not isinstance(job, dict):
            continue
        with_values = job.get("with", {})
        if not isinstance(with_values, dict):
            continue
        for name, raw in with_values.items():
            key = norm(name)
            if "allow" not in key or not any(
                token in key for token in ("build", "compile", "rebuild")
            ):
                continue
            effective = resolve_expression(raw, values, combined_schema)
            if (
                effective is None
                or truth(effective) != fresh_builds_authorized
            ):
                raise DispatchError(
                    f"{target}: job input {name} does not match "
                    "the authorized build mode."
                )

    cache = gate_values(
        "require_worker_component_cache_hits",
        values, dispatch_schema, call_schema, doc,
    )
    expected_cache = not fresh_builds_authorized
    if target == "windows-arm64" and not cache:
        raise DispatchError(
            "Windows ARM64: worker-component cache policy is not exposed."
        )
    if cache and any(truth(value) != expected_cache for value in cache):
        expected = "false" if fresh_builds_authorized else "true"
        raise DispatchError(
            f"{target}: require_worker_component_cache_hits must resolve "
            f"to {expected}."
        )

    if target == "windows-arm64":
        cuda = gate_values(
            "allow_arm64_cuda_worker_build",
            values, dispatch_schema, call_schema, doc,
        )
        if (
            not cuda
            or any(truth(value) != fresh_builds_authorized for value in cuda)
        ):
            expected = "true" if fresh_builds_authorized else "false"
            raise DispatchError(
                "Windows ARM64: allow_arm64_cuda_worker_build must resolve "
                f"to {expected}."
            )


def discover(
    root: Path, *, fresh_builds_authorized: bool = False
) -> list[dict[str, Any]]:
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
            dispatch_schema, target, architecture, selector,
            fresh_builds_authorized=fresh_builds_authorized,
        )
        validate_policy(
            target, values, dispatch_schema, call_schema, doc,
            fresh_builds_authorized=fresh_builds_authorized,
        )

        plans.append({
            "target": target,
            "workflow": relative,
            "architecture": architecture,
            "fresh_builds_authorized": fresh_builds_authorized,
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


def _gh_env() -> dict[str, str]:
    child_env = os.environ.copy()
    for key in ("FORCE_COLOR", "CLICOLOR_FORCE", "CLICOLOR", "GH_FORCE_TTY"):
        child_env.pop(key, None)
    child_env["NO_COLOR"] = "1"
    return child_env


def run_json(gh: str, root: Path, args: list[str]) -> Any:
    result = subprocess.run(
        [gh, *args], cwd=root, text=True, capture_output=True, env=_gh_env()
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

    result: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue

        row_path = row.get("path")
        row_branch = row.get("head_branch") or row.get("head_branch")
        row_event = row.get("event")
        if row_path != workflow or row_branch != branch:
            continue
        if row_event != "workflow_dispatch":
            continue

        run_id = row.get("id", row.get("id"))
        if run_id is None:
            raise DispatchError(
                "Matching Actions run has neither REST 'id' nor CLI 'id'."
            )

        normalized = dict(row)
        normalized["id"] = run_id
        normalized["head_sha"] = row.get("head_sha") or row.get("head_sha")
        normalized["head_branch"] = row_branch
        normalized["url"] = row.get("html_url") or row.get("url") or ""
        normalized["created_at"] = row.get("created_at") or row.get("created_at")
        result.append(normalized)

    return result

def gh_text(gh: str, root: Path, args: list[str]) -> str:
    result = subprocess.run(
        [gh, *args], cwd=root, text=True, capture_output=True, env=_gh_env()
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

def find_recent_recoverable_run(
    rows: list[dict[str, Any]],
    target: str,
    branch: str,
    commit: str,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    if target != "windows-arm64":
        return None

    current_time = now or datetime.now(timezone.utc)
    cutoff = current_time.timestamp() - 2 * 60 * 60
    candidates = []

    for row in rows:
        if row.get("head_sha") != commit or row.get("head_branch") != branch:
            continue
        if row.get("event") != "workflow_dispatch":
            continue

        created = row.get("created_at")
        if not created:
            continue
        try:
            created_at = datetime.fromisoformat(
                str(created).replace("Z", "+00:00")
            )
            if created_at.timestamp() < cutoff:
                continue
        except (TypeError, ValueError, OverflowError):
            continue

        if row.get("id") is not None:
            candidates.append(row)

    if len(candidates) > 1:
        raise DispatchError(
            "Multiple recent Windows ARM64 runs match this exact branch and "
            "commit. Refusing to guess which run belongs to the previous dispatch."
        )
    return candidates[0] if candidates else None


def register_run(
    gh: str,
    root: Path,
    plan: dict[str, Any],
    branch: str,
    commit: str,
    seen: set[str],
) -> dict[str, Any]:
    existing_rows = run_rows(gh, root, plan["workflow"], branch)
    recovered = find_recent_recoverable_run(
        existing_rows, plan["target"], branch, commit
    )
    if recovered is not None:
        recovered_id = str(recovered["id"])
        seen.add(recovered_id)
        print(
            f"\\nRECOVERED previously accepted {plan['target']} run "
            f"{recovered_id}: {recovered.get('url', '')}"
        )
        return {
            "target": plan["target"],
            "workflow": plan["workflow"],
            "architecture": plan["architecture"],
            "inputs": plan["inputs"],
            "run_id": recovered_id,
            "url": recovered.get("url", ""),
            "commit": commit,
            "branch": branch,
            "recovered_previous_dispatch": True,
        }

    if (
        plan["target"] == "windows-arm64"
        and os.environ.get("RDT_RECOVER_WINDOWS_ARM64") == "1"
    ):
        raise DispatchError(
            "The previous Windows ARM64 dispatch was accepted by gh, but no "
            "matching recent run is visible yet. Refusing to submit a duplicate."
        )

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
            if str(row["id"]) not in seen
            and row.get("head_sha") == commit
            and row.get("head_branch") == branch
            and row.get("event") == "workflow_dispatch"
        ]
        if len(matches) == 1:
            row = matches[0]
            seen.add(str(row["id"]))
            return {
                "target": plan["target"],
                "workflow": plan["workflow"],
                "architecture": plan["architecture"],
                "inputs": plan["inputs"],
                "run_id": str(row["id"]),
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
    parser.add_argument(
        "--fresh-builds-authorized",
        action="store_true",
        help=(
            "Explicitly authorize fresh native worker and installer builds; "
            "disables reuse-only and cache-hit-only gates."
        ),
    )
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

    plans = discover(
        root,
        fresh_builds_authorized=args.fresh_builds_authorized,
    )
    print(
        "Build mode: " + (
            "FRESH NATIVE BUILDS EXPLICITLY AUTHORIZED"
            if args.fresh_builds_authorized
            else "CACHE-ONLY REUSE"
        )
    )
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
        "fresh_builds_authorized": args.fresh_builds_authorized,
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
                str(row["id"])
                for row in run_rows(gh, root, workflow, branch)
            },
        )
        record = register_run(
            gh, root, plan, branch, local_commit, seen
        )
        records.append(record)
        (audit / "four-target-runs.json").write_text(
            json.dumps(records, indent=2) + "\\n",
            encoding="utf-8",
        )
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
