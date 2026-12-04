#!/usr/bin/env bash
set -euo pipefail

REPO="$HOME/Projects/rdt-voice-release"
SOURCE="$HOME/dev/rdt-voice/alpha_testing"
GH_BIN="$(command -v gh || true)"

[[ -d "$REPO" && -d "$SOURCE" && -n "$GH_BIN" ]] || {
  echo "STOP: release checkout, canonical Alpha, or GitHub CLI missing."
  exit 2
}
[[ "$(git -C "$REPO" remote get-url origin)" == *"RolanDorisTech/rdt-voice"* ]] || {
  echo "STOP: unexpected release checkout origin."
  exit 2
}
"$GH_BIN" auth status --hostname github.com >/dev/null

STAMP="$(date -u '+%Y%m%dT%H%M%SZ')"
BRANCH="rdt-voice-site-sync-$STAMP"
BASE="$HOME/.cache/rdt-voice-site-sync"
WT="$BASE/$BRANCH"
mkdir -p "$BASE"
[[ ! -e "$WT" ]] || { echo "STOP: worktree already exists: $WT"; exit 2; }

git -C "$REPO" fetch origin main
git -C "$REPO" worktree add -b "$BRANCH" "$WT" origin/main

SYNC="$WT/scripts/sync-rdt-voice-site.sh"
[[ -x "$SYNC" ]] || {
  echo "STOP: merge the Pages migration first; origin/main does not yet contain the site sync script."
  echo "Review worktree retained: $WT"
  exit 2
}

bash "$SYNC" "$SOURCE" "$WT/site"
git -C "$WT" add -- site
git -C "$WT" diff --cached --check

EXTRA="$(git -C "$WT" diff --cached --name-only | grep -v '^site/' || true)"
[[ -z "$EXTRA" ]] || {
  echo "STOP: unexpected staged files:"
  printf '%s\n' "$EXTRA"
  exit 2
}

if git -C "$WT" diff --cached --quiet; then
  echo "PASS: GitHub site already matches canonical Alpha; no PR required."
  exit 0
fi

echo "========== PROPOSED SITE-ONLY UPDATE =========="
git -C "$WT" status --short
git -C "$WT" diff --cached --stat
printf 'Commit, push, and open a site-only PR? [y/N] '
read -r ANSWER
[[ "$ANSWER" == [Yy]* ]] || {
  echo "Cancelled. No commit or push. Review worktree: $WT"
  exit 0
}

git -C "$WT" commit -m "chore(site): synchronize canonical RDT Voice Alpha"
git -C "$WT" push -u origin "$BRANCH"
"$GH_BIN" pr create \
  --repo RolanDorisTech/rdt-voice \
  --base main \
  --head "$BRANCH" \
  --title "Sync canonical RDT Voice site from Alpha" \
  --body "Synchronizes canonical local Alpha into site/ only. The repository-managed sync validates locales, JavaScript, CSP hashes, COI handshake parity, metadata exclusions and SHA-256 parity. Unexpected destination-only files stop the sync. No merge or deployment is performed by this helper."
echo "PR opened. No merge or deployment performed."
echo "Review worktree retained: $WT"
