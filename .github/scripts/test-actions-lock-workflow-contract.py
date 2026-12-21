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
if re.search(r"(?m)^  pull_request\\s*:", updater_text):
    fail("RDT Connect published updater qualification must not run on every pull request")
if "RDT Connect" not in updater_text.splitlines()[0]:
    fail("published updater qualification must remain explicitly identified as RDT Connect")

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
print("ACTIONS_LOCK_WORKFLOW_CONTRACT=PASS")
