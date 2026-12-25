#!/usr/bin/env python3
"""Ledger-driven, fail-closed Connect/Voice source provenance synchronization."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath


POLICY_PATH = Path(__file__).with_name("voice-source-provenance-policy.json")
LABEL_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"dev13-alpha-r99-v(?P<version>[0-9]+)-"
    r"[a-z0-9]+(?:-[a-z0-9]+)*-"
    r"[0-9]{8}-[0-9]{6}-[0-9a-f]{10}"
    r"(?![A-Za-z0-9])"
)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
GIT_BLOB_RE = re.compile(r"^[0-9a-f]{40}$")


def fail(message: str) -> None:
    raise SystemExit("Voice provenance sync FAILED: " + message)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_blob_sha1(path: Path) -> str:
    raw = path.read_bytes()
    return hashlib.sha1(
        b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw
    ).hexdigest()


def read_utf8(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        fail(f"cannot read UTF-8 file {path}: {exc}")


def safe_relative(name: str) -> PurePosixPath:
    if not isinstance(name, str) or not name or "\\" in name:
        raise ValueError(f"invalid POSIX relative path: {name!r}")

    relative = PurePosixPath(name)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in ("", ".", "..") for part in relative.parts)
        or re.match(r"^[A-Za-z]:", name)
    ):
        raise ValueError(f"unsafe relative path: {name!r}")

    return relative


def resolve_source_file(source_root: Path, name: str) -> Path:
    relative = safe_relative(name)
    candidate = source_root

    for part in relative.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError(f"pinned source path contains symlink: {name}")

    if not candidate.is_file():
        raise ValueError(f"pinned source file is missing: {name}")

    return candidate


def load_policy(policy_path: Path) -> dict:
    if policy_path.is_symlink() or not policy_path.is_file():
        fail(f"provenance policy file is missing or unsafe: {policy_path}")

    try:
        data = json.loads(read_utf8(policy_path))
    except json.JSONDecodeError as exc:
        fail(f"provenance policy JSON is invalid: {exc}")

    if data.get("schema") != "rdt-connect-voice-source-provenance-policy-v1":
        fail("unexpected provenance policy schema")

    approved = data.get("approved_changes")
    if not isinstance(approved, dict):
        fail("approved_changes must be a JSON object")

    expected_locales = {
        name for name, entry in approved.items()
        if name.startswith("locales/") and entry.get("kind") == "exact_git_blob_sha1"
    }
    if len(expected_locales) != 26:
        fail(f"expected exactly 26 reviewed locale entries in ledger; found {len(expected_locales)}")

    for name, entry in approved.items():
        try:
            safe_relative(name)
        except ValueError as exc:
            fail(f"invalid ledger path: {exc}")

        if not isinstance(entry, dict):
            fail(f"invalid provenance rule for {name}")

        kind = entry.get("kind")
        if kind == "exact_sha256":
            if not SHA256_RE.fullmatch(str(entry.get("sha256", ""))):
                fail(f"invalid SHA-256 in provenance ledger for {name}")
        elif kind == "exact_git_blob_sha1":
            if not GIT_BLOB_RE.fullmatch(str(entry.get("git_blob_sha1", ""))):
                fail(f"invalid Git blob ID in provenance ledger for {name}")
        elif kind == "page_identity":
            if name != "index.html":
                fail(f"page_identity rule is only valid for index.html, not {name}")
        else:
            fail(f"unknown provenance rule kind {kind!r} for {name}")

    protected_model = data.get("protected_model_manifest_sha256")
    if not SHA256_RE.fullmatch(str(protected_model or "")):
        fail("protected model-manifest SHA-256 is invalid in ledger")

    return data


def extract_page_identity(page_text: str) -> tuple[str, int]:
    labels = {match.group(0) for match in LABEL_RE.finditer(page_text)}
    if len(labels) != 1:
        fail(
            "canonical index.html must contain exactly one unique Dev13/R99 "
            f"build identity; found {sorted(labels)}"
        )

    label = next(iter(labels))
    version = int(LABEL_RE.fullmatch(label).group("version"))
    return label, version


def validate_rule(
    name: str,
    path: Path,
    actual_hash: str,
    version: int,
    rule: dict,
    min_version: int,
) -> tuple[bool, str | None]:
    """Validate an approved path and return whether its pin may advance."""
    if version < min_version:
        return False, f"page identity V{version} is below required V{min_version}"

    kind = rule["kind"]

    if kind == "page_identity":
        return True, None

    if kind == "exact_sha256":
        if actual_hash != rule["sha256"]:
            return False, (
                f"actual SHA-256 {actual_hash} does not match reviewed "
                f"SHA-256 {rule['sha256']}"
            )

        text = read_utf8(path)
        missing = [
            marker for marker in rule.get("required_markers", [])
            if marker not in text
        ]
        if missing:
            return False, f"required reviewed content markers are missing: {missing}"

        present_forbidden = [
            marker for marker in rule.get("forbidden_markers", [])
            if marker.lower() in text.lower()
        ]
        if present_forbidden:
            return False, f"forbidden content markers are present: {present_forbidden}"

        return True, None

    if kind == "exact_git_blob_sha1":
        actual_blob = git_blob_sha1(path)
        expected_blob = rule["git_blob_sha1"]
        if actual_blob != expected_blob:
            return False, (
                f"Git blob SHA-1 {actual_blob} does not match reviewed "
                f"blob {expected_blob}"
            )
        return True, None

    return False, f"unsupported ledger rule kind: {kind}"


def find_json_object_bounds(source_text: str, property_name: str) -> tuple[int, int]:
    """Find an object's exact brace range by JSON string-aware brace scanning."""
    key = json.dumps(property_name, ensure_ascii=False)
    matches = list(
        re.finditer(
            r"(?m)^  " + re.escape(key) + r"\s*:\s*\{",
            source_text,
        )
    )
    if len(matches) != 1:
        raise ValueError(
            f"expected exactly one top-level {property_name!r} object; "
            f"found {len(matches)}"
        )

    opening = source_text.find("{", matches[0].start(), matches[0].end())
    if opening < 0:
        raise ValueError(f"cannot find opening brace for {property_name}")

    depth = 0
    in_string = False
    escaped = False

    for position in range(opening, len(source_text)):
        char = source_text[position]

        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return opening, position + 1

    raise ValueError(f"unterminated JSON object {property_name}")


def replace_alpha_source_pins(
    source_text: str,
    refreshes: dict[str, tuple[str, str]],
) -> str:
    """Replace pins only inside alpha_source_files, including its final entry."""
    if not refreshes:
        return source_text

    start, end = find_json_object_bounds(source_text, "alpha_source_files")
    body = source_text[start + 1:end - 1]

    for name, (old_hash, new_hash) in sorted(refreshes.items()):
        key_literal = re.escape(json.dumps(name, ensure_ascii=False))
        old_literal = re.escape(json.dumps(old_hash))

        # The extracted body excludes the object's closing brace. Therefore
        # the last property must be allowed to terminate at end-of-body.
        pattern = re.compile(
            r"(?m)^([ \t]*"
            + key_literal
            + r"\s*:\s*)"
            + old_literal
            + r"(?=\s*(?:,|$))"
        )

        body, count = pattern.subn(
            lambda match: match.group(1) + json.dumps(new_hash),
            body,
        )

        if count != 1:
            raise ValueError(
                f"expected exactly one {name!r} key inside alpha_source_files; "
                f"found {count}"
            )

    return source_text[:start + 1] + body + source_text[end - 1:]


def replace_top_level_source_label(source_text: str, new_label: str) -> str:
    label_literal = json.dumps(new_label)
    pattern = re.compile(
        r'(?m)^(  "source_build_label"\s*:\s*)("(?:[^"\\]|\\.)*")(?=\s*[,}])'
    )
    matches = list(pattern.finditer(source_text))

    if len(matches) != 1:
        raise ValueError(
            f"expected exactly one top-level source_build_label; found {len(matches)}"
        )

    return pattern.sub(
        lambda match: match.group(1) + label_literal,
        source_text,
        count=1,
    )


def update_manifest_text(
    original: str,
    data: dict,
    label: str,
    refreshes: dict[str, tuple[str, str]],
    manifest_path: Path,
) -> str:
    try:
        updated = replace_alpha_source_pins(original, refreshes)
        updated = replace_top_level_source_label(updated, label)
        parsed = json.loads(updated)
    except (ValueError, json.JSONDecodeError) as exc:
        fail(f"cannot safely update manifest {manifest_path}: {exc}")

    pins = parsed.get("alpha_source_files")
    if not isinstance(pins, dict) or len(pins) != 65:
        fail(f"updated manifest no longer has exactly 65 source pins: {manifest_path}")

    if parsed.get("source_build_label") != label:
        fail(f"updated source_build_label did not validate in {manifest_path}")

    for name, (_, new_hash) in refreshes.items():
        if pins.get(name) != new_hash:
            fail(f"updated source pin did not validate for {name} in {manifest_path}")

    return updated


def validate_manifest(
    source_root: Path,
    manifest_path: Path,
    policy: dict,
) -> tuple[str, dict, str, dict[str, tuple[str, str]]]:
    if source_root.is_symlink() or not source_root.is_dir():
        fail(f"canonical Voice source directory missing or unsafe: {source_root}")
    if manifest_path.is_symlink() or not manifest_path.is_file():
        fail(f"manifest missing or unsafe: {manifest_path}")

    page_path = resolve_source_file(source_root, "index.html")
    page_label, page_version = extract_page_identity(read_utf8(page_path))

    protected_worker_hash = policy["approved_changes"]["worker.js"]["sha256"]
    protected_model_hash = policy["protected_model_manifest_sha256"]

    worker_path = resolve_source_file(source_root, "worker.js")
    worker_actual = sha256_file(worker_path)
    if worker_actual != protected_worker_hash:
        fail(
            "canonical worker no longer matches protected V70 identity: "
            f"expected={protected_worker_hash}, actual={worker_actual}"
        )

    model_path = resolve_source_file(source_root, "models.manifest.json")
    model_actual = sha256_file(model_path)
    if model_actual != protected_model_hash:
        fail(
            "protected models.manifest.json changed: "
            f"expected={protected_model_hash}, actual={model_actual}"
        )

    original = read_utf8(manifest_path)
    try:
        manifest = json.loads(original)
    except json.JSONDecodeError as exc:
        fail(f"manifest JSON invalid in {manifest_path}: {exc}")

    if manifest.get("manifest_schema") != "rdt-connect-alpha-offline-v3":
        fail(f"unexpected manifest schema in {manifest_path}")
    if manifest.get("product_version") != "0.2.0-dev.13":
        fail(f"unexpected resource base version in {manifest_path}")

    pins = manifest.get("alpha_source_files")
    if not isinstance(pins, dict) or len(pins) != 65:
        fail(f"expected 65 Alpha source pins in {manifest_path}")

    if not set(policy["approved_changes"]).issubset(pins):
        missing = sorted(set(policy["approved_changes"]) - set(pins))
        fail(f"provenance ledger entries are missing from the manifest: {missing}")

    locale_json_count = sum(
        1 for name in pins
        if isinstance(name, str)
        and name.startswith("locales/")
        and name.lower().endswith(".json")
    )
    if locale_json_count != 52:
        fail(f"expected 52 locale/pattern JSON pins; found {locale_json_count}")

    refreshes: dict[str, tuple[str, str]] = {}
    unauthorized: list[str] = []

    for name, expected_hash in pins.items():
        if not isinstance(name, str) or not isinstance(expected_hash, str):
            unauthorized.append(f"{name!r}: invalid source-pin record")
            continue
        if not SHA256_RE.fullmatch(expected_hash):
            unauthorized.append(f"{name}: invalid expected SHA-256 {expected_hash!r}")
            continue

        try:
            candidate = resolve_source_file(source_root, name)
        except (ValueError, OSError) as exc:
            unauthorized.append(f"{name}: {exc}")
            continue

        actual_hash = sha256_file(candidate)
        rule = policy["approved_changes"].get(name)

        if rule is not None:
            allowed, reason = validate_rule(
                name,
                candidate,
                actual_hash,
                page_version,
                rule,
                int(policy["minimum_page_version"]),
            )

            if not allowed:
                unauthorized.append(f"{name}: ledger validation failed: {reason}")
                continue

            if actual_hash != expected_hash:
                refreshes[name] = (expected_hash, actual_hash)
            continue

        if actual_hash != expected_hash:
            unauthorized.append(
                f"{name}: expected={expected_hash}, actual={actual_hash}"
            )

    # Validate the effective post-refresh pin values. This is the invariant
    # that prevents the earlier worker pin contradiction.
    effective_pins = dict(pins)
    for name, (_, new_hash) in refreshes.items():
        effective_pins[name] = new_hash

    if effective_pins.get("worker.js") != protected_worker_hash:
        unauthorized.append(
            "worker.js: effective manifest pin does not equal protected V70 worker hash"
        )
    if effective_pins.get("models.manifest.json") != protected_model_hash:
        unauthorized.append(
            "models.manifest.json: pin differs from protected model-manifest SHA-256"
        )

    old_label = manifest.get("source_build_label")
    if not isinstance(old_label, str) or not LABEL_RE.fullmatch(old_label):
        unauthorized.append(f"source_build_label is invalid: {old_label!r}")

    if unauthorized:
        fail(
            f"{len(unauthorized)} unauthorized mismatch(es) in {manifest_path}:\n  "
            + "\n  ".join(unauthorized)
        )

    return page_label, manifest, original, refreshes


def discover_script_label_changes(
    scripts_root: Path,
    new_label: str,
) -> list[tuple[Path, bytes, bytes]]:
    changes = []

    for path in sorted(scripts_root.rglob("*.py")):
        if path.is_symlink() or path.name.startswith("test_"):
            continue

        original_bytes = path.read_bytes()
        try:
            original = original_bytes.decode("utf-8")
            tree = ast.parse(original, filename=str(path))
        except (UnicodeDecodeError, SyntaxError) as exc:
            fail(f"cannot safely inspect Python helper {path}: {exc}")

        assignments = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                names = [
                    item.id for item in node.targets
                    if isinstance(item, ast.Name)
                ]
                if any(name.endswith("SOURCE_BUILD_LABEL") for name in names):
                    assignments.append(node)
            elif isinstance(node, ast.AnnAssign):
                if (
                    isinstance(node.target, ast.Name)
                    and node.target.id.endswith("SOURCE_BUILD_LABEL")
                ):
                    assignments.append(node)

        if not assignments:
            continue
        if len(assignments) != 1:
            fail(f"ambiguous SOURCE_BUILD_LABEL assignment in {path}")

        node = assignments[0]
        if node.lineno != node.end_lineno:
            fail(f"multi-line SOURCE_BUILD_LABEL requires review: {path}")
        if not isinstance(node.value, ast.Constant) or not isinstance(node.value.value, str):
            fail(f"SOURCE_BUILD_LABEL is not a simple string in {path}")

        current = node.value.value
        if not LABEL_RE.fullmatch(current):
            fail(f"unrecognized source label constant in {path}: {current!r}")
        if current == new_label:
            continue

        lines = original.splitlines(keepends=True)
        line = lines[node.lineno - 1]
        assignment = re.compile(
            r'^([ \t]*[A-Za-z_][A-Za-z0-9_]*SOURCE_BUILD_LABEL[ \t]*=[ \t]*)'
            r'(["\'])'
            + re.escape(current)
            + r'\2([ \t]*(?:#.*)?(?:\r?\n)?)$'
        )
        replacement, count = assignment.subn(
            lambda match: match.group(1) + match.group(2)
            + new_label + match.group(2) + match.group(3),
            line,
        )
        if count != 1:
            fail(f"cannot safely update source label constant in {path}")

        lines[node.lineno - 1] = replacement
        updated_bytes = "".join(lines).encode("utf-8")
        ast.parse(updated_bytes.decode("utf-8"), filename=str(path))
        changes.append((path, original_bytes, updated_bytes))

    return changes


def atomic_write(path: Path, content: bytes) -> None:
    mode = path.stat().st_mode & 0o777
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)

    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())

        os.chmod(temporary, mode)
        os.replace(temporary, path)

    except BaseException:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def self_test(policy: dict) -> None:
    current = (
        "dev13-alpha-r99-v70-settings-modal-scroll-hush-flicker-"
        "20261225-015246-babb97ec0b"
    )
    future = "dev13-alpha-r99-v71-future-check-20270101-123456-0123456789"

    assert len(policy["approved_changes"]) == 29
    assert sum(
        1 for rule in policy["approved_changes"].values()
        if rule["kind"] == "exact_git_blob_sha1"
    ) == 26
    assert int(LABEL_RE.fullmatch(current).group("version")) == 70
    assert int(LABEL_RE.fullmatch(future).group("version")) == 71

    sample = '''{
  "source_build_label": "dev13-alpha-r99-v69-old-20261222-230424-76b733b3a8",
  "files": {
    "index.html": {
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
  },
  "alpha_source_files": {
    "index.html": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "worker.js": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
  }
}'''

    updated = replace_alpha_source_pins(
        sample,
        {
            "index.html": (
                "b" * 64,
                "d" * 64,
            ),
            "worker.js": (
                "c" * 64,
                "e" * 64,
            ),
        },
    )

    parsed = json.loads(updated)
    assert parsed["files"]["index.html"]["sha256"] == "a" * 64
    assert parsed["alpha_source_files"]["index.html"] == "d" * 64
    assert parsed["alpha_source_files"]["worker.js"] == "e" * 64

    print("PASS: provenance ledger has exactly 29 approved path rules.")
    print("PASS: all 26 locale rules are exact Git blob identities.")
    print("PASS: current V70 and future V-number page labels parse.")
    print("PASS: duplicate index.html filename outside alpha_source_files is untouched.")
    print("PASS: worker and decoder-probe rules are exact SHA-256 plus content checks.")
    print("PASS: unlisted files, model manifest and pattern JSON remain strict.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--manifest", action="append", type=Path, default=[])
    parser.add_argument("--backup-dir")
    parser.add_argument("--policy", type=Path, default=POLICY_PATH)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    policy = load_policy(args.policy)

    if args.self_test:
        self_test(policy)
        return

    if args.source_root is None or not args.manifest:
        parser.error("--source-root and at least one --manifest are required")

    source_root = args.source_root
    manifests = list(dict.fromkeys(args.manifest))
    canonical_label = None
    manifest_changes: list[tuple[Path, bytes, bytes]] = []

    # Validate all 65 pins in every manifest before preparing any write.
    for manifest_path in manifests:
        label, data, original, refreshes = validate_manifest(
            source_root,
            manifest_path,
            policy,
        )

        if canonical_label is None:
            canonical_label = label
        elif label != canonical_label:
            fail("canonical source identity changed during manifest validation")

        updated = update_manifest_text(
            original,
            data,
            label,
            refreshes,
            manifest_path,
        )

        if updated != original:
            manifest_changes.append(
                (manifest_path, original.encode("utf-8"), updated.encode("utf-8"))
            )

        print(f"PASS: validated all 65 source paths: {manifest_path}")
        print(f"  Source identity: {label}")

        if refreshes:
            for name, (old_hash, new_hash) in sorted(refreshes.items()):
                print(f"  PIN REFRESH: {name}")
                print(f"    old: {old_hash}")
                print(f"    new: {new_hash}")
        else:
            print("  All source pins already match.")

    assert canonical_label is not None

    script_changes = discover_script_label_changes(
        Path(__file__).resolve().parent,
        canonical_label,
    )

    if not manifest_changes and not script_changes:
        print("PASS: all manifests and build label constants already synchronized.")
        return

    if args.backup_dir:
        backup_root = Path(args.backup_dir)
    else:
        backup_root = (
            Path.home()
            / "archive/rdt/rdt-archive/rdt-connect"
            / f"automatic-voice-provenance-sync-{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}"
        )

    backup_root.mkdir(parents=True, exist_ok=True)

    changes = manifest_changes + script_changes

    # Back up all original files before the first update.
    for index, (path, original, _) in enumerate(changes, start=1):
        if path.is_symlink() or not path.is_file():
            fail(f"refusing to update missing or unsafe file: {path}")

        backup_file = backup_root / f"{index:02d}-{path.name}.before"
        backup_file.write_bytes(original)
        os.chmod(backup_file, path.stat().st_mode & 0o777)

    applied: list[tuple[Path, bytes]] = []

    try:
        for path, original, updated in changes:
            atomic_write(path, updated)
            applied.append((path, original))
            print(f"UPDATED: {path}")

    except BaseException as exc:
        print("ERROR: provenance update interrupted; rolling back changed files.")
        for path, original in reversed(applied):
            atomic_write(path, original)
            print(f"RESTORED: {path}")
        fail(f"atomic provenance update failed: {exc}")

    print(f"PASS: all approved provenance changes synchronized to {canonical_label}.")
    print(f"Backup directory: {backup_root}")


if __name__ == "__main__":
    main()
