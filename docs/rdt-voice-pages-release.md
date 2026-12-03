# RDT Voice GitHub Pages release

## Single source of truth

The canonical local authoring directory remains:

`~/dev/rdt-voice/alpha_testing`

The tracked GitHub production source is:

`site/`

The local `rdt-github-dep` command creates an isolated review worktree and invokes `scripts/sync-rdt-voice-site.sh` to synchronize Alpha into `site/`. It stages `site/` only and offers a reviewed PR; it never auto-merges or deploys. These are not independently maintained website copies.

The duplicate application bundle at the repository root is retired. Unique root assets used by repository documentation remain outside the Pages artifact.

## Release procedure

1. Finish the canonical local Alpha change.
2. Run `rdt-github-dep`.
3. Review the proposed `site/` changes and pull request.
4. Wait for GitHub Actions validation to pass.
5. Merge the reviewed pull request.
6. GitHub Actions deploys only `site/`.

The sync script validates locale JSON, JavaScript syntax, CSP hashes, COI registration parity, and source/destination hashes. It stops on unexpected destination-only files and never silently deletes them.

Pull requests validate but do not deploy. Deployment runs from `main` after merge, or through manual dispatch selected on `main`. The deploy job alone receives `pages: write` and `id-token: write`, and uploads `site/` only.

Dependabot checks GitHub Actions dependencies weekly.

## Pages configuration and deployment safety

The repository Pages API was verified on 2026-12-03 as `build_type=workflow`. Recheck Repository Settings → Pages → Build and deployment → Source before merge and confirm **GitHub Actions**. Do not merge if it has reverted to legacy branch-root publishing.

## Naming

`alpha_testing/` remains the local authoring path for compatibility with local preview and RDT Connect workflows. Its GitHub production counterpart is `site/`.
