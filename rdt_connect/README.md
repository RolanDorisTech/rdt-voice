# RDT Connect

RDT Connect is an optional desktop companion for [RDT Voice](https://rolandoristech.github.io/rdt-voice/). Choose a Whisper model, manage your local server, and open RDT Voice in your browser. Connect is not required for browser-only use.

## RDT Connect Downloads

| Platform | Installer | Version | Build | File size |
| --- | --- | --- | --- | --- |
| macOS (Apple Silicon) | [Download DMG](https://github.com/RolanDorisTech/rdt-voice/releases/download/rdt-connect-v0.2.0-dev.13-1d55/RDT_Connect_0.2.0-dev.13.1D55_aarch64.dmg) · [Release](https://github.com/RolanDorisTech/rdt-voice/releases/tag/rdt-connect-v0.2.0-dev.13-1d55) · [Release notes](../docs/releases/0.2.0-dev.13.1D55.md) · SHA-256: `38af731f01591b6255a8019870fc49ca572729821874d1256c374b593bc87ee1` | 0.2.0-dev.13.1D55 | 1D55 | 229.0 MB (229,027,328 bytes) |
| Windows (ARM64) | [**Download (.exe)**](https://github.com/RolanDorisTech/rdt-voice/releases/download/connect-v0.2.0-dev.11-2a07/RDT.Connect_0.2.0-dev.11.2A07_arm64-setup.exe) | `0.2.0-dev.11.2A07` | `2A07` | 101979239 bytes |
| Windows (x64) | [**Download (.exe)**](https://github.com/RolanDorisTech/rdt-voice/releases/download/connect-v0.2.0-dev.11-3a03/RDT.Connect_0.2.0-dev.11.3A03_x64-setup.exe) | `0.2.0-dev.11.3A03` | `3A03` | 137365296 bytes |

**Languages:** RDT Connect includes translations for 26 languages. We’ve made our best effort to make the application accessible and easy to use across them. We’ll continue refining clarity and consistency, and some wording may vary between languages.

**SHA-256 (Build 1D47):** `7c762950ca8641e1ffd0c1efbf08677fc14cf405acf88d3317f165ba64d38018`

**Platform notes**

- **macOS Apple Silicon:** The published DMG is ad-hoc signed and not notarized by Apple; macOS may show a first-launch security prompt.
- **Windows ARM64:** Build 2A07 is published. CI packaging and signing checks passed; independent physical-device installation and updater testing have not been completed.
- **Windows x64:** Build 3A03 is published. CI packaging checks passed. Manual UTM testing confirmed that RDT Connect opens, but the VM froze during HTTPS certificate setup, preventing further functional testing. In-app updater testing is planned in VMware.
- **Linux:** Qualification and release integration are handled separately. Linux downloads will be listed when the corresponding release assets are published and verified.

**Updater note:** The Windows Dev 11 updater feeds are published and point to Build 2A07 (ARM64) and Build 3A03 (x64). In-app updater installation and restart verification in VMware remains pending.

## Developer notes

- `src/` — desktop UI.
- `src-tauri/` — native app, permissions, and updater configuration.
- `scripts/build-macos-with-marker.sh` — macOS app and updater build.
- `scripts/build-custom-dmg.py` — custom installer packaging and verification.
- `scripts/test-build-versioning.cjs` — build-version checks.
- `updates/dev/` — development updater manifests. Platform-specific feed and signature compatibility is being verified separately; do not assume automatic updates are qualified on every platform.

Builds require macOS build tools, Node.js/npm, Rust/Cargo, and a compatible Python environment for the bundled backend. Signed release builds require the existing updater signing key through the protected local release setup.

Custom installer assets are local-only inputs at `~/rdt_connect/DMG_Build_Assets/`. Verify their checksums before packaging. Never commit or upload that asset folder, signing keys, tokens, or private configuration.

## Embedded RDT Voice web client and update cadence

RDT Connect includes a reviewed, offline-capable snapshot of the RDT Voice web
client under `vendor/rdt-voice-embedded-source/`. Its source commit, build
identity, file inventory, and provenance are recorded in
`vendor/rdt-voice-embedded-source.provenance.json`; the embedded-resource
manifest independently verifies every source-file SHA-256.

This embedded snapshot is intentionally versioned independently from the
standalone RDT Voice website. Publishing a newer RDT Voice Pages build does
not automatically replace the web client bundled inside RDT Connect. The
embedded copy is updated when a change is relevant to RDT Connect's embedded
experience and has been reviewed for compatibility.

Consequently, the embedded web-client build identity can be older than the
latest standalone RDT Voice build. That is an intentional dependency boundary,
not a claim that the standalone site or the RDT Connect application package is
out of date. When the embedded source is deliberately upgraded, update the
snapshot, provenance record, manifest fingerprints, transformation metadata,
and related validation tests together.
