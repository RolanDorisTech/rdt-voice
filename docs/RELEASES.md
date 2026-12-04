# Product Versions, Tags, Downloads, and Releases

RDT Voice and RDT Connect are related products in one repository, but they
are independent release streams. A release of one product does not require
a version bump or release of the other.

## RDT Voice — Build r98 candidate (2026-12-04)
- Candidate browser build identity: `dev12-alpha-r98-safari-dynamic-import-20261204`; `RDT_BUILD` is `Build r98`.
- Product version remains `v0.2.0-dev.12`. R98 is a browser build identifier, not a SemVer change.
- EasyWhisper now loads the existing Transformers.js 3.7.1 runtime through one awaited dynamic import in `worker.js`, replacing the static cross-origin module import. The pinned ONNX Runtime Web URL, model selection, cache settings, GPU path, and WASM thread configuration are unchanged.
- Worker diagnostic identity: `2026-12-04-v42-r98-safari-dynamic-import`.
- All three application/benchmark worker entry points use the versioned URL `worker.js?v=2026-12-04-v42-r98-safari-dynamic-import` so the updated worker asset is requested after deployment rather than reusing the old unversioned worker URL.
- GitHub Pages validation now runs `scripts/test-safari-worker-runtime-import.cjs`, which prevents the static Transformers.js import from returning and checks the pinned runtime and existing execution configuration.
- Local source validation, COI controller contract, Safari worker import regression, and worker module syntax checks pass. Production Safari 27.2 cold-start, warm-start, inference, and timing verification remains pending deployment.

## RDT Voice — Build r97 (2026-12-03)

- Browser build identity: `dev12-alpha-r97-parallel-save-mic-timing-20261203`; `RDT_BUILD` is `Build r97`.
- Product version remains `v0.2.0-dev.12`. R97 is a browser build identifier, not a SemVer change.
- The COI registration flow now waits for the activated matching service worker, a versioned claim acknowledgement, and confirmation that the worker controls the page before its guarded reload. The opt-out path lets its asynchronous registration lookup/unregister operation own completion.
- Easy Setup now avoids interrupting a session that already has a working backend and closes its automatic first-run prompt when a backend becomes ready, while preserving explicit manual interaction.
- GitHub Pages production source is `site/`, synchronized from canonical local Alpha. Pull requests validate; the main-branch Pages workflow deploys only `site/`.
- Source validation covers 26 locale dictionaries and 26 pattern arrays, model-manifest JSON, JavaScript syntax, six inline-script CSP hashes, COI registration/worker handshake parity, excluded metadata, and Alpha/site SHA-256 parity.
- These source checks do not claim live `crossOriginIsolated`, SharedArrayBuffer, ONNX multithreading, mobile inference, or every browser/device combination has passed runtime qualification.

## RDT Voice — Build R76 (2026-10-28)

- Corrected the public browser build identifier from `Build r75` to `Build R76`.
- The product version remains `v0.2.0-dev.11`; R76 is a build-label correction, not a new product-version release or Git tag.

## Canonical tag names

Use lowercase product-prefixed tags with a full Semantic Version:

- RDT Voice: `rdt-voice-vMAJOR.MINOR.PATCH`
- RDT Connect: `rdt-connect-vMAJOR.MINOR.PATCH`

Prereleases append a SemVer prerelease identifier, for example:

- `rdt-voice-v0.2.0-dev.10`
- `rdt-connect-v0.2.0-dev.10`
- `rdt-connect-v0.2.0-rc.1`

Advance each product's version independently. Internal build identifiers
such as `0D42` belong in the release title and notes, not in the tag.

Never reuse or move an already-published version tag. Preserve historical
legacy tags and asset URLs; use the canonical convention for new releases.

## RDT Connect macOS asset convention

For Apple Silicon, use:

`RDT_Connect_VERSION_aarch64.dmg`

Replace `VERSION` with the exact version from `rdt_connect/package.json`.
Keep the same version in the tag, release title, app metadata, and DMG name.
Additional platforms must use distinct, explicit asset names.

## Product-aware downloads

Do not use GitHub's repository-wide `releases/latest/download/...` shortcut
for product-specific downloads. The repository contains two release streams.

The official RDT Voice site must resolve Connect downloads by selecting a
published release with the `rdt-connect-v` tag prefix and a valid, uploaded
asset matching the expected Connect filename. Validate the asset's name,
size, and SHA-256 digest. Skip empty releases and never redirect to release
notes as though they were a file download.

The permanent Connect download entry point belongs to the official website.
Its resolver—not a versioned asset URL hard-coded into the README—must
discover the eligible release. Development and stable download policies
must be explicit rather than determined accidentally by another product's
release date.

## Release checklist

1. Build and test the app from the source revision to be released.
2. Confirm `package.json`, `package-lock.json`, app metadata, and the DMG
   agree on the version.
3. Confirm the product-prefixed tag does not already exist.
4. Run the guarded publishing script from a clean, current `main` checkout.
5. Verify the uploaded asset name, byte size, SHA-256 digest, and direct URL.
6. Publish only after verification; retain the release's product-specific tag.
7. Select the previous release for the same product when generating notes.
8. Do not advertise automatic updating unless signed updater artifacts and
   the product-specific feed have passed end-to-end testing.

The release script creates a draft first, verifies the uploaded asset against
the local file, and asks before publishing the prerelease.
