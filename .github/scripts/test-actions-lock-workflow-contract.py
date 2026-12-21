#!/usr/bin/env python3
"""Protect Actions-lock CI coverage; gh-actions-lock validates dependency data."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
VERIFY = WORKFLOWS / "verify-actions-lock.yml"
LOCK = WORKFLOWS / "actions.lock"
SELF = ".github/scripts/test-actions-lock-workflow-contract.py"


def fail(message: str) -> None:
    print(f"FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)


text = VERIFY.read_text(encoding="utf-8")
lines = text.splitlines()


def event_body(event: str) -> str:
    marker = f"  {event}:"
    try:
        start = lines.index(marker)
    except ValueError:
        fail(f"verify workflow is missing {event!r} trigger")

    body = []
    for line in lines[start + 1 :]:
        if re.match(r"^  [A-Za-z_][A-Za-z0-9_-]*:\s*$", line):
            break
        if line == "jobs:":
            break
        body.append(line)
    return "\n".join(body)


for event in ("pull_request", "push"):
    body = event_body(event)
    if '".github/workflows/**"' not in body:
        fail(f"{event} must rerun verification for every workflow or lockfile change")
    if f'"{SELF}"' not in body:
        fail(f"{event} must rerun this regression test when it changes")

if "gh extension install github/gh-actions-lock --pin v0.5.1" not in text:
    fail("CI must install the pinned gh-actions-lock verifier")

if "gh actions-lock --verify --fail-on-warning" not in text:
    fail("CI must perform strict direct and transitive dependency verification")

UPDATER = WORKFLOWS / "qualify-published-windows-updates.yml"
updater_text = UPDATER.read_text(encoding="utf-8")
if "  workflow_dispatch:" not in updater_text:
    fail("RDT Connect published updater qualification must remain manually runnable")
if re.search(r"(?m)^  pull_request\s*:", updater_text):
    fail("RDT Connect published updater qualification must not run on every pull request")
if "RDT Connect" not in updater_text.splitlines()[0]:
    fail("published updater qualification must remain explicitly identified as RDT Connect")

def workflow_event_body(source: str, event: str, label: str) -> str:
    source_lines = source.splitlines()
    marker = f"  {event}:"
    try:
        start = source_lines.index(marker)
    except ValueError:
        fail(f"{label} is missing {event!r} trigger")
    body = []
    for line in source_lines[start + 1:]:
        if re.match(r"^  [A-Za-z_][A-Za-z0-9_-]*:\s*$", line):
            break
        if line == "jobs:":
            break
        body.append(line)
    return "\n".join(body)


# RDT Voice is a website: only website source changes should invoke Pages CI.
PAGES = WORKFLOWS / "rdt-voice-pages.yml"
pages_text = PAGES.read_text(encoding="utf-8")
if "name: RDT Voice GitHub Pages" not in pages_text.splitlines()[0]:
    fail("Pages workflow must be explicitly identified as RDT Voice")

for event in ("push", "pull_request"):
    body = workflow_event_body(pages_text, event, "RDT Voice Pages workflow")
    if "branches: [main]" not in body:
        fail(f"RDT Voice Pages {event} must remain scoped to main")
    for required_path in (
        '"site/**"',
        '"scripts/**"',
        '".github/workflows/rdt-voice-pages.yml"',
    ):
        if required_path not in body:
            fail(f"RDT Voice Pages {event} is missing path filter {required_path}")
    if '"rdt_connect/**"' in body or '"backend/**"' in body:
        fail(f"RDT Voice Pages {event} must not claim RDT Connect/backend paths")

if "  workflow_dispatch:" not in pages_text:
    fail("RDT Voice Pages must remain manually deployable")

# Native Windows compilation belongs to the separate RDT Connect desktop app.
WINDOWS = WORKFLOWS / "windows-port-check.yml"
windows_text = WINDOWS.read_text(encoding="utf-8")
if "name: RDT Connect Windows Port Check" not in windows_text.splitlines()[0]:
    fail("Windows native compile workflow must be explicitly identified as RDT Connect")

for event in ("push", "pull_request"):
    body = workflow_event_body(
        windows_text, event, "RDT Connect Windows Port Check"
    )
    if '"rdt_connect/**"' not in body:
        fail(f"RDT Connect Windows compile check must run for desktop source changes on {event}")
    for forbidden_path in ('"backend/**"', '"site/**"', '"scripts/**"',
                           '".github/workflows/windows-port-check.yml"'):
        if forbidden_path in body:
            fail(f"RDT Connect Windows compile check must not trigger for unrelated path {forbidden_path}")

# Linux desktop compile is distinct from Python and GGML qualification.
LINUX = WORKFLOWS / "linux-port-check.yml"
linux_text = LINUX.read_text(encoding="utf-8")
if "name: RDT Connect Linux native build check" not in linux_text.splitlines()[0]:
    fail("Linux native compile workflow must remain identified as RDT Connect")
for event in ("push", "pull_request"):
    body = workflow_event_body(linux_text, event, "RDT Connect Linux native build check")
    for required_path in ('"rdt_connect/**"', '".github/scripts/ubuntu-apt.sh"'):
        if required_path not in body:
            fail(f"Linux desktop compile is missing {required_path} for {event}")
    for forbidden_path in (
        '"backend/**"',
        '"backend/windows/**"',
        '"backend/whisper_cpp/**"',
        '"backend/linux/requirements-test.txt"',
        '".github/workflows/linux-port-check.yml"',
        '".github/workflows/native-ggml-cpu-smoke.yml"',
    ):
        if forbidden_path in body:
            fail(f"Linux desktop compile must not trigger for {forbidden_path}")

# The existing Windows Python qualification workflow handles lock changes
# natively without selecting desktop Tauri or GGML compile workflows.
WINDOWS_PYTHON = WORKFLOWS / "windows-python-lock-qualification.yml"
windows_python_text = WINDOWS_PYTHON.read_text(encoding="utf-8")
if "name: RDT Connect Windows Python Lock Qualification" not in windows_python_text.splitlines()[0]:
    fail("Windows Python qualification must remain identified as RDT Connect")
if "branches: [main]" not in windows_python_text:
    fail("Windows Python qualification push must remain scoped to main")
for event in ("push", "pull_request"):
    body = workflow_event_body(
        windows_python_text, event, "RDT Connect Windows Python Lock Qualification"
    )
    for required_path in (
        '"backend/windows/requirements-windows.txt"',
        '"backend/windows/requirements-windows-x64.txt"',
        '"backend/windows/requirements-windows-arm64.txt"',
    ):
        if required_path not in body:
            fail(f"Windows Python qualification is missing {required_path} for {event}")
    for forbidden_path in ('"backend/whisper_cpp/**"', '"rdt_connect/**"', '"backend/**"'):
        if forbidden_path in body:
            fail(f"Windows Python qualification must not trigger for {forbidden_path}")
if "  workflow_dispatch:" not in windows_python_text:
    fail("Windows Python qualification must remain manually runnable")
if "expected_source_sha:" not in windows_python_text:
    fail("Manual Windows qualification must retain source SHA confirmation")
if "expected_direct_requirements_sha256:" not in windows_python_text:
    fail("Manual Windows qualification must retain direct requirements hash confirmation")



# GitHub supports concurrency.queue: max, but actionlint v1.7.12 has a
# known schema false positive. Keep the suppression exact and path-scoped.
ACTIONLINT_CONFIG = ROOT / ".github/actionlint.yaml"
if not ACTIONLINT_CONFIG.is_file():
    fail("narrow actionlint compatibility configuration is missing")

actionlint_config = ACTIONLINT_CONFIG.read_text(encoding="utf-8")
if actionlint_config.count(
    'unexpected key "queue" for "concurrency" section'
) != 3:
    fail("actionlint queue compatibility must remain an exact three-workflow exception")

for workflow_path in (
    ".github/workflows/native-ggml-cpu-smoke.yml",
    ".github/workflows/platform-contracts.yml",
    ".github/workflows/publish-windows-updater-feed.yml",
):
    if workflow_path not in actionlint_config:
        fail(f"actionlint exception unexpectedly omits or changes {workflow_path}")

PLATFORM_CONTRACTS = WORKFLOWS / "platform-contracts.yml"
platform_contracts_text = PLATFORM_CONTRACTS.read_text(encoding="utf-8")
for event in ("push", "pull_request"):
    body = workflow_event_body(
        platform_contracts_text, event, "cross-platform contract validation"
    )
    if '".github/actionlint.yaml"' not in body:
        fail(f"{event} must rerun platform validation when actionlint config changes")



if not LOCK.is_file():
    fail("machine-generated Actions lockfile is missing")

lock_text = LOCK.read_text(encoding="utf-8")
if "'.github/workflows/qualify-published-windows-updates.yml':" not in lock_text:
    fail("published Windows/Linux updater workflow is not represented in actions.lock")

print("PASS: pull_request verifies all workflow and lockfile changes")
print("PASS: push verifies all workflow and lockfile changes")
print("PASS: this regression test is included in both path filters")
print("PASS: CI installs the pinned official lock verifier")
print("PASS: CI runs strict direct/transitive lock verification")
print("PASS: published updater workflow has a lockfile section")
print("PASS: RDT Connect updater qualification is manual-only")
print("PASS: RDT Voice Pages triggers are website-path scoped")
print("PASS: RDT Connect Windows compile triggers are Connect/backend scoped")
print("ACTIONS_LOCK_WORKFLOW_CONTRACT=PASS")
