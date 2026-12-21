import tempfile
import subprocess
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (
    ROOT / ".github/workflows/qualify-published-windows-updates.yml"
).read_text(encoding="utf-8")
SCRIPT = (
    ROOT / "rdt_connect/scripts/qualify-linux-published-appimage.sh"
).read_text(encoding="utf-8")
RUNTIME = (ROOT / "rdt_connect/src/main.ts").read_text(encoding="utf-8")


def test_single_manual_workflow_covers_both_native_linux_architectures():
    assert "workflow_dispatch:" in WORKFLOW
    assert "published-windows-update:" in WORKFLOW
    assert "published-linux-appimage:" in WORKFLOW
    assert "architecture: x86_64" in WORKFLOW
    assert "runner: ubuntu-24.04" in WORKFLOW
    assert "architecture: aarch64" in WORKFLOW
    assert "runner: ubuntu-24.04-arm" in WORKFLOW
    assert "qualify-linux-published-appimage.sh" in WORKFLOW
    assert "actions/upload-artifact@" in WORKFLOW


def test_linux_qualifier_targets_both_existing_dev12_appimages_only():
    for value in (
        "0.2.0-dev.12.5L002",
        "5L002",
        "rdt-connect-v0.2.0-dev.12-5l002",
        "RDT.Connect_0.2.0-dev.12.5L002_amd64.AppImage",
        "0.2.0-dev.12.4L002",
        "4L002",
        "rdt-connect-v0.2.0-dev.12-4l002",
        "RDT.Connect_0.2.0-dev.12.4L002_aarch64.AppImage",
    ):
        assert value in SCRIPT


def test_linux_qualifier_checks_live_feed_platform_version_and_exact_asset_url():
    assert "updates/dev/linux/$FEED_ARCH/latest.json" in SCRIPT
    assert 'PLATFORM_KEY="linux-$TARGET_ARCH"' in SCRIPT
    assert "FEED_VERSION" in SCRIPT
    assert "FEED_ASSET_URL" in SCRIPT
    assert "asset_url_for" in SCRIPT
    assert "feed version mismatch" in SCRIPT.lower()
    assert "Live feed URL does not equal the exact asset URL" in SCRIPT


def test_linux_qualifier_verifies_both_checksum_sidecars_and_tauri_signature_parity():
    assert 'download_release_asset "$ASSET_NAME.sig"' in SCRIPT
    assert 'download_release_asset "$ASSET_NAME.sha256"' in SCRIPT
    assert 'download_release_asset "$ASSET_NAME.sig.sha256"' in SCRIPT
    assert "verify_sha256_sidecar" in SCRIPT
    assert "SIGNATURE_SIDECAR_MATCH=true" in SCRIPT
    assert "base64 --decode" in SCRIPT


def test_linux_qualifier_runs_on_native_elf_architecture_and_checks_appimage_context():
    assert 'HOST_ARCH="$(uname -m)"' in SCRIPT
    assert 'readelf -h "$APPIMAGE"' in SCRIPT
    assert "xvfb-run -a" in SCRIPT
    assert 'APPIMAGE_EXTRACT_AND_RUN=1' in SCRIPT
    assert 'APPIMAGE=$APPIMAGE' in SCRIPT
    assert "APPIMAGE_ENV_OBSERVED=true" in SCRIPT


def test_linux_qualifier_does_not_claim_an_unavailable_old_to_new_transition():
    assert "NOT_AVAILABLE_NO_PUBLIC_DEV11_APPIMAGE_BASELINE" in SCRIPT
    assert "no Dev.11 AppImage baseline is published" in SCRIPT
    assert "PASS_LIVE_FEED_AND_APPIMAGE_RUNTIME" in SCRIPT
    assert 'bundleType === "appimage"' in RUNTIME
    assert 'getBundleType()' in RUNTIME
    assert 'Automatic updates are not supported for this Linux package.' in RUNTIME


def test_linux_signature_is_decoded_in_both_tauri_encoding_layers_and_verified():
    assert 'base64 --decode > "$TMP_ROOT/feed-signature.bin"' in SCRIPT
    assert 'base64 --decode "$SIGNATURE_FILE" > "$TMP_ROOT/updater-signature.txt"' in SCRIPT
    assert 'cmp -s "$TMP_ROOT/updater-signature.txt" "$TMP_ROOT/feed-signature.bin"' in SCRIPT
    assert ".plugins.updater.pubkey" in SCRIPT
    assert 'base64 --decode > "$TMP_ROOT/updater.pub"' in SCRIPT
    assert 'minisign -V -m "$APPIMAGE" -x "$TMP_ROOT/updater-signature.txt" -p "$TMP_ROOT/updater.pub"' in SCRIPT


def test_linux_signature_asset_is_decoded_before_feed_parity_comparison():
    asset_decode = SCRIPT.index(
        'base64 --decode "$SIGNATURE_FILE" > "$TMP_ROOT/updater-signature.txt"'
    )
    parity_compare = SCRIPT.index(
        'cmp -s "$TMP_ROOT/updater-signature.txt" "$TMP_ROOT/feed-signature.bin"'
    )
    minisign_verify = SCRIPT.index(
        'minisign -V -m "$APPIMAGE" -x "$TMP_ROOT/updater-signature.txt"'
    )
    assert asset_decode < parity_compare < minisign_verify
    assert 'cmp -s "$SIGNATURE_FILE" "$TMP_ROOT/feed-signature.bin"' not in SCRIPT
    assert 'FAILURE="The published Tauri .sig asset is not valid base64 Minisign text."' in SCRIPT
    assert "decoded public .sig document does not match" in SCRIPT


def test_linux_failure_evidence_has_json_null_exit_and_cleanup_failure_state():
    assert 'APPIMAGE_LAUNCH_EXIT="null"' in SCRIPT
    assert '--argjson launch_exit "$APPIMAGE_LAUNCH_EXIT"' in SCRIPT
    assert 'OUTCOME="FAIL_CLEANUP"' in SCRIPT


def _run_actual_linux_sidecar_verifier(payload, sidecar, expected_name):
    start = SCRIPT.index("verify_sha256_sidecar() {")
    end = SCRIPT.index("\n}", start) + 2
    function = SCRIPT[start:end]

    # macOS does not ship sha256sum; provide an equivalent test shim.
    command = (
        'sha256sum() { shasum -a 256 "$1"; }\n'
        + function
        + '\nverify_sha256_sidecar "$1" "$2" "$3"'
    )
    return subprocess.run(
        [
            "bash", "-c", command, "bash",
            str(payload), str(sidecar), expected_name,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def test_linux_checksum_sidecar_verifier_accepts_observed_tauri_build_path_and_nbsp():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        payload = root / "RDT.Connect_0.2.0-dev.12.4L002_aarch64.AppImage"
        payload.write_bytes(b"verified-published-payload")
        digest = hashlib.sha256(payload.read_bytes()).hexdigest()
        original = "RDT Connect_0.2.0-dev.12.4L002_aarch64.AppImage"
        sidecar = root / "payload.sha256"
        sidecar.write_text(
            f"{digest}\u00a0 rdt_connect/src-tauri/target/release/bundle/appimage/{original}\n",
            encoding="utf-8",
        )

        result = _run_actual_linux_sidecar_verifier(payload, sidecar, payload.name)
        assert result.returncode == 0, result.stderr


def test_linux_checksum_sidecar_verifier_rejects_changed_payload_digest():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        payload = root / "RDT.Connect_0.2.0-dev.12.5L002_amd64.AppImage"
        payload.write_bytes(b"original-payload")
        digest = hashlib.sha256(payload.read_bytes()).hexdigest()
        original = "RDT Connect_0.2.0-dev.12.5L002_amd64.AppImage"
        sidecar = root / "payload.sha256"
        sidecar.write_text(f"{digest}  {original}\n", encoding="utf-8")
        payload.write_bytes(b"tampered-payload")

        result = _run_actual_linux_sidecar_verifier(payload, sidecar, payload.name)
        assert result.returncode != 0


def test_linux_checksum_sidecar_verifier_rejects_unexpected_producer_path():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        payload = root / "RDT.Connect_0.2.0-dev.12.4L002_aarch64.AppImage"
        payload.write_bytes(b"payload")
        digest = hashlib.sha256(payload.read_bytes()).hexdigest()
        sidecar = root / "payload.sha256"
        sidecar.write_text(
            f"{digest}  /tmp/untrusted/{payload.name}\n",
            encoding="utf-8",
        )

        result = _run_actual_linux_sidecar_verifier(payload, sidecar, payload.name)
        assert result.returncode != 0


def test_linux_checksum_sidecar_verifier_rejects_multiple_records():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        payload = root / "RDT.Connect_0.2.0-dev.12.4L002_aarch64.AppImage"
        payload.write_bytes(b"payload")
        digest = hashlib.sha256(payload.read_bytes()).hexdigest()
        sidecar = root / "payload.sha256"
        sidecar.write_text(
            f"{digest}  RDT Connect_0.2.0-dev.12.4L002_aarch64.AppImage\n"
            f"{digest}  unexpected.AppImage\n",
            encoding="utf-8",
        )

        result = _run_actual_linux_sidecar_verifier(payload, sidecar, payload.name)
        assert result.returncode != 0
