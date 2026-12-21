# Published updater qualification status

**Status date:** 2026-12-20

## Overall status

The updater implementation and source-level qualification contracts are in place,
but the four-platform native qualification has **not yet been executed**.
Do not describe the Windows or Linux native updater qualification as passed until
the manual GitHub Actions workflow has completed successfully and its evidence
has been reviewed.

The existing public Dev.12 releases are the target. This work does not require
rebuilding or replacing those release installers.

## Platform matrix

| Platform | Existing public target | Qualification implemented | Native qualification status |
|---|---|---|---|
| Windows ARM64 | `0.2.0-dev.12.2A08` | Install public Dev.11 ARM64, use the installed app's updater controls, wait for updater replacement, relaunch, verify version and marker | Not run |
| Windows x64 | `0.2.0-dev.12.3A04` | Install public Dev.11 x64, use the installed app's updater controls, wait for updater replacement, relaunch, verify version and marker | Not run |
| Linux x64 | `0.2.0-dev.12.5L002` AppImage | Check live feed, release asset identity, SHA-256 sidecars, Tauri signature, ELF architecture, and native AppImage launch | Not run |
| Linux ARM64 SBSA | `0.2.0-dev.12.4L002` AppImage | Check live feed, release asset identity, SHA-256 sidecars, Tauri signature, ELF architecture, and native AppImage launch | Not run |

## Linux upgrade limitation

The public Dev.11 Linux releases available for this project are Debian packages.
There is no older public Linux AppImage baseline in the release history used for
this qualification.

The generic Linux updater must remain restricted to AppImage bundles. Debian,
RPM, unknown, and unidentifiable package types must fail closed. Consequently,
the available public artifacts support validation of the Dev.12 AppImage updater
path, but do not support a genuine public Dev.11-to-Dev.12 AppImage installation
test. Do not describe a Debian-to-AppImage transition as qualified.

## Implemented qualification assets

- `.github/workflows/qualify-published-windows-updates.yml`
  - Manual-only workflow.
  - Windows ARM64 and x64 public-baseline update jobs.
  - Linux x64 and ARM64 SBSA AppImage qualification jobs.
  - Uploads per-platform qualification evidence.
- `rdt_connect/scripts/qualify-windows-published-updater.ps1`
  - Uses the existing public Windows Dev.11 installer.
  - Drives the installed application's update-check and install controls.
  - Waits for the updater to exit and replace the installed executable.
  - Relaunches the application and checks the Dev.12 version and marker.
- `rdt_connect/scripts/qualify-linux-published-appimage.sh`
  - Validates the live architecture-specific feed and tagged release asset.
  - Checks the public AppImage and signature SHA-256 sidecars.
  - Decodes and verifies the Tauri Minisign signature.
  - Checks ELF architecture and launches the AppImage under Xvfb.

## Local verification

On 2026-12-20, the source-level updater, platform routing, asset naming,
checksum, and published-updater contract suite completed with:

**48 passed in 0.67 seconds.**

The Linux qualification shell script also passed `bash -n`, and
`git diff --check` passed.

These are local contract and syntax checks. They do not replace executing
the four native runner jobs.

## Release and repository safeguards

- Existing public Dev.12 release assets, tags, and feeds must remain unchanged.
- No new installer build or public release is required for this qualification.
- Linux package updater protections must not be weakened.
- The qualification workflow is `workflow_dispatch` only.
- The workflow has not been dispatched as of this status date.
- No commit, push, merge, or PR creation is implied by this documentation.
