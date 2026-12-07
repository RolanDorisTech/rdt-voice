#!/usr/bin/env bash
set -euo pipefail

REPO="RolanDorisTech/rdt-voice"
ROOT="$(git rev-parse --show-toplevel)"
CONNECT="$ROOT/rdt_connect"
GH_BIN="$(command -v gh || true)"
GIT_BIN="$(command -v git || true)"
JQ_BIN="$(command -v jq || true)"

[[ -n "$GH_BIN" && -x "$GH_BIN" &&
   -n "$GIT_BIN" && -x "$GIT_BIN" &&
   -n "$JQ_BIN" && -x "$JQ_BIN" ]] || {
  echo "STOP: Git, GitHub CLI and jq are required."
  exit 1
}

[[ -d "$CONNECT" ]] || {
  echo "STOP: run this from the RDT Connect repository root."
  exit 1
}

[[ "$#" -eq 3 ]] || {
  echo "Usage: $0 /absolute/path/to/RDT_Connect_VERSION_aarch64.dmg /absolute/path/to/RDT.Connect.app.tar.gz /absolute/path/to/RDT.Connect.app.tar.gz.sig"
  exit 2
}

resolve_file() {
  local INPUT="$1"
  [[ -f "$INPUT" ]] || {
    echo "STOP: missing artifact: $INPUT" >&2
    return 1
  }
  (cd "$(dirname "$INPUT")" && printf '%s/%s\n' "$PWD" "$(basename "$INPUT")")
}

cd "$ROOT"

REMOTE_URL="$("$GIT_BIN" -C "$ROOT" remote get-url origin 2>/dev/null || true)"
[[ "$REMOTE_URL" == *"RolanDorisTech/rdt-voice"* ]] || {
  echo "STOP: unexpected or missing Git remote."
  exit 1
}

[[ "$("$GIT_BIN" -C "$ROOT" branch --show-current)" == "main" ]] || {
  echo "STOP: run this from the main branch."
  exit 1
}

[[ -z "$("$GIT_BIN" -C "$ROOT" status --porcelain --untracked-files=all)" ]] || {
  echo "STOP: working tree is not clean. No release was created."
  exit 1
}

printf '\n========== GITHUB AUTHENTICATION ==========\n'
"$GH_BIN" auth status

printf '\n========== VERIFY OFFICIAL MAIN ==========\n'
"$GIT_BIN" -C "$ROOT" fetch origin main
HEAD_SHA="$("$GIT_BIN" -C "$ROOT" rev-parse HEAD)"
REMOTE_SHA="$("$GIT_BIN" -C "$ROOT" rev-parse origin/main)"

[[ "$HEAD_SHA" == "$REMOTE_SHA" ]] || {
  echo "STOP: local main is not exactly origin/main."
  exit 1
}

VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$CONNECT/package.json")"
LOCK_VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$CONNECT/package-lock.json")"
BUILD_ID="$(tr -d '[:space:]' < "$CONNECT/scripts/build-id-sequence.txt")"

[[ "$VERSION" == "$LOCK_VERSION" ]] || {
  echo "STOP: package.json and package-lock.json versions differ."
  exit 1
}

[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$ ]] || {
  echo "STOP: product version is not valid SemVer."
  exit 1
}

[[ "$BUILD_ID" =~ ^1[A-KM-Z][0-9]{2}$ ]] || {
  echo "STOP: invalid macOS Apple Silicon build marker: $BUILD_ID"
  exit 1
}

[[ "$VERSION" == *".$BUILD_ID" ]] || {
  echo "STOP: product version does not end in the current build marker."
  exit 1
}

VERSION_BASE="${VERSION%.*}"
LOWER_BUILD_ID="$(printf '%s' "$BUILD_ID" | tr '[:upper:]' '[:lower:]')"
TAG="rdt-connect-v${VERSION_BASE}-${LOWER_BUILD_ID}"

DMG_NAME="RDT_Connect_${VERSION}_aarch64.dmg"
ARCHIVE_NAME="RDT.Connect.app.tar.gz"
SIGNATURE_NAME="RDT.Connect.app.tar.gz.sig"
STAGE="$CONNECT/build/release-assets-$BUILD_ID"

DMG="$(resolve_file "$1")"
ARCHIVE="$(resolve_file "$2")"
SIGNATURE="$(resolve_file "$3")"

[[ "$(basename "$DMG")" == "$DMG_NAME" ]] || {
  echo "STOP: expected DMG filename: $DMG_NAME"
  exit 1
}
[[ "$(basename "$ARCHIVE")" == "$ARCHIVE_NAME" ]] || {
  echo "STOP: expected updater archive filename: $ARCHIVE_NAME"
  exit 1
}
[[ "$(basename "$SIGNATURE")" == "$SIGNATURE_NAME" ]] || {
  echo "STOP: expected updater signature filename: $SIGNATURE_NAME"
  exit 1
}

for FILE in "$STAGE/$DMG_NAME" "$STAGE/$ARCHIVE_NAME" "$STAGE/$SIGNATURE_NAME"; do
  [[ -s "$FILE" ]] || {
    echo "STOP: missing staged release artifact: $FILE"
    exit 1
  }
done

cmp -s "$DMG" "$STAGE/$DMG_NAME" || {
  echo "STOP: supplied DMG differs from the verified staged DMG."
  exit 1
}
cmp -s "$ARCHIVE" "$STAGE/$ARCHIVE_NAME" || {
  echo "STOP: supplied updater archive differs from the verified staged archive."
  exit 1
}
cmp -s "$SIGNATURE" "$STAGE/$SIGNATURE_NAME" || {
  echo "STOP: supplied updater signature differs from the verified staged signature."
  exit 1
}

sha256_file() {
  /usr/bin/shasum -a 256 "$1" | cut -d ' ' -f 1
}

DMG_HASH="$(sha256_file "$DMG")"
ARCHIVE_HASH="$(sha256_file "$ARCHIVE")"
SIGNATURE_HASH="$(sha256_file "$SIGNATURE")"
DMG_SIZE="$(wc -c < "$DMG" | tr -d '[:space:]')"
ARCHIVE_SIZE="$(wc -c < "$ARCHIVE" | tr -d '[:space:]')"
SIGNATURE_SIZE="$(wc -c < "$SIGNATURE" | tr -d '[:space:]')"

printf '\n========== LOCAL ARTIFACT IDENTITY ==========\n'
printf 'Version: %s\n' "$VERSION"
printf 'Build: %s\n' "$BUILD_ID"
printf 'Tag: %s\n' "$TAG"
printf 'Target commit: %s\n' "$HEAD_SHA"
printf 'DMG: %s (%s bytes) SHA-256 %s\n' "$DMG_NAME" "$DMG_SIZE" "$DMG_HASH"
printf 'Archive: %s (%s bytes) SHA-256 %s\n' "$ARCHIVE_NAME" "$ARCHIVE_SIZE" "$ARCHIVE_HASH"
printf 'Signature: %s (%s bytes) SHA-256 %s\n' "$SIGNATURE_NAME" "$SIGNATURE_SIZE" "$SIGNATURE_HASH"

printf '\n========== RUN DEFINITIVE LOCAL RELEASE VERIFIER ==========\n'
CARGO_TARGET_DIR="$CONNECT/build/rdt-connect-${BUILD_ID}-cargo-target" \
  python3 "$CONNECT/scripts/verify-macos-updater-release.py"

printf '\n========== VERIFY CUSTOM DMG ==========\n'
hdiutil verify "$DMG"

REMOTE_TAG="$("$GIT_BIN" -C "$ROOT" ls-remote --tags origin "refs/tags/$TAG" "refs/tags/$TAG^{}")"
[[ -z "$REMOTE_TAG" ]] || {
  echo "STOP: remote tag already exists: $TAG"
  exit 1
}

EXISTING_RELEASES="$("$GH_BIN" api --paginate "repos/$REPO/releases?per_page=100" --jq \
  ".[] | select(.tag_name == \"$TAG\") | [.id, (.draft|tostring)] | @tsv")"
[[ -z "$EXISTING_RELEASES" ]] || {
  echo "STOP: a release or draft already exists for $TAG:"
  printf '%s\n' "$EXISTING_RELEASES"
  exit 1
}

TITLE="RDT Connect v$VERSION (Build $BUILD_ID)"
BASE_URL="https://github.com/$REPO/releases/download/$TAG"

NOTES="$(cat <<NOTES
# $TITLE

**Platform:** macOS, Apple Silicon (arm64).
**Distribution:** Development prerelease; ad-hoc signed, not Developer ID signed, and not notarized by Apple.

Install manually from the attached DMG and follow the included installation guide. macOS may block the first launch. If Gatekeeper offers an **Open Anyway** option under **System Settings → Privacy & Security**, use it only after confirming that the app came from this official RDT Connect release and that the downloaded asset SHA-256 matches the values below. Do not disable Gatekeeper globally.

**Apple code signing:** The app uses an ad-hoc code signature. It has no Apple Developer ID signature and has not been notarized by Apple.

**Updater:** The Tauri updater archive has a separate detached Tauri/minisign signature. The archive, signature, development feeds and custom DMG passed the local prepublication verifier. This does not claim an installed-client end-to-end update test.

**Assets and SHA-256:**
- DMG: $DMG_HASH
- Updater archive: $ARCHIVE_HASH
- Updater signature: $SIGNATURE_HASH

**Manual installation:** Open the DMG, copy RDT Connect to Applications, then follow the included guide if macOS blocks the first launch.
NOTES
)"

printf '\n========== RELEASE DRAFT REVIEW ==========\n'
printf 'Repository: %s\n' "$REPO"
printf 'Tag: %s\n' "$TAG"
printf 'Target commit: %s\n' "$HEAD_SHA"
printf 'The following three assets will be uploaded:\n'
printf '  %s (%s bytes)\n' "$DMG_NAME" "$DMG_SIZE"
printf '  %s (%s bytes)\n' "$ARCHIVE_NAME" "$ARCHIVE_SIZE"
printf '  %s (%s bytes)\n' "$SIGNATURE_NAME" "$SIGNATURE_SIZE"
printf '\nThe release will explicitly disclose ad-hoc signing and no Apple notarization.\n'
printf 'Create this GitHub draft prerelease and upload its three assets? [y/N] '
read -r CREATE_REPLY

case "$CREATE_REPLY" in
  y|Y|yes|YES|Yes) ;;
  *)
    echo "No GitHub draft, tag or upload was created."
    exit 0
    ;;
esac

printf '\n========== CREATE GITHUB DRAFT PRERELEASE ==========\n'
RELEASE_CREATE_OUTPUT="$("$GH_BIN" release create "$TAG" \
  "$DMG" "$ARCHIVE" "$SIGNATURE" \
  --repo "$REPO" \
  --target "$HEAD_SHA" \
  --title "$TITLE" \
  --draft \
  --prerelease \
  --notes "$NOTES")"
printf '%s\n' "$RELEASE_CREATE_OUTPUT"

DRAFT_IDS="$("$GH_BIN" api --paginate "repos/$REPO/releases?per_page=100" --jq \
  ".[] | select(.draft == true and .tag_name == \"$TAG\") | .id")"

[[ -n "$DRAFT_IDS" && "$DRAFT_IDS" != *$'\n'* ]] || {
  echo "STOP: expected exactly one draft for $TAG; found: $DRAFT_IDS"
  exit 1
}

RELEASE_ID="$DRAFT_IDS"
DRAFT_META="$("$GH_BIN" api "repos/$REPO/releases/$RELEASE_ID" --jq \
  '[.tag_name, (.draft|tostring), (.prerelease|tostring), .target_commitish] | @tsv')"
IFS=$'\t' read -r DRAFT_TAG DRAFT_FLAG DRAFT_PRERELEASE DRAFT_TARGET <<< "$DRAFT_META"

[[ "$DRAFT_TAG" == "$TAG" &&
   "$DRAFT_FLAG" == "true" &&
   "$DRAFT_PRERELEASE" == "true" &&
   "$DRAFT_TARGET" == "$HEAD_SHA" ]] || {
  echo "STOP: draft metadata does not match the intended tag and commit."
  printf '%s\n' "$DRAFT_META"
  exit 1
}

verify_remote_asset() {
  local EXPECTED_NAME="$1"
  local EXPECTED_SIZE="$2"
  local EXPECTED_HASH="$3"
  local MATCH_COUNT
  local ASSET_JSON
  local REMOTE_NAME
  local REMOTE_SIZE
  local REMOTE_DIGEST
  local DOWNLOAD_URL
  local EXPECTED_URL="$BASE_URL/$EXPECTED_NAME"

  MATCH_COUNT="$("$GH_BIN" api "repos/$REPO/releases/$RELEASE_ID" --jq \
    ".assets | map(select(.name == \"$EXPECTED_NAME\")) | length")"

  [[ "$MATCH_COUNT" == "1" ]] || {
    echo "STOP: expected exactly one uploaded asset named $EXPECTED_NAME."
    return 1
  }

  ASSET_JSON="$("$GH_BIN" api "repos/$REPO/releases/$RELEASE_ID" --jq \
    ".assets[] | select(.name == \"$EXPECTED_NAME\") | [.name,(.size|tostring),.digest,.browser_download_url] | @tsv")"
  IFS=$'\t' read -r REMOTE_NAME REMOTE_SIZE REMOTE_DIGEST DOWNLOAD_URL <<< "$ASSET_JSON"

  [[ "$REMOTE_NAME" == "$EXPECTED_NAME" &&
     "$REMOTE_SIZE" == "$EXPECTED_SIZE" &&
     "$REMOTE_DIGEST" == "sha256:$EXPECTED_HASH" &&
     "$DOWNLOAD_URL" == "$EXPECTED_URL" ]] || {
    echo "STOP: uploaded asset verification failed for $EXPECTED_NAME."
    printf '%s\n' "$ASSET_JSON"
    return 1
  }

  printf 'PASS: %s (%s bytes) SHA-256 %s\n' \
    "$REMOTE_NAME" "$REMOTE_SIZE" "$REMOTE_DIGEST"
  printf '      %s\n' "$DOWNLOAD_URL"
}

ASSET_COUNT="$("$GH_BIN" api "repos/$REPO/releases/$RELEASE_ID" --jq '.assets | length')"
[[ "$ASSET_COUNT" == "3" ]] || {
  echo "STOP: expected exactly three release assets; found $ASSET_COUNT."
  exit 1
}

printf '\n========== VERIFY ALL DRAFT ASSETS ==========\n'
verify_remote_asset "$DMG_NAME" "$DMG_SIZE" "$DMG_HASH"
verify_remote_asset "$ARCHIVE_NAME" "$ARCHIVE_SIZE" "$ARCHIVE_HASH"
verify_remote_asset "$SIGNATURE_NAME" "$SIGNATURE_SIZE" "$SIGNATURE_HASH"

echo
echo "DRAFT VERIFIED:"
echo "Release ID: $RELEASE_ID"
echo "Tag: $TAG"
echo "All three uploaded assets match their local byte sizes and SHA-256 digests."
echo "The release is still a draft and has not been published."
printf 'Publish this verified ad-hoc-signed prerelease now? [y/N] '
read -r PUBLISH_REPLY

case "$PUBLISH_REPLY" in
  y|Y|yes|YES|Yes) ;;
  *)
    echo "Draft retained; it has not been published."
    exit 0
    ;;
esac

printf '\n========== PUBLISH PRERELEASE ==========\n'
"$GH_BIN" api --method PATCH "repos/$REPO/releases/$RELEASE_ID" \
  -F draft=false -F prerelease=true >/dev/null

FINAL_META="$("$GH_BIN" api "repos/$REPO/releases/$RELEASE_ID" --jq \
  '[.tag_name, (.draft|tostring), (.prerelease|tostring)] | @tsv')"
IFS=$'\t' read -r FINAL_TAG FINAL_DRAFT FINAL_PRERELEASE <<< "$FINAL_META"

[[ "$FINAL_TAG" == "$TAG" &&
   "$FINAL_DRAFT" == "false" &&
   "$FINAL_PRERELEASE" == "true" ]] || {
  echo "STOP: published release metadata verification failed."
  printf '%s\n' "$FINAL_META"
  exit 1
}

FINAL_ASSET_COUNT="$("$GH_BIN" api "repos/$REPO/releases/$RELEASE_ID" --jq '.assets | length')"
[[ "$FINAL_ASSET_COUNT" == "3" ]] || {
  echo "STOP: published release does not contain exactly three assets."
  exit 1
}

printf '\n========== VERIFY PUBLISHED ASSETS ==========\n'
verify_remote_asset "$DMG_NAME" "$DMG_SIZE" "$DMG_HASH"
verify_remote_asset "$ARCHIVE_NAME" "$ARCHIVE_SIZE" "$ARCHIVE_HASH"
verify_remote_asset "$SIGNATURE_NAME" "$SIGNATURE_SIZE" "$SIGNATURE_HASH"

echo "PASS: published prerelease metadata and all three canonical asset URLs verified."
echo "Published prerelease: https://github.com/$REPO/releases/tag/$TAG"
