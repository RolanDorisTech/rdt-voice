#!/usr/bin/env python3
"""Select and verify reusable native build artifacts from a prior GitHub Actions run."""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

TRUSTED_REPOSITORY = "RolanDorisTech/rdt-voice"
API_ROOT = "https://api.github.com"

REUSE_STEP_NAMES = {
    "windows": "Verify and stage reusable Windows executable",
    "linux": "Verify and stage reusable Linux executable",
}

STEP_NAMES = {
    "windows": {
        "cleanup": "Remove stale Windows compile output after cache restore",
        "compile": "Compile native Windows app (no installer yet)",
        "provenance": "Write native Windows compile artifact provenance",
        "upload": "Upload compile-check executable and provenance (not a release build)",
    },
    "linux": {
        "cleanup": "Remove stale Linux compile output after cache restore",
        "compile": "Compile Linux desktop application (not a runtime test)",
        "provenance": "Write native Linux compile artifact provenance",
        "upload": "Upload native Linux build and provenance evidence",
    },
}


class ApiError(RuntimeError):
    pass


def _api_get(path: str, token: str) -> dict:
    if not path.startswith("/") or ".." in pathlib.PurePosixPath(path).parts:
        raise ApiError("Unsafe GitHub API path.")
    request = urllib.request.Request(
        API_ROOT + path,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "RDT-Connect-native-artifact-reuse",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if urllib.parse.urlparse(response.geturl()).hostname != "api.github.com":
                raise ApiError("GitHub API redirected outside api.github.com.")
            payload = response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ApiError("GitHub API request failed: " + str(error)) from error
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeError, ValueError) as error:
        raise ApiError("GitHub API returned invalid JSON.") from error
    if not isinstance(value, dict):
        raise ApiError("GitHub API response was not an object.")
    return value


def _write_outputs(values: dict[str, object], destination: str | None = None) -> None:
    target = destination or os.environ.get("GITHUB_OUTPUT")
    if not target:
        return
    with open(target, "a", encoding="utf-8", newline="\n") as stream:
        for key, value in values.items():
            text = "" if value is None else str(value)
            if "\n" in text or "\r" in text:
                raise ValueError("Multiline GitHub output value is prohibited: " + key)
            stream.write(f"{key}={text}\n")


def _expected_workflow_path(value: str) -> str:
    normalized = value.split("@", 1)[0]
    expected = pathlib.PurePosixPath(value)
    if expected.is_absolute() or ".." in expected.parts:
        raise ValueError("Unsafe expected workflow path.")
    return normalized


def _valid_source_run(run: dict, repository: str, sha: str, ref: str, workflow_file: str) -> tuple[bool, str]:
    if repository.casefold() != TRUSTED_REPOSITORY.casefold():
        return False, "Current repository is not the trusted canonical repository."
    run_repo = (run.get("repository") or {}).get("full_name", "")
    head_repo = (run.get("head_repository") or {}).get("full_name", "")
    if run_repo.casefold() != TRUSTED_REPOSITORY.casefold():
        return False, "Source run repository is not the trusted canonical repository."
    if head_repo.casefold() != TRUSTED_REPOSITORY.casefold():
        return False, "Source run did not originate from the canonical repository."
    if run.get("event") not in ("push", "workflow_dispatch"):
        return False, "Source run event is not trusted for artifact reuse."
    if run.get("head_sha") != sha:
        return False, "Source run commit differs from the current commit."
    if not ref.startswith("refs/heads/"):
        return False, "Reuse is restricted to branch refs."
    current_branch = ref.removeprefix("refs/heads/")
    if run.get("head_branch") != current_branch:
        return False, "Source run branch differs from the current branch."
    if run.get("path", "").split("@", 1)[0] != workflow_file:
        return False, "Source run used a different workflow file."
    return True, "source run identity accepted"


def _all_required_steps_succeeded(job: dict, platform_name: str) -> tuple[bool, str]:
    if job.get("status") != "completed":
        return False, "matching matrix job is not completed"
    if job.get("conclusion") not in ("success", "failure"):
        return False, "matching matrix job conclusion is not reusable"
    steps = job.get("steps")
    if not isinstance(steps, list):
        return False, "matching matrix job has no step records"
    by_name = {item.get("name"): item for item in steps if isinstance(item, dict)}
    compile_name = STEP_NAMES[platform_name]["compile"]
    compile_step = by_name.get(compile_name)
    if not compile_step or compile_step.get("status") != "completed":
        return False, "compile step is missing or incomplete"

    if compile_step.get("conclusion") == "skipped":
        reuse_name = REUSE_STEP_NAMES[platform_name]
        reuse_step = by_name.get(reuse_name)
        if (
            not reuse_step
            or reuse_step.get("status") != "completed"
            or reuse_step.get("conclusion") != "success"
        ):
            return False, "compile was skipped without a successful verified-reuse step"
    elif compile_step.get("conclusion") != "success":
        return False, "compile step did not succeed"

    for role in ("cleanup", "provenance", "upload"):
        name = STEP_NAMES[platform_name][role]
        step = by_name.get(name)
        if not step or step.get("status") != "completed" or step.get("conclusion") != "success":
            return False, "required step did not succeed: " + name
    return True, "required producer steps succeeded"


def select_candidate(
    source_run_id: str,
    *,
    platform_name: str,
    architecture: str,
    workflow_file: str,
    job_name: str,
    repository: str,
    sha: str,
    ref: str,
    token: str,
    api_get=None,
) -> dict | None:
    if not re.fullmatch(r"[1-9][0-9]*", source_run_id):
        raise ValueError("Source workflow run ID must contain decimal digits only.")
    if platform_name not in STEP_NAMES:
        raise ValueError("Unsupported platform.")
    if not token:
        raise ApiError("GITHUB_TOKEN is not available; build will run locally in this job.")
    if api_get is None:
        api_get = _api_get

    repo_path = urllib.parse.quote(repository, safe="/")
    run = api_get(f"/repos/{repo_path}/actions/runs/{source_run_id}", token)
    valid, reason = _valid_source_run(run, repository, sha, ref, workflow_file)
    if not valid:
        return None

    attempts = run.get("run_attempt")
    if not isinstance(attempts, int) or attempts < 1:
        return None
    artifact_response = api_get(
        f"/repos/{repo_path}/actions/runs/{source_run_id}/artifacts?per_page=100",
        token,
    )
    artifacts = artifact_response.get("artifacts", [])
    if not isinstance(artifacts, list):
        return None

    for attempt in range(attempts, 0, -1):
        jobs_response = api_get(
            f"/repos/{repo_path}/actions/runs/{source_run_id}/attempts/{attempt}/jobs?per_page=100",
            token,
        )
        jobs = jobs_response.get("jobs", [])
        if not isinstance(jobs, list):
            continue
        matching = [job for job in jobs if isinstance(job, dict) and job.get("name") == job_name]
        if len(matching) != 1:
            continue
        job = matching[0]
        step_ok, _ = _all_required_steps_succeeded(job, platform_name)
        if not step_ok:
            continue
        expected_name = (
            f"rdt-connect-{platform_name}-{architecture}-compile-check-"
            f"{source_run_id}-{attempt}"
        )
        for artifact in artifacts:
            if not isinstance(artifact, dict) or artifact.get("name") != expected_name:
                continue
            if artifact.get("expired") is True or not isinstance(artifact.get("id"), int):
                continue
            if int(artifact.get("size_in_bytes") or 0) <= 0:
                continue
            workflow_run = artifact.get("workflow_run")
            if not isinstance(workflow_run, dict) or str(workflow_run.get("id")) != source_run_id:
                continue
            expires_at = artifact.get("expires_at")
            if expires_at:
                try:
                    expiry = dt.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                except (AttributeError, ValueError):
                    continue
                if expiry <= dt.datetime.now(dt.timezone.utc):
                    continue
            return {
                "artifact_id": artifact["id"],
                "artifact_name": expected_name,
                "attempt": attempt,
                "job_id": job.get("id", ""),
                "job_name": job_name,
                "run_id": source_run_id,
            }
    return None



def select_latest_candidate(
    *,
    platform_name: str,
    architecture: str,
    workflow_file: str,
    job_name: str,
    repository: str,
    sha: str,
    ref: str,
    token: str,
    current_run_id: str = "",
    api_get=None,
) -> dict | None:
    """Find the newest verified artifact for this workflow, branch and commit."""
    if platform_name not in STEP_NAMES:
        raise ValueError("Unsupported platform.")
    if repository.casefold() != TRUSTED_REPOSITORY.casefold():
        return None
    if not ref.startswith("refs/heads/"):
        return None
    if not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        return None
    if not token:
        raise ApiError("GITHUB_TOKEN is unavailable; fresh compilation will run.")
    if api_get is None:
        api_get = _api_get

    expected_workflow = _expected_workflow_path(workflow_file)
    workflow_id = urllib.parse.quote(
        pathlib.PurePosixPath(expected_workflow).name,
        safe="",
    )
    repo_path = urllib.parse.quote(repository, safe="/")
    branch = ref.removeprefix("refs/heads/")
    current_run_id = str(current_run_id or "")
    summaries = []

    for page in range(1, 11):
        query = urllib.parse.urlencode({
            "branch": branch,
            "head_sha": sha,
            "status": "completed",
            "per_page": 100,
            "page": page,
            "sort": "created",
            "direction": "desc",
        })
        response = api_get(
            f"/repos/{repo_path}/actions/workflows/{workflow_id}/runs?{query}",
            token,
        )
        runs = response.get("workflow_runs")
        if not isinstance(runs, list):
            raise ApiError("GitHub workflow-run listing returned an invalid response.")
        summaries.extend(item for item in runs if isinstance(item, dict))
        if len(runs) < 100:
            break

    def run_order(summary):
        try:
            run_number = int(summary.get("run_number") or 0)
        except (TypeError, ValueError):
            run_number = 0
        try:
            run_id = int(summary.get("id") or 0)
        except (TypeError, ValueError):
            run_id = 0
        return (
            run_number,
            str(summary.get("created_at") or ""),
            run_id,
        )

    summaries.sort(key=run_order, reverse=True)
    checked_candidates = 0

    for summary in summaries:
        source_run_id = str(summary.get("id") or "")
        summary_path = summary.get("path")
        if not isinstance(summary_path, str):
            continue
        if (
            not re.fullmatch(r"[1-9][0-9]*", source_run_id)
            or source_run_id == current_run_id
            or summary.get("head_sha") != sha
            or summary.get("head_branch") != branch
            or summary_path.split("@", 1)[0] != expected_workflow
            or summary.get("event") not in ("push", "workflow_dispatch")
            or summary.get("status") != "completed"
        ):
            continue

        checked_candidates += 1
        candidate = select_candidate(
            source_run_id,
            platform_name=platform_name,
            architecture=architecture,
            workflow_file=expected_workflow,
            job_name=job_name,
            repository=repository,
            sha=sha,
            ref=ref,
            token=token,
            api_get=api_get,
        )
        if candidate:
            selected = dict(candidate)
            selected["run_id"] = source_run_id
            return selected
        if checked_candidates >= 25:
            return None

    return None

def _load_manifest_helper(repo_root: pathlib.Path):
    helper = repo_root / "rdt_connect/scripts/native_build_artifact.py"
    spec = importlib.util.spec_from_file_location("native_build_artifact_reuse", helper)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load native artifact manifest verifier.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _safe_file(path: pathlib.Path, label: str) -> pathlib.Path:
    if path.is_symlink() or not path.is_file():
        raise ValueError(label + " is missing or is a symlink.")
    resolved = path.resolve(strict=True)
    return resolved


def _atomic_copy(source: pathlib.Path, destination: pathlib.Path) -> None:
    if destination.is_symlink():
        raise ValueError("Refusing symlink destination: " + str(destination))
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=destination.name + ".reuse-", dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as stream, source.open("rb") as origin:
            shutil.copyfileobj(origin, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, destination)
    except BaseException:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass
        raise


def stage_candidate(
    repo_root: str,
    download_directory: str,
    destination_artifact: str,
    *,
    platform_name: str,
    architecture: str,
    rust_target: str,
    build_marker: str,
    workflow_file: str,
    workflow_name: str,
    expected_run_id: str,
    expected_run_attempt: str,
    expected_ref: str,
    expected_job_id: str,
    expected_artifact_id: str,
    expected_artifact_name: str,
) -> tuple[bool, str, dict]:
    root = pathlib.Path(repo_root).resolve(strict=True)
    download_root = pathlib.Path(download_directory).resolve(strict=True)
    try:
        download_root.relative_to(root)
    except ValueError as error:
        raise ValueError("Downloaded artifact directory is outside the workspace.") from error

    binary_name = "rdt-connect-desktop.exe" if platform_name == "windows" else "rdt-connect-desktop"
    manifest_name = binary_name + ".manifest.json"
    files = [path for path in download_root.rglob("*") if path.is_file() or path.is_symlink()]
    binaries = [path for path in files if path.name == binary_name]
    manifests = [path for path in files if path.name == manifest_name]
    if len(files) != 2 or len(binaries) != 1 or len(manifests) != 1:
        return False, "download did not contain exactly one executable and one manifest", {}
    binary = _safe_file(binaries[0], "Downloaded executable")
    manifest_path = _safe_file(manifests[0], "Downloaded manifest")

    module = _load_manifest_helper(root)
    expected = {
        "platform": platform_name,
        "architecture": architecture,
        "rust_target": rust_target,
        "build_marker": build_marker,
        "kind": "native-compile-check-no-installer",
        "workflow_file": workflow_file,
    }
    try:
        manifest = module.verify_manifest(root, str(manifest_path), str(binary), expected)
        records = manifest.get("artifacts")
        expected_artifact_path = (
            f"rdt_connect/src-tauri/target/{rust_target}/release/{binary_name}"
            if platform_name == "windows"
            else f"rdt_connect/src-tauri/target/release/{binary_name}"
        )
        if not isinstance(records, list) or records[0].get("path") != expected_artifact_path:
            raise ValueError("Manifest artifact output path does not match the platform target.")
        run = manifest.get("run")
        if not isinstance(run, dict):
            raise ValueError("Manifest run identity is missing.")
        exact = {
            "run_id": expected_run_id,
            "run_attempt": expected_run_attempt,
            "ref": expected_ref,
            "workflow": workflow_name,
            "job": expected_job_id,
        }
        for key, value in exact.items():
            if str(run.get(key) or "") != str(value):
                raise ValueError("Manifest producer run mismatch for " + key + ".")
        if not expected_artifact_id.isdigit() or not expected_artifact_name:
            raise ValueError("Selected GitHub artifact identity is incomplete.")

        destination = pathlib.Path(destination_artifact)
        target_abs = destination if destination.is_absolute() else root / destination
        resolved_parent = target_abs.parent.resolve()
        try:
            parent_relative = resolved_parent.relative_to(root)
        except ValueError as error:
            raise ValueError("Reuse destination is outside the workspace.") from error
        cursor = root
        for component in parent_relative.parts:
            cursor = cursor / component
            if cursor.is_symlink():
                raise ValueError("Reuse destination has a symlinked parent component.")
        if target_abs.is_symlink():
            raise ValueError("Reuse destination is a symlink.")
        _atomic_copy(binary, target_abs)
        if platform_name == "linux":
            os.chmod(target_abs, 0o755)
        info = {
            "reuse_from_run_id": expected_run_id,
            "reuse_from_run_attempt": expected_run_attempt,
            "reuse_from_artifact_id": expected_artifact_id,
            "reuse_from_artifact_name": expected_artifact_name,
            "reuse_from_manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "reuse_from_artifact_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        }
        return True, "verified prior artifact reused from run " + expected_run_id + " attempt " + expected_run_attempt, info
    except (OSError, ValueError, RuntimeError) as error:
        return False, str(error), {}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    select = sub.add_parser("select")
    select.add_argument("--source-run-id", default="")
    for name in ("platform", "architecture", "workflow-file", "job-name"):
        select.add_argument("--" + name, required=True)
    stage = sub.add_parser("stage")
    for name in (
        "repo-root", "download-directory", "destination-artifact",
        "platform", "architecture", "rust-target", "build-marker", "workflow-file",
        "workflow-name", "expected-run-id", "expected-run-attempt", "expected-ref", "expected-job-id",
        "expected-artifact-id", "expected-artifact-name",
    ):
        stage.add_argument("--" + name, required=True)
    stage.add_argument("--output-file", default=os.environ.get("GITHUB_OUTPUT"))
    return parser


def main() -> int:
    args = _parser().parse_args()
    if args.operation == "select":
        outputs = {"artifact_id": "", "artifact_name": "", "attempt": "", "job_id": "", "run_id": "", "found": "false"}
        try:
            selection = {
                "platform_name": args.platform,
                "architecture": args.architecture,
                "workflow_file": args.workflow_file,
                "job_name": args.job_name,
                "repository": os.environ.get("GITHUB_REPOSITORY", ""),
                "sha": os.environ.get("GITHUB_SHA", ""),
                "ref": os.environ.get("GITHUB_REF", ""),
                "token": os.environ.get("GITHUB_TOKEN", ""),
            }
            if args.source_run_id:
                candidate = select_candidate(args.source_run_id, **selection)
                if candidate is not None:
                    candidate = dict(candidate)
                    candidate["run_id"] = str(args.source_run_id)
            else:
                candidate = select_latest_candidate(
                    current_run_id=os.environ.get("GITHUB_RUN_ID", ""),
                    **selection,
                )
            if candidate:
                outputs.update({key: str(candidate[key]) for key in ("artifact_id", "artifact_name", "attempt", "job_id", "run_id")})
                outputs["found"] = "true"
                print("REUSE_CANDIDATE: " + json.dumps(candidate, sort_keys=True), flush=True)
            else:
                print("REUSE_UNAVAILABLE: no trusted, completed matching artifact; fresh build will run.", flush=True)
        except (ApiError, ValueError) as error:
            print("REUSE_UNAVAILABLE: " + str(error) + "; fresh build will run.", file=sys.stderr, flush=True)
        _write_outputs(outputs)
        return 0

    try:
        ok, reason, lineage = stage_candidate(
            args.repo_root,
            args.download_directory,
            args.destination_artifact,
            platform_name=args.platform,
            architecture=args.architecture,
            rust_target=args.rust_target,
            build_marker=args.build_marker,
            workflow_file=args.workflow_file,
            workflow_name=args.workflow_name,
            expected_run_id=args.expected_run_id,
            expected_run_attempt=args.expected_run_attempt,
            expected_ref=args.expected_ref,
            expected_job_id=args.expected_job_id,
            expected_artifact_id=args.expected_artifact_id,
            expected_artifact_name=args.expected_artifact_name,
        )
    except Exception as error:
        ok = False
        reason = f"artifact reuse validation failed ({type(error).__name__}): {error}"
        lineage = {}
    outputs = {"reused": "true" if ok else "false", "reuse_reason": reason}
    outputs.update({key: lineage.get(key, "") for key in (
        "reuse_from_run_id", "reuse_from_run_attempt", "reuse_from_artifact_id",
        "reuse_from_artifact_name", "reuse_from_manifest_sha256", "reuse_from_artifact_sha256",
    )})
    _write_outputs(outputs, args.output_file)
    print(("REUSE_ACCEPTED: " if ok else "REUSE_REJECTED: ") + reason, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
