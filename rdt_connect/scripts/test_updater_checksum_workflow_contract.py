from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_windows_arm64_and_x64_normalize_before_manifest_creation():
    for filename in (
        "windows-arm64-installer.yml",
        "windows-x64-installer.yml",
    ):
        source = (ROOT / ".github/workflows" / filename).read_text(
            encoding="utf-8"
        )
        assert source.count("normalize_updater_asset_names.py") == 1
        assert source.count("normalize_updater_checksum_sidecars.py") == 1
        assert (
            source.index("normalize_updater_asset_names.py")
            < source.index("Verify signed Windows updater artifacts")
        )
        assert (
            source.index("normalize_updater_checksum_sidecars.py")
            < source.index("release_artifact_manifest.py")
        )


def test_linux_appimage_name_and_sidecars_normalize_before_manifest():
    source = (
        ROOT / ".github/workflows/linux-native-qualification.yml"
    ).read_text(encoding="utf-8")

    assert source.count("normalize_updater_asset_names.py") == 1
    assert source.count("normalize_updater_checksum_sidecars.py") == 1
    assert (
        source.index("normalize_updater_asset_names.py")
        < source.index('base64 --decode "$APPIMAGE.sig"')
    )
    assert (
        source.index("normalize_updater_checksum_sidecars.py")
        < source.index("Create Linux release identity manifest")
    )


def test_checksum_normalizer_is_invoked_on_staged_linux_package():
    source = (
        ROOT / ".github/workflows/linux-native-qualification.yml"
    ).read_text(encoding="utf-8")
    copy_step = source.index(
        'cp "$DEB" "$APPIMAGE" "$APPIMAGE.sig" "$APPIMAGE.sha256"'
    )
    normalize_step = source.index("normalize_updater_checksum_sidecars.py")
    manifest_step = source.index("Create Linux release identity manifest")

    assert copy_step < normalize_step < manifest_step
    assert '"$RUNNER_TEMP/rdt-linux-qualification/package"' in (
        source[normalize_step:manifest_step]
    )

def test_linux_refreshes_appimage_path_after_basename_normalization():
    from pathlib import Path

    workflow = (
        Path(__file__).resolve().parents[2]
        / ".github/workflows/linux-native-qualification.yml"
    )
    content = workflow.read_text(encoding="utf-8")

    initial_discovery = (
        """APPIMAGE="$(find "$APPIMAGE_DIR" -maxdepth 1 -type f """
        """-name '*.AppImage' -print -quit)" """
    ).rstrip()
    normalizer = (
        'python3 rdt_connect/scripts/normalize_updater_asset_names.py '
        '"$APPIMAGE_DIR" --platform linux'
    )
    canonical_assignment = (
        """APPIMAGE="$(find "$APPIMAGE_DIR" -maxdepth 1 -type f """
        """-name 'RDT.Connect_*.AppImage' -print -quit)" """
    ).rstrip()

    initial_position = content.find(initial_discovery)
    normalizer_position = content.find(normalizer)

    assert initial_position >= 0, "Initial AppImage discovery command is missing."
    assert normalizer_position > initial_position, (
        "AppImage normalization must follow initial AppImage discovery."
    )

    def find_after(anchor, start, description):
        position = content.find(anchor, start)
        assert position >= 0, (
            f"Missing or incorrectly ordered workflow command: {description}"
        )
        return position

    cursor = normalizer_position + len(normalizer)

    canonical_position = find_after(
        canonical_assignment,
        cursor,
        "canonical APPIMAGE reassignment after basename normalization",
    )
    cursor = canonical_position + len(canonical_assignment)

    nonempty_position = find_after(
        'test -n "$APPIMAGE"',
        cursor,
        "nonempty check after canonical APPIMAGE reassignment",
    )
    cursor = nonempty_position + len('test -n "$APPIMAGE"')

    signature_exists_position = find_after(
        'test -s "$APPIMAGE.sig"',
        cursor,
        "signature existence check after canonical APPIMAGE reassignment",
    )
    cursor = signature_exists_position + len('test -s "$APPIMAGE.sig"')

    signature_verify_position = find_after(
        'minisign -V -m "$APPIMAGE" -x "$APPIMAGE.minisig" -p "$PUBLIC_KEY_FILE"',
        cursor,
        "Minisign verification using canonical APPIMAGE path",
    )
    cursor = signature_verify_position + len(
        'minisign -V -m "$APPIMAGE" -x "$APPIMAGE.minisig" -p "$PUBLIC_KEY_FILE"'
    )

    checksum_position = find_after(
        'sha256sum "$APPIMAGE" | tee "$APPIMAGE.sha256"',
        cursor,
        "AppImage SHA-256 generation after signature verification",
    )
    cursor = checksum_position + len(
        'sha256sum "$APPIMAGE" | tee "$APPIMAGE.sha256"'
    )

    staging_position = find_after(
        'cp "$DEB" "$APPIMAGE" "$APPIMAGE.sig" "$APPIMAGE.sha256" '
        '"$APPIMAGE.sig.sha256" "$RUNNER_TEMP/rdt-linux-qualification/package/"',
        cursor,
        "staging canonical AppImage and sidecars",
    )
    cursor = staging_position + 1

    sidecar_normalization_position = find_after(
        'python3 rdt_connect/scripts/normalize_updater_checksum_sidecars.py '
        '"$RUNNER_TEMP/rdt-linux-qualification/package"',
        cursor,
        "staged package sidecar normalization",
    )

    positions = [
        initial_position,
        normalizer_position,
        canonical_position,
        nonempty_position,
        signature_exists_position,
        signature_verify_position,
        checksum_position,
        staging_position,
        sidecar_normalization_position,
    ]
    assert positions == sorted(positions), (
        "AppImage discovery, rename, canonical path refresh, verification, "
        "hashing, and staging are not in the required order."
    )
