import ast
import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "rdt_connect/src-tauri/tauri.conf.json"
GENERATOR = ROOT / "rdt_connect/scripts/generate-updater-feed.py"
PUBLISHER = ROOT / ".github/workflows/publish-windows-updater-feed.yml"

ROUTES = {
    "darwin-aarch64": (
        "rdt_connect/updates/dev/darwin/aarch64/latest.json",
        "1",
        "1D54",
    ),
    "windows-aarch64": (
        "rdt_connect/updates/dev/windows/aarch64/latest.json",
        "2",
        "2A08",
    ),
    "windows-x86_64": (
        "rdt_connect/updates/dev/windows/x86_64/latest.json",
        "3",
        "3A04",
    ),
    "linux-aarch64": (
        "rdt_connect/updates/dev/linux/aarch64/latest.json",
        "4",
        "4L002",
    ),
    "linux-x86_64": (
        "rdt_connect/updates/dev/linux/x86_64/latest.json",
        "5",
        "5L002",
    ),
}

ENDPOINT = (
    "https://raw.githubusercontent.com/RolanDorisTech/rdt-voice/main/"
    "rdt_connect/updates/dev/{{target}}/{{arch}}/latest.json"
)


def load_generator():
    spec = importlib.util.spec_from_file_location(
        "rdt_connect_updater_feed_generator",
        GENERATOR,
    )
    assert spec is not None
    assert spec.loader is not None

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FEED_GENERATOR = load_generator()


def publisher_feed_mapping():
    lines = PUBLISHER.read_text(encoding="utf-8").splitlines()

    start = next(
        (
            index
            for index, line in enumerate(lines)
            if line.strip() == "feeds = {"
        ),
        None,
    )
    assert start is not None, "publisher workflow has no feeds mapping"

    indent = len(lines[start]) - len(lines[start].lstrip())
    end = next(
        (
            index
            for index in range(start + 1, len(lines))
            if len(lines[index]) - len(lines[index].lstrip()) == indent
            and lines[index].strip() == "}"
        ),
        None,
    )
    assert end is not None, "publisher feeds mapping is not closed"

    source = "\n".join(
        line[indent:]
        for line in lines[start : end + 1]
    )
    return ast.literal_eval(source.split("=", 1)[1].strip())


def make_manifest(version_target, platform_key):
    marker = ROUTES[version_target][2]
    version = f"0.2.0-dev.12.{marker}"
    tag = f"rdt-connect-v0.2.0-dev.12-{marker.lower()}"

    return {
        "version": version,
        "notes": "Isolated updater route contract fixture.",
        "pub_date": "2026-12-20T00:00:00Z",
        "platforms": {
            platform_key: {
                "url": (
                    "https://github.com/RolanDorisTech/rdt-voice/"
                    f"releases/download/{tag}/fixture"
                ),
                "signature": "isolated-test-signature",
            }
        },
    }


def test_tauri_endpoint_resolves_os_and_architecture_separately():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    updater = config["plugins"]["updater"]

    assert updater["endpoints"] == [ENDPOINT]
    assert updater["requireSignedVersion"] is True
    assert updater["dangerousInsecureTransportProtocol"] is False


def test_feed_generator_defines_exactly_five_platform_namespaces():
    expected = {
        target: route[1]
        for target, route in ROUTES.items()
    }

    assert FEED_GENERATOR.TARGET_PREFIXES == expected


def test_publisher_workflow_maps_all_five_targets_to_unique_feed_paths():
    expected = {
        target: route[0]
        for target, route in ROUTES.items()
    }
    actual = publisher_feed_mapping()

    assert actual == expected
    assert len(set(actual.values())) == 5


def test_generator_accepts_one_correctly_marked_manifest_per_platform():
    for target in ROUTES:
        manifest = make_manifest(target, target)

        validated = FEED_GENERATOR.validate_manifest(manifest, target)

        assert list(validated["platforms"]) == [target]
        assert validated["version"].endswith(
            "." + ROUTES[target][2]
        )


def test_generator_rejects_another_platforms_feed_key():
    for target in ROUTES:
        other_target = next(
            candidate
            for candidate in ROUTES
            if candidate != target
        )
        manifest = make_manifest(target, other_target)

        with pytest.raises(
            ValueError,
            match="only the requested target",
        ):
            FEED_GENERATOR.validate_manifest(manifest, target)


def test_generator_rejects_another_platforms_marker():
    for target in ROUTES:
        other_target = next(
            candidate
            for candidate in ROUTES
            if candidate != target
        )
        foreign_marker = ROUTES[other_target][2]
        version = f"0.2.0-dev.12.{foreign_marker}"

        with pytest.raises(ValueError, match="invalid for"):
            FEED_GENERATOR.parse_version(version, target)


def test_linux_updater_allows_only_the_published_appimage_bundle():
    source = (ROOT / "rdt_connect/src/main.ts").read_text(encoding="utf-8")

    assert 'import { getBundleType } from "@tauri-apps/api/app";' in source
    assert "function checkForApplicationUpdates(manual = false)" in source
    assert "if (!isTauri() || !isLinuxRuntime())" in source
    assert 'if (bundleType === "appimage")' in source
    assert 'setApplicationUpdateMessage("updater.checkFailed", {' in source
    assert "Automatic updates are not supported for this Linux package." in source
    assert "checkForApplicationUpdatesWithSupportedBundle(manual)" in source


def test_linux_package_guard_uses_existing_localized_failure_key():
    source = (ROOT / "rdt_connect/src/main.ts").read_text(encoding="utf-8")
    assert 'setApplicationUpdateMessage("updater.checkFailed", {' in source
    assert "Automatic updates are not supported for this Linux package." in source

    locale_dir = ROOT / "rdt_connect/src/locales"
    locale_files = sorted(locale_dir.glob("*.json"))
    assert len(locale_files) == 26

    for locale_path in locale_files:
        data = json.loads(locale_path.read_text(encoding="utf-8"))
        bucket = data if "updater.checkFailed" in data else data.get("messages", {})
        message = bucket.get("updater.checkFailed")
        assert isinstance(message, str)
        assert "{ERROR}" in message
        assert "updater.packageUnsupported" not in bucket
