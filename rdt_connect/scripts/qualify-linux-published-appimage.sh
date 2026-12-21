#!/usr/bin/env bash
set -Eeuo pipefail

TARGET_ARCH="${1:?Usage: qualify-linux-published-appimage.sh x86_64|aarch64 EVIDENCE_DIR}"
EVIDENCE_ROOT="${2:?Evidence directory is required}"
REPOSITORY="RolanDorisTech/rdt-voice"

case "$TARGET_ARCH" in
  x86_64)
    EXPECTED_MACHINE="Advanced Micro Devices X86-64"
    EXPECTED_VERSION="0.2.0-dev.12.5L002"
    EXPECTED_MARKER="5L002"
    RELEASE_TAG="rdt-connect-v0.2.0-dev.12-5l002"
    ASSET_NAME="RDT.Connect_0.2.0-dev.12.5L002_amd64.AppImage"
    ;;
  aarch64)
    EXPECTED_MACHINE="AArch64"
    EXPECTED_VERSION="0.2.0-dev.12.4L002"
    EXPECTED_MARKER="4L002"
    RELEASE_TAG="rdt-connect-v0.2.0-dev.12-4l002"
    ASSET_NAME="RDT.Connect_0.2.0-dev.12.4L002_aarch64.AppImage"
    ;;
  *)
    printf 'Unsupported Linux architecture: %s\n' "$TARGET_ARCH" >&2
    exit 2
    ;;
esac

FEED_ARCH="$TARGET_ARCH"
PLATFORM_KEY="linux-$TARGET_ARCH"
FEED_URL="https://raw.githubusercontent.com/$REPOSITORY/main/rdt_connect/updates/dev/linux/$FEED_ARCH/latest.json"
RUNNER_TEMP="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
EVIDENCE_ROOT="$(mkdir -p "$EVIDENCE_ROOT" && cd "$EVIDENCE_ROOT" && pwd -P)"
RUNNER_TEMP="$(cd "$RUNNER_TEMP" && pwd -P)"
RUN_TAG="$(cat /proc/sys/kernel/random/uuid | tr -d '-')"
TMP_ROOT="$(mktemp -d "$RUNNER_TEMP/rdt-linux-published-appimage-$TARGET_ARCH.XXXXXX")"
OWNERSHIP_MARKER="$TMP_ROOT/.rdt-linux-qualification-owned"
FEED_FILE="$TMP_ROOT/latest.json"
RELEASE_FILE="$TMP_ROOT/release.json"
APPIMAGE="$TMP_ROOT/$ASSET_NAME"
SIGNATURE_FILE="$TMP_ROOT/$ASSET_NAME.sig"
APPIMAGE_SHA_FILE="$TMP_ROOT/$ASSET_NAME.sha256"
SIGNATURE_SHA_FILE="$TMP_ROOT/$ASSET_NAME.sig.sha256"
LAUNCH_LOG="$EVIDENCE_ROOT/appimage-launch.log"

OUTCOME="INCOMPLETE"
FAILURE=""
CLEANUP_COMPLETED=false
FEED_VERSION=""
FEED_ASSET_URL=""
FEED_SIGNATURE_PRESENT=false
SIGNATURE_SIDECAR_MATCH=false
APPIMAGE_SHA_VERIFIED=false
SIGNATURE_SHA_VERIFIED=false
ELF_MACHINE=""
APPIMAGE_ENV_OBSERVED=false
APPIMAGE_LAUNCH_EXIT="null"
APPIMAGE_LAUNCH_RESULT="NOT_STARTED"
SOURCE_GUARD_VERIFIED=false
UPDATE_TRANSITION="NOT_AVAILABLE_NO_PUBLIC_DEV11_APPIMAGE_BASELINE"
API_HEADERS=(-H "Accept: application/vnd.github+json" -H "User-Agent: RDT-Connect-Published-Updater-Qualification")

if [[ -n "${GITHUB_TOKEN:-}" ]]; then
  API_HEADERS+=(-H "Authorization: Bearer $GITHUB_TOKEN")
fi

printf '%s\n' "$RUN_TAG" > "$OWNERSHIP_MARKER"

on_error() {
  local rc=$?
  if [[ "$OUTCOME" == "INCOMPLETE" ]]; then
    OUTCOME="FAIL"
    FAILURE="Command failed at line ${BASH_LINENO[0]:-unknown} (exit $rc)."
  fi
  return "$rc"
}

on_exit() {
  local original_rc=$?
  trap - EXIT ERR
  set +e

  if [[ -f "$LAUNCH_LOG" ]]; then
    :
  fi

  if [[ -d "$TMP_ROOT" ]]; then
    if [[ -f "$OWNERSHIP_MARKER" ]] &&
       [[ "$(cat "$OWNERSHIP_MARKER" 2>/dev/null)" == "$RUN_TAG" ]] &&
       [[ "$TMP_ROOT" == "$RUNNER_TEMP"/rdt-linux-published-appimage-"$TARGET_ARCH".* ]]; then
      rm -rf -- "$TMP_ROOT"
      if [[ ! -e "$TMP_ROOT" ]]; then
        CLEANUP_COMPLETED=true
      else
        FAILURE="${FAILURE:+$FAILURE; }Owned temporary directory remains."
      fi
    else
      FAILURE="${FAILURE:+$FAILURE; }Temporary-directory ownership validation failed."
    fi
  else
    CLEANUP_COMPLETED=true
  fi

  if [[ "$CLEANUP_COMPLETED" != true &&
        "$OUTCOME" == "PASS_LIVE_FEED_AND_APPIMAGE_RUNTIME" ]]; then
    OUTCOME="FAIL_CLEANUP"
    FAILURE="${FAILURE:+$FAILURE; }Owned temporary-directory cleanup did not complete."
  fi

  local report_tmp="$EVIDENCE_ROOT/linux-published-appimage.json.tmp"
  local report_path="$EVIDENCE_ROOT/linux-published-appimage.json"

  jq -n \
    --arg schema "rdt-linux-published-appimage-qualification-v1" \
    --arg outcome "$OUTCOME" \
    --arg architecture "$TARGET_ARCH" \
    --arg version "$EXPECTED_VERSION" \
    --arg marker "$EXPECTED_MARKER" \
    --arg release_tag "$RELEASE_TAG" \
    --arg asset "$ASSET_NAME" \
    --arg feed_url "$FEED_URL" \
    --arg feed_version "$FEED_VERSION" \
    --arg feed_asset_url "$FEED_ASSET_URL" \
    --arg platform_key "$PLATFORM_KEY" \
    --arg elf_machine "$ELF_MACHINE" \
    --argjson launch_exit "$APPIMAGE_LAUNCH_EXIT" \
    --arg launch_result "$APPIMAGE_LAUNCH_RESULT" \
    --arg transition "$UPDATE_TRANSITION" \
    --arg failure "$FAILURE" \
    --arg launch_log "appimage-launch.log" \
    --argjson feed_signature_present "$FEED_SIGNATURE_PRESENT" \
    --argjson signature_matches_release_sidecar "$SIGNATURE_SIDECAR_MATCH" \
    --argjson appimage_sha256_verified "$APPIMAGE_SHA_VERIFIED" \
    --argjson signature_sha256_verified "$SIGNATURE_SHA_VERIFIED" \
    --argjson appimage_environment_observed "$APPIMAGE_ENV_OBSERVED" \
    --argjson source_guard_verified "$SOURCE_GUARD_VERIFIED" \
    --argjson cleanup_completed "$CLEANUP_COMPLETED" \
    '{
      schema: $schema,
      outcome: $outcome,
      architecture: $architecture,
      expected_version: $version,
      expected_marker: $marker,
      public_release_tag: $release_tag,
      public_asset: $asset,
      feed: {
        url: $feed_url,
        version: $feed_version,
        platform_key: $platform_key,
        asset_url: $feed_asset_url,
        updater_signature_present: $feed_signature_present,
        updater_signature_matches_public_release_sidecar: $signature_matches_release_sidecar
      },
      asset_verification: {
        sha256_verified: $appimage_sha256_verified,
        signature_sidecar_sha256_verified: $signature_sha256_verified,
        elf_machine: $elf_machine
      },
      appimage_runtime: {
        launch_result: $launch_result,
        launch_exit_code: $launch_exit,
        appimage_environment_observed_in_process: $appimage_environment_observed,
        source_appimage_bundle_guard_verified: $source_guard_verified
      },
      updater_transition: $transition,
      cleanup_completed: $cleanup_completed,
      launch_log: $launch_log,
      failure: (if $failure == "" then null else $failure end)
    }' > "$report_tmp"

  local report_rc=$?
  if [[ $report_rc -eq 0 ]]; then
    mv -f -- "$report_tmp" "$report_path"
  else
    printf 'FAIL: could not persist Linux qualification report.\n' >&2
    original_rc=1
  fi

  if [[ "$OUTCOME" == "PASS_LIVE_FEED_AND_APPIMAGE_RUNTIME" &&
        "$CLEANUP_COMPLETED" == true &&
        $original_rc -eq 0 &&
        $report_rc -eq 0 ]]; then
    printf 'PASS: %s live feed, public signature, checksums and native AppImage launch.\n' "$TARGET_ARCH"
    printf 'Evidence: %s\n' "$report_path"
    exit 0
  fi

  printf 'FAIL: Linux AppImage qualification: %s\n' "${FAILURE:-$OUTCOME}" >&2
  printf 'Evidence directory: %s\n' "$EVIDENCE_ROOT" >&2
  exit 1
}

trap on_error ERR
trap on_exit EXIT

case "$EVIDENCE_ROOT/" in
  "$RUNNER_TEMP"/*) ;;
  *)
    OUTCOME="FAIL"
    FAILURE="Evidence directory is outside RUNNER_TEMP."
    exit 1
    ;;
esac

if [[ -n "$(find "$EVIDENCE_ROOT" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  OUTCOME="FAIL"
  FAILURE="Evidence directory is not empty."
  exit 1
fi

printf '\n=== VERIFY RUNNER ARCHITECTURE ===\n'
HOST_ARCH="$(uname -m)"
if [[ "$HOST_ARCH" != "$TARGET_ARCH" ]]; then
  OUTCOME="FAIL"
  FAILURE="Native runner architecture mismatch: expected=$TARGET_ARCH actual=$HOST_ARCH"
  exit 1
fi
printf 'PASS: native runner architecture is %s\n' "$HOST_ARCH"

printf '\n=== VERIFY CURRENT APPIMAGE UPDATER GUARD ===\n'
grep -Fq 'bundleType === "appimage"' rdt_connect/src/main.ts
grep -Fq 'getBundleType()' rdt_connect/src/main.ts
grep -Fq 'Automatic updates are not supported for this Linux package.' rdt_connect/src/main.ts
SOURCE_GUARD_VERIFIED=true
printf 'PASS: AppImage is the only permitted Linux generic-updater bundle.\n'

printf '\n=== FETCH LIVE PLATFORM FEED ===\n'
curl --fail --silent --show-error --location \
  --retry 3 --retry-all-errors --max-time 60 \
  "$FEED_URL" -o "$FEED_FILE"

FEED_VERSION="$(jq -er '.version' "$FEED_FILE")"
if [[ "$FEED_VERSION" != "$EXPECTED_VERSION" ]]; then
  OUTCOME="FAIL"
  FAILURE="Live feed version mismatch: expected=$EXPECTED_VERSION actual=$FEED_VERSION"
  exit 1
fi

FEED_ASSET_URL="$(jq -er --arg key "$PLATFORM_KEY" '.platforms[$key].url' "$FEED_FILE")"
FEED_SIGNATURE="$(jq -er --arg key "$PLATFORM_KEY" '.platforms[$key].signature' "$FEED_FILE")"

if [[ "$(basename "${FEED_ASSET_URL%%\?*}")" != "$ASSET_NAME" ]]; then
  OUTCOME="FAIL"
  FAILURE="Feed asset basename mismatch: $FEED_ASSET_URL"
  exit 1
fi

if [[ -z "$FEED_SIGNATURE" || "$FEED_SIGNATURE" == "null" ]]; then
  OUTCOME="FAIL"
  FAILURE="The live Tauri platform signature is missing."
  exit 1
fi
FEED_SIGNATURE_PRESENT=true
printf 'PASS: %s feed advertises %s (%s).\n' "$PLATFORM_KEY" "$FEED_VERSION" "$EXPECTED_MARKER"

printf '\n=== RESOLVE THE EXACT PUBLIC RELEASE ASSETS ===\n'
curl --fail --silent --show-error --location \
  --retry 3 --retry-all-errors --max-time 60 \
  "${API_HEADERS[@]}" \
  "https://api.github.com/repos/$REPOSITORY/releases/tags/$RELEASE_TAG" \
  -o "$RELEASE_FILE"

if [[ "$(jq -er '.tag_name' "$RELEASE_FILE")" != "$RELEASE_TAG" ]]; then
  OUTCOME="FAIL"
  FAILURE="GitHub release tag response does not match the expected public tag."
  exit 1
fi

asset_url_for() {
  local name="$1"
  jq -er --arg name "$name" '
    [.assets[] | select(.name == $name)] |
    if length == 1 then .[0].browser_download_url
    else error("Expected exactly one release asset named " + $name)
    end
  ' "$RELEASE_FILE"
}

download_release_asset() {
  local name="$1"
  local destination="$2"
  local url
  url="$(asset_url_for "$name")"
  curl --fail --silent --show-error --location \
    --retry 3 --retry-all-errors --max-time 900 \
    "$url" -o "$destination"
  [[ -s "$destination" ]]
}

if [[ "$(asset_url_for "$ASSET_NAME")" != "$FEED_ASSET_URL" ]]; then
  OUTCOME="FAIL"
  FAILURE="Live feed URL does not equal the exact asset URL in the tagged public release."
  exit 1
fi

download_release_asset "$ASSET_NAME" "$APPIMAGE"
download_release_asset "$ASSET_NAME.sig" "$SIGNATURE_FILE"
download_release_asset "$ASSET_NAME.sha256" "$APPIMAGE_SHA_FILE"
download_release_asset "$ASSET_NAME.sig.sha256" "$SIGNATURE_SHA_FILE"

printf '\n=== VERIFY PUBLIC APPIMAGE AND SIGNATURE SHA256 SIDECARS ===\n'
verify_sha256_sidecar() {
  local file="$1"
  local sidecar="$2"
  local expected_name="$3"
  local line="" line_count expected declared actual
  local original_name expected_build_path

  # Reject empty or multi-record checksum files.
  line_count="$(awk 'END { print NR }' "$sidecar")" || return 1
  [[ "$line_count" == "1" ]] || return 1

  IFS= read -r line < "$sidecar" || [[ -n "$line" ]] || return 1
  line="${line%$'\r'}"

  # The published sidecars use U+00A0 between the digest and filename.
  line="$(printf '%s' "$line" | LC_ALL=C tr '\302\240' '  ')"

  [[ "$line" =~ ^([0-9a-fA-F]{64})[[:space:]]+(.+)$ ]] || return 1
  expected="$(printf '%s' "${BASH_REMATCH[1]}" | tr '[:upper:]' '[:lower:]')"
  declared="${BASH_REMATCH[2]}"
  declared="${declared#\*}"

  # Asset-name normalization changed "RDT Connect_" to "RDT.Connect_".
  # The public sidecars preserve the original Tauri producer name/path.
  original_name="${expected_name/RDT.Connect_/RDT Connect_}"
  expected_build_path="rdt_connect/src-tauri/target/release/bundle/appimage/$original_name"

  if [[ "$declared" != "$expected_name" &&
        "$declared" != "$original_name" &&
        "$declared" != "$expected_build_path" ]]; then
    return 1
  fi

  actual="$(sha256sum "$file" | awk '{print $1}')"
  [[ "$expected" == "$actual" ]] || return 1
}

verify_sha256_sidecar "$APPIMAGE" "$APPIMAGE_SHA_FILE" "$ASSET_NAME"
APPIMAGE_SHA_VERIFIED=true
verify_sha256_sidecar "$SIGNATURE_FILE" "$SIGNATURE_SHA_FILE" "$ASSET_NAME.sig"
SIGNATURE_SHA_VERIFIED=true

if ! printf '%s' "$FEED_SIGNATURE" | base64 --decode > "$TMP_ROOT/feed-signature.bin" 2>/dev/null; then
  OUTCOME="FAIL"
  FAILURE="The live feed updater signature is not valid base64."
  exit 1
fi

if ! base64 --decode "$SIGNATURE_FILE" > "$TMP_ROOT/updater-signature.txt" 2>/dev/null; then
  OUTCOME="FAIL"
  FAILURE="The published Tauri .sig asset is not valid base64 Minisign text."
  exit 1
fi

if ! cmp -s "$TMP_ROOT/updater-signature.txt" "$TMP_ROOT/feed-signature.bin"; then
  OUTCOME="FAIL"
  FAILURE="The decoded public .sig document does not match the decoded feed signature."
  exit 1
fi
SIGNATURE_SIDECAR_MATCH=true

UPDATER_PUBKEY="$(jq -er '.plugins.updater.pubkey' rdt_connect/src-tauri/tauri.conf.json)"
if ! printf '%s' "$UPDATER_PUBKEY" | base64 --decode > "$TMP_ROOT/updater.pub" 2>/dev/null; then
  OUTCOME="FAIL"
  FAILURE="The configured Tauri updater public key is not valid base64."
  exit 1
fi

printf '\n=== VERIFY TAURI MINISIGN SIGNATURE CRYPTOGRAPHICALLY ===\n'
minisign -V -m "$APPIMAGE" -x "$TMP_ROOT/updater-signature.txt" -p "$TMP_ROOT/updater.pub"

printf '\n=== VERIFY THE APPIMAGE ELF ARCHITECTURE ===\n'
chmod 755 "$APPIMAGE"
ELF_MACHINE="$(readelf -h "$APPIMAGE" | awk -F: '/Machine:/ {sub(/^[[:space:]]+/, "", $2); print $2; exit}')"
if [[ "$ELF_MACHINE" != "$EXPECTED_MACHINE" ]]; then
  OUTCOME="FAIL"
  FAILURE="AppImage ELF architecture mismatch: expected=$EXPECTED_MACHINE actual=$ELF_MACHINE"
  exit 1
fi
printf 'PASS: AppImage ELF machine is %s.\n' "$ELF_MACHINE"

printf '\n=== LAUNCH THE PUBLISHED APPIMAGE ON THE NATIVE RUNNER ===\n'
export APPIMAGE_EXTRACT_AND_RUN=1
timeout --signal=TERM --kill-after=5s 25s \
  xvfb-run -a "$APPIMAGE" > "$LAUNCH_LOG" 2>&1 &
LAUNCH_PID=$!

for _ in $(seq 1 20); do
  for env_file in /proc/[0-9]*/environ; do
    [[ -r "$env_file" ]] || continue
    if tr '\0' '\n' < "$env_file" 2>/dev/null |
       grep -Fqx "APPIMAGE=$APPIMAGE"; then
      APPIMAGE_ENV_OBSERVED=true
      break 2
    fi
  done
  if ! kill -0 "$LAUNCH_PID" 2>/dev/null; then
    break
  fi
  sleep 1
done

if [[ "$APPIMAGE_ENV_OBSERVED" != true ]]; then
  OUTCOME="FAIL"
  FAILURE="The running AppImage process did not expose its APPIMAGE environment variable."
  exit 1
fi

set +e
wait "$LAUNCH_PID"
APPIMAGE_LAUNCH_EXIT=$?
set -e
LAUNCH_PID=""

if [[ "$APPIMAGE_LAUNCH_EXIT" == "124" ]]; then
  APPIMAGE_LAUNCH_RESULT="PASS_RUNNING_UNTIL_BOUNDED_TIMEOUT"
elif [[ "$APPIMAGE_LAUNCH_EXIT" == "0" ]]; then
  APPIMAGE_LAUNCH_RESULT="PASS_CLEAN_APP_EXIT"
else
  OUTCOME="FAIL"
  FAILURE="AppImage launch exited unexpectedly with code $APPIMAGE_LAUNCH_EXIT."
  exit 1
fi

if [[ -s "$LAUNCH_LOG" ]]; then
  printf '\n=== APPIMAGE LAUNCH LOG (FIRST 120 LINES) ===\n'
  sed -n '1,120p' "$LAUNCH_LOG"
fi

OUTCOME="PASS_LIVE_FEED_AND_APPIMAGE_RUNTIME"
printf '\nPASS: %s AppImage feed and native runtime checks complete.\n' "$TARGET_ARCH"
printf 'NOTE: Public old-to-new AppImage update is unavailable: no Dev.11 AppImage baseline is published.\n'
