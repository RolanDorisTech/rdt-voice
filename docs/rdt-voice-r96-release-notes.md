# RDT Voice R96 — Release Notes

- **Date:** December 3, 2026
- **Browser build:** Build r96
- **Product version:** `0.2.0-dev.12`
- **Source identity:** `dev12-alpha-r96-parallel-save-mic-timing-20261203`
- **Worker identity:** `2026-12-03-v41-r92-run-history` (unchanged since R92, as recorded by the maintainer)

## Release scope

R96 includes the browser cross-origin-isolation controller repair, the EasyWhisper runtime and recovery-save work, and microphone/save timing instrumentation. These notes distinguish verified behavior from remaining device and test coverage.

The canonical authoring source is the maintainer's local `alpha_testing/` directory. The repository tracks its production copy under `site/`, synchronized with `scripts/sync-rdt-voice-site.sh`. GitHub Pages publishes `site/` only.

The Pages migration was merged in PR #84. The controller repair was merged in PR #88 at `85cf64e`.

## Cross-origin isolation and service-worker control

The original live-browser defect was that the exact-scope RDT Voice service worker had activated without controlling the page. The document consequently lacked the required COOP/COEP response headers, `crossOriginIsolated` was false, and `SharedArrayBuffer` was unavailable.

The repair uses a versioned service-worker claim-and-acknowledgement handshake. The page waits for acknowledgement and for the exact expected worker to become its controller before performing its one-time reload. The service worker claims clients and applies the required same-origin response headers. The default COEP policy is `credentialless`; the explicit `require-corp` query mode remains supported.

The repair was merged in PR #88. Its focused Node contract test passed. A separate live browser check after deployment reported:

- `crossOriginIsolated: true`.
- `SharedArrayBuffer` available.
- Exactly one matching registration for the expected scope.
- The document controller matched the RDT Voice `rdt-coi-sw.js` script.
- The controller was activated.
- The page returned HTTP 200.
- COOP was `same-origin`.
- COEP was `credentialless`.

This live verification was performed in Chrome 158 on macOS. It is evidence for that tested environment, not a claim of validation on every browser or device.

## Locale and source validation

The validated source contains 65 files, 26 locale dictionaries and 26 corresponding `.patterns.json` files. Each locale dictionary contains 1,358 keys.

The validation included locale-file presence and parity checks, JavaScript syntax checks, inline/external COI registration parity, and the six corresponding inline CSP hashes.

## EasyWhisper runtime and WebGPU smoke test

A real voice sample recorded by the maintainer directly in RDT Voice was transcribed successfully.

Observed test details:

- Model: `onnx-community/whisper-large-v3-turbo`.
- Model revision: `360ebcde2559d60bb474678be3c1de9ef347d01a`.
- Transformers runtime: `3.7.1`.
- ONNX Runtime Web: `1.22.0-dev.20250409-89f8206ba4`.
- Requested and effective model device: `webgpu`.
- WebGPU adapter selected with high-performance preference; `shaderF16` was available.
- WASM SIMD was available and six WASM threads were configured using cross-origin-isolated shared memory.
- Recorded voice sample duration: 10.895 seconds.
- Inference operation status: `succeeded`.
- Reported inference elapsed time: 13,570 ms.
- The operation reported no last failure and no worker failure.

The earlier standalone decoder-only diagnostic used the WASM/CPU path. That diagnostic must not be confused with the later end-to-end model operation: the successful model load and voice transcription both reported WebGPU as the effective device.

This smoke test proves a successful WebGPU inference operation in the tested environment. It is not a comparative performance benchmark, a GPU-vs-CPU speed ranking, or an independent review of transcript accuracy. The diagnostic did not include audio or transcript text.

## Recovery-save behavior and boundaries

The parallel recovery-save path is eligible only when all of these conditions are met:

- EasyWhisper is selected.
- Hush mode is not active.
- The clip is shorter than eight seconds.
- The database is already ready.
- There is no capture error.

For eligible clips, saving can begin asynchronously alongside transcription. Other cases retain save-before-transcribe behavior.

There is a short interval before the IndexedDB transaction commits. This design is not a zero-loss guarantee.

The 10.895-second voice sample described above exceeds the eight-second eligibility limit. It therefore does not demonstrate the short-clip parallel-save branch.

The current evidence does not establish IndexedDB commit/failure behavior or cross-origin-isolation behavior on iPhone. Those remain unverified.

## Microphone and save timing instrumentation

The smoke-test diagnostic recorded:

- `gumMs`: 191.
- `recStartMs`: 6204.
- `saveMs`: 11.

These are instrumentation values from that run. They do not, by themselves, establish a microphone-start or overall recording-speed improvement.

## Diagnostic scope and exclusions

The browser/runtime evidence above applies to the tested Chrome 158/macOS setup. It must not be generalized to all browsers, mobile devices, models, or hardware.

A separate `GET https://127.0.0.1:8888/health` connection-refused message was from a local backend health probe. It was unrelated to the hosted Pages/WebGPU inference operation and did not indicate a URL, HTTP, DNS, or CORS failure in that browser transcription test.

The smoke test used only the maintainer's own voice recorded directly in RDT Voice. No LibriSpeech, Common Voice, third-party recordings, or scraped speech datasets were used.

## Remaining verification

The following are not claimed as complete by these release notes:

- iPhone COI and IndexedDB transaction behavior.
- The under-eight-second parallel-save branch in a real short-clip run.
- Independent transcript-quality review.
- Comparative WebGPU versus CPU performance.
- Qualification across other browsers, devices, models, or physical GPUs.
