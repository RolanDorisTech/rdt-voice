# Product Versions, Tags, Downloads, and Releases

RDT Voice and RDT Connect are related products in one repository, but they
are independent release streams. A release of one product does not require
a version bump or release of the other.

## RDT Voice — Build R99 (2026-12-06)

- Product version: `0.2.0-dev.13`. Browser build: **Build R99**.
- Canonical Alpha HTML source identity: `dev13-alpha-r99-v66-arm32-tiny-final-cache-diagnostics-20261221-014424-cbb1e5296d`.
- Model-download worker revision: `2026-12-21-v64-r99-local-origin-download-guard` (remote Hugging Face download-origin guard; isolated remote decoder diagnostic probe skipped on untrusted origins).
- Canonical Alpha `index.html` SHA-256: `f924cfdaa2606f9e6a2d9839124307e127fb64b704c596a55755dcb9b3270e88`.
- Intended GitHub tag: `rdt-voice-v0.2.0-dev.13`. This is a development prerelease, not a stable release.
- RDT Voice and RDT Connect remain independent release streams. This release does not update or qualify the RDT Connect desktop application.

### EasyWhisper and model selection

- Model guidance is localized at render time after asynchronous locale loading, preventing English descriptions from being cached before translations are ready.
- Tiny's punctuation limitation is presented as a separate orange warning in the Tiny model pill and Settings. The V71 update removes the duplicate warning from the explanatory text above the Easy Setup model list.
- Model-loading status remains distinct from the model's guidance and limitations.

### Settings, privacy and data controls

- Expanded Settings localization and clearer descriptions for local and browser-based transcription options.
- Clarified local idle reset, manual Delete All, optional model/cache deletion, browser cache boundaries and the distinction between local browser data and server archives.
- Added the translated, in-app 18+ confirmation for showing uncensored words and clarified the Hush privacy reminder.
- Browser storage descriptions distinguish measured recording/cache rows from the estimated remainder; selected server archives remain separate from browser totals.
- Local idle reset removes RDT Voice-owned browser data within its documented scope. Model/cache removal remains opt-in. Browser-wide website-file cache, application files, external backups and server archives are retained.

### Recording retention

- Recording retention removes eligible recordings and saved History/transcripts associated with the applicable browser tab under the same selected retention period.
- Newer and undated History entries are preserved. Storage read/write or deletion failures are surfaced rather than reported as successful cleanup.
- This browser retention behavior does not remove remote/shared server archives. Hush does not run this cleanup.

### Interface and accessibility

- Settings descriptions, checkbox labels, backend choices and folder guidance are selectable.
- Privacy shortcut scrolling, section heading accents and Desktop RAM focus glow were aligned with the surrounding Settings design.
- The Colorful waveform animation is triggered when its Settings control enters the visible scroll area.
- Successful server/model readiness animation waits until the home view is visible and blocking dialogs have closed.
- Footer separator lines are CSS decorations so translated tagline lengths do not remove them.
- Privacy, retention and deletion explanations include concise TL;DR summaries.

### Localization and verification

- The production bundle contains 26 locale dictionaries and 26 matching pattern arrays, with 1,532 dictionary keys per locale.
- V71 changes no locale entries. Locale JSON, key parity, JavaScript syntax and CSP hashes were checked against the synchronized production source.
- The Pages validator checks the 26 locale dictionaries for matching key counts rather than assuming a historical fixed count.
- The canonical Alpha source was synchronized to `site/` using `scripts/sync-rdt-voice-site.sh`; its deployable-file SHA-256 inventory matched exactly.
- The GitHub Pages workflow's source validator, COI controller contract, Safari worker-runtime import regression and Pages artifact-job contract are run as part of release validation.

### Scope and limitations

- This is a browser application release. No native RDT Voice or RDT Connect application build was produced.
- The owner-side verification described for this release is from the macOS/Safari workflow. This release does not claim Windows or Linux runtime qualification, universal browser compatibility, or measured transcription performance gains.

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
