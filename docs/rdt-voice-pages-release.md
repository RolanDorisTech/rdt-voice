# RDT Voice GitHub Pages release

## Single source of truth

The canonical local authoring directory remains:

`~/dev/rdt-voice/alpha_testing`

The tracked GitHub production source is:

`site/`

The local `rdt-github-dep` command synchronizes Alpha into `site/` using the repository-managed sync script. These are not independently maintained website copies.

The duplicate application bundle at the repository root is retired. Unique root assets used by repository documentation remain outside the Pages artifact.

## Release procedure

1. Finish the canonical local Alpha change.
2. Run `rdt-github-dep`.
3. Review the proposed `site/` changes and pull request.
4. Wait for GitHub Actions validation to pass.
5. Merge the reviewed pull request.
6. GitHub Actions deploys only `site/`.

The sync script validates locale JSON, JavaScript syntax, CSP hashes, COI registration parity, and source/destination hashes. It stops on unexpected destination-only files and never silently deletes them.

Pull requests validate but do not deploy. Deployment runs from `main` after merge, or through manual dispatch from `main`.

Dependabot checks GitHub Actions dependencies weekly.

## First-time Pages configuration

Before merging the migration PR, set:

Repository Settings → Pages → Build and deployment → Source → GitHub Actions.

Do not merge while Pages still uses legacy branch-root publishing.

## Naming

`alpha_testing/` remains the local authoring path for compatibility with local preview and RDT Connect workflows. Its GitHub production counterpart is `site/`.
