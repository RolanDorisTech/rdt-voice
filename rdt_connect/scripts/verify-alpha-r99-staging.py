#!/usr/bin/env python3
"""Strict source, transformation and inventory verification for Dev13/R99."""

import hashlib
import json
import re
import sys
from pathlib import Path, PurePosixPath


SCHEMA = "rdt-connect-alpha-offline-v3"
PRODUCT_VERSION = "0.2.0-dev.13"
SOURCE_BUILD_LABEL = "dev13-alpha-r99-v63-settings-privacy-i18n-20261207-041340-0b9940a492"
EXPECTED_BUNDLE = "alpha-testing-current"
OOM_TRANSFORM = "rdt-connect-offline-easywhisper-v3-native-oom-bridge-v1"
REMOTE_TRANSFORM = "rdt-connect-offline-easywhisper-remote-origin-v3"
WORKER_TRANSFORM = "rdt-offline-runtime-worker-v1"
EXPECTED_INDEX_TRANSFORMS = [OOM_TRANSFORM, REMOTE_TRANSFORM]


def fail(message):
    raise SystemExit("Dev13/R99 staging verification FAILED: " + message)


def safe_relative(value):
    if not isinstance(value, str) or not value or "\\" in value:
        fail("manifest path is empty, invalid or not POSIX: " + repr(value))
    relative = PurePosixPath(value)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in ("", ".", "..") for part in relative.parts)
        or re.match(r"^[A-Za-z]:", value)
    ):
        fail("unsafe relative path in manifest: " + repr(value))
    return relative


def checked_root(path, label):
    if path.is_symlink() or not path.is_dir():
        fail(f"{label} directory is missing or unsafe: {path}")
    return path.resolve()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reject_symlinks(directory, label):
    for path in directory.rglob("*"):
        if path.is_symlink():
            fail(f"{label} contains a symlink: {path.relative_to(directory)}")


def exact_inventory(directory):
    result = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path.name != ".DS_Store":
            result[path.relative_to(directory).as_posix()] = sha(path)
    return result


if len(sys.argv) != 6:
    fail("expected SOURCE STAGED ASSETS VERSION MANIFEST")

source_arg, staged_arg, assets_arg = map(Path, sys.argv[1:4])
version = sys.argv[4]
manifest_path = Path(sys.argv[5])

source = checked_root(source_arg, "R99 source")
staged = checked_root(staged_arg, "staged frontend")
assets = checked_root(assets_arg, "staged assets")

if manifest_path.is_symlink() or not manifest_path.is_file():
    fail("staged manifest is missing or unsafe")
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

if manifest.get("manifest_schema") != SCHEMA:
    fail("manifest schema mismatch")
if manifest.get("product_version") != PRODUCT_VERSION:
    fail("product version mismatch")
if manifest.get("source_build_label") != SOURCE_BUILD_LABEL:
    fail("source build identity mismatch")
if manifest.get("bundle_version") != EXPECTED_BUNDLE or version != EXPECTED_BUNDLE:
    fail("bundle version mismatch")

alpha = manifest.get("alpha_source_files")
support = manifest.get("connect_support_files")
transformed = manifest.get("transformed_files")
recorded_files = manifest.get("files")

if not isinstance(alpha, dict) or len(alpha) != 65:
    fail("manifest must contain exactly 65 Alpha source SHA-256 records")
if not isinstance(support, dict) or len(support) != 7:
    fail("manifest must contain exactly seven Connect support SHA-256 records")
if manifest.get("alpha_locale_file_count") != 52:
    fail("manifest locale count must be 52")
if manifest.get("connect_support_file_count") != 7:
    fail("manifest support count must be seven")
if not isinstance(transformed, dict) or set(transformed) != {"index.html", "worker.js"}:
    fail("transformed_files must contain index.html and worker.js only")
if not isinstance(recorded_files, dict) or len(recorded_files) != 82:
    fail("final embedded files manifest must contain exactly 82 entries")
if manifest.get("file_count") != 82:
    fail("manifest file_count must be exactly 82")

reject_symlinks(source, "R99 source")
reject_symlinks(staged, "staged frontend")
reject_symlinks(assets, "staged assets")

source_actual = exact_inventory(source)
if set(source_actual) != set(alpha):
    missing = sorted(set(alpha) - set(source_actual))
    extra = sorted(set(source_actual) - set(alpha))
    fail(f"R99 source path inventory mismatch; missing={missing[:5]}, extra={extra[:5]}")

locale_count = sum(
    name.startswith("locales/") and name.lower().endswith(".json")
    for name in alpha
)
if locale_count != 52:
    fail(f"R99 source has {locale_count} locale JSON files, expected 52")

for name, expected in alpha.items():
    safe_relative(name)
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        fail("invalid Alpha source SHA-256 record: " + name)
    if source_actual[name] != expected:
        fail("R99 source SHA-256 mismatch: " + name)

index_record = transformed["index.html"]
worker_record = transformed["worker.js"]

if not isinstance(index_record, dict):
    fail("index.html transformation metadata is invalid")
if set(index_record) != {"source_sha256", "staged_sha256", "transforms"}:
    fail("index.html transformation metadata has unexpected keys")
if index_record.get("transforms") != EXPECTED_INDEX_TRANSFORMS:
    fail("index.html transforms must be native OOM bridge followed by remote origin")

if not isinstance(worker_record, dict):
    fail("worker.js transformation metadata is invalid")
if set(worker_record) != {"transform", "source_sha256", "staged_sha256"}:
    fail("worker.js transformation metadata has unexpected keys")
if worker_record.get("transform") != WORKER_TRANSFORM:
    fail("worker.js transform identity mismatch")

for name, record in (("index.html", index_record), ("worker.js", worker_record)):
    if record.get("source_sha256") != alpha.get(name):
        fail(f"{name} transform source hash does not match canonical R99")
    source_file = source.joinpath(*safe_relative(name).parts)
    staged_file = staged.joinpath(*safe_relative(name).parts)
    if source_file.is_symlink() or not source_file.is_file():
        fail(f"transformation source file missing or unsafe: {name}")
    if staged_file.is_symlink() or not staged_file.is_file():
        fail(f"transformed staged file missing or unsafe: {name}")
    if sha(source_file) != record["source_sha256"]:
        fail(f"{name} source hash mismatch")
    if sha(staged_file) != record["staged_sha256"]:
        fail(f"{name} staged hash mismatch")

transformed_names = {"index.html", "worker.js"}
support_names = set(support)
for name, expected in alpha.items():
    if name in transformed_names or name in support_names:
        continue
    staged_file = staged.joinpath(*safe_relative(name).parts)
    if staged_file.is_symlink() or not staged_file.is_file():
        fail("untransformed Alpha source missing from staged bundle: " + name)
    if sha(staged_file) != expected:
        fail("untransformed Alpha source differs from staged file: " + name)

for name, expected in support.items():
    relative = safe_relative(name)
    if not relative.parts or relative.parts[0] != "assets":
        fail("Connect support asset must be under assets/: " + name)
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        fail("invalid Connect support SHA-256 record: " + name)
    asset_file = assets.joinpath(*relative.parts[1:])
    staged_file = staged.joinpath(*relative.parts)
    if asset_file.is_symlink() or not asset_file.is_file():
        fail("Connect support asset missing or unsafe: " + name)
    if staged_file.is_symlink() or not staged_file.is_file():
        fail("Connect support asset missing from staged bundle: " + name)
    if sha(asset_file) != expected or sha(staged_file) != expected:
        fail("Connect support asset SHA-256 mismatch: " + name)

actual_files = exact_inventory(staged)
if len(actual_files) != 82:
    fail(f"staged bundle contains {len(actual_files)} files, expected 82")
if actual_files != recorded_files:
    missing = sorted(set(recorded_files) - set(actual_files))
    extra = sorted(set(actual_files) - set(recorded_files))
    mismatched = sorted(
        name for name in set(actual_files) & set(recorded_files)
        if actual_files[name] != recorded_files[name]
    )
    fail(
        "staged inventory/hash mismatch; "
        f"missing={missing[:5]}, extra={extra[:5]}, mismatched={mismatched[:5]}"
    )

html = (staged / "index.html").read_text(encoding="utf-8")
required_html = (
    '<meta name="rdt-connect-offline-easywhisper" content="disabled">',
    "/* RDT_CONNECT_REMOTE_ORIGIN_V1 */",
    "function rdtDefaultBackendUrl(",
    "u.origin === window.location.origin",
    "rdt_connect_native_oom_message",
    "RDT_CONNECT_NATIVE_OOM_MESSAGE",
    "function rdtIsNativeServerOutOfMemory(",
    "function rdtNativeServerOutOfMemoryMessage()",
    "RDT_NATIVE_SERVER_OUT_OF_MEMORY",
    "_httpStatus === 503 && /out of memory/i.test(_serverDetail)",
    "rdtIsNativeServerOutOfMemory(resp.status,t)",
    "setError(rdtNativeServerOutOfMemoryMessage())",
)
for marker in required_html:
    if marker not in html:
        fail("staged index.html missing required Connect marker: " + marker)

if html.count('<meta name="rdt-connect-offline-easywhisper" content="disabled">') != 1:
    fail("offline EasyWhisper marker must occur exactly once")
if html.count("/* RDT_CONNECT_REMOTE_ORIGIN_V1 */") != 1:
    fail("remote-origin marker must occur exactly once")

print("PASS: Dev13/R99 identity and bundle version")
print("PASS: 65 exact source paths and SHA-256 records")
print("PASS: 52 locale JSON files")
print("PASS: 7 Connect support asset paths and hashes")
print("PASS: ordered index OOM and remote-origin transformations")
print("PASS: unchanged worker transformation metadata")
print("PASS: 82 staged web files and hashes")
print("PASS: offline, same-origin and native OOM HTML markers")
