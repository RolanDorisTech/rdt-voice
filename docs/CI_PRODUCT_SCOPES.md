# CI and release product boundaries

This repository contains two independent products. Their build and release
workflows must stay separate.

## RDT Voice

RDT Voice is a static browser application published from `site/` through
GitHub Pages.

- Users receive a website update by refreshing the page after deployment.
- There is no RDT Voice desktop updater, installer, or Windows executable.
- The `RDT Voice GitHub Pages` workflow validates website-source changes.
- Production Pages build and deployment run from `main` (or by manual
  dispatch); pull requests validate but do not deploy.

Website workflow paths are `site/**`, root `scripts/**`, and the Pages
workflow itself.

## RDT Connect

RDT Connect is a separate Tauri desktop application under `rdt_connect/`.
It embeds RDT Voice resources but has its own native application lifecycle.

- Windows x64 and ARM64 compile checks validate the RDT Connect desktop app.
- Native backend qualification validates the native Connect/backend code.
- The published Windows updater and Linux AppImage qualification workflow
  belongs to RDT Connect only and is manually dispatched.
- These checks are relevant when a change modifies `rdt_connect/**` or
  shared native backend code under `backend/**`.

A website-only RDT Voice change must not start RDT Connect desktop builds or
published-updater qualification. Conversely, changes to Connect's source
must retain the relevant native compatibility checks.

## Regression protection

`.github/scripts/test-actions-lock-workflow-contract.py` verifies that:
- RDT Voice Pages triggers are restricted to website source paths.
- RDT Connect Windows compilation is restricted to Connect/backend paths.
- Published Connect updater qualification remains manually runnable and
  cannot become an automatic pull-request gate.
