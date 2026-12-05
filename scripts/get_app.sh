#!/usr/bin/env bash
# Get the APKs this crawl needs, with nobody doing it by hand.
#
#   get_app.sh crawler        put the crawler APK (from the private repo) in apks/crawler/
#   get_app.sh app            put the app to crawl in apks/ (private cache first, then download)
#   get_app.sh app force      skip the cache and download the newest version
#   get_app.sh warm           like "app", but only fills the private cache (no local copy needed)
#
# The app is downloaded with apkeep (Google Play when APKEEP_EMAIL + APKEEP_AAS_TOKEN are set,
# otherwise APKPure), or from TARGET_APK_URL. The result is cached as the "target-app" release of
# the PRIVATE repo, so a run downloads it from the source once, not once per machine.
# Downloaded and cached copies alike must pass a signing-certificate check before use.
set -uo pipefail
# shellcheck source=scripts/_common.sh
source "$(dirname "$0")/_common.sh"

what="${1:-app}"; force="${2:-}"
CACHE_TAG="target-app"

crawler_apk() {
  mkdir -p "$CRAWLER_APK_DIR"
  if find "$CRAWLER_APK_DIR" -maxdepth 1 -iname '*.apk' | grep -q .; then return 0; fi
  if [ -n "${CRAWLER_APK_URL:-}" ]; then fetch_apks "$CRAWLER_APK_URL" "$CRAWLER_APK_DIR" "crawler"; return 0; fi
  [ -n "${GH_REPO:-}" ] || die "No crawler APK in apks/crawler/ and no private repo to fetch it from."
  log "Fetching the crawler APK from the private repo..."
  gh api "repos/$GH_REPO/contents/apks/crawler/crawler.apk" -H "Accept: application/vnd.github.raw" \
    > "$CRAWLER_APK_DIR/crawler.apk" 2>/dev/null \
    && unzip -Z1 "$CRAWLER_APK_DIR/crawler.apk" 2>/dev/null | grep -qx 'AndroidManifest.xml' \
    || { rm -f "$CRAWLER_APK_DIR/crawler.apk"; die "Could not fetch apks/crawler/crawler.apk from the private repo."; }
}

ensure_apkeep() {
  command -v apkeep >/dev/null 2>&1 && return 0
  local bin="$HOME/.local/bin" url tmp
  mkdir -p "$bin"; export PATH="$bin:$PATH"
  tmp="$(mktemp -d)"
  url="$(curl -fsSL https://api.github.com/repos/EFForg/apkeep/releases/latest 2>/dev/null | python3 -I -c '
import json, sys
try: assets = json.load(sys.stdin).get("assets", [])
except Exception: assets = []
names = [(a["name"], a["browser_download_url"]) for a in assets]
pick = [u for n, u in names if "x86_64-unknown-linux" in n and not n.endswith((".sig", ".asc", ".sha256"))]
print(pick[0] if pick else "")' || true)"
  if [ -n "$url" ] && curl -fsSL -o "$tmp/dl" "$url"; then
    case "$url" in
      *.tar.gz|*.tgz) tar -xzf "$tmp/dl" -C "$tmp" ;;
      *.zip) unzip -q -o "$tmp/dl" -d "$tmp" ;;
      *) cp "$tmp/dl" "$tmp/apkeep" ;;
    esac
    f="$(find "$tmp" -type f -name apkeep | head -1)"
    [ -n "$f" ] && install -m 755 "$f" "$bin/apkeep"
  fi
  # A download that cannot run here counts as no download.
  apkeep --version >/dev/null 2>&1 || rm -f "$bin/apkeep"
  hash -r
  if ! command -v apkeep >/dev/null 2>&1; then
    log "No prebuilt apkeep found; building it with cargo (slower)..."
    cargo install apkeep --locked --root "$HOME/.local" >/dev/null 2>&1 || true
  fi
  rm -rf "$tmp"
  command -v apkeep >/dev/null 2>&1 || return 1
}

download_app() {
  local out="$1" src alog
  mkdir -p "$out"
  if [ -n "${APKEEP_EMAIL:-}" ] && [ -n "${APKEEP_AAS_TOKEN:-}" ] && ensure_apkeep; then
    log "Downloading the app from Google Play..."
    apkeep -a "$TARGET_PKG" -d google-play -e "$APKEEP_EMAIL" -t "$APKEEP_AAS_TOKEN" "$out" >/dev/null 2>&1 || true
  fi
  if ! find "$out" -type f | grep -q . && ensure_apkeep; then
    log "Downloading the app from APKPure..."
    for src in apk-pure; do
      alog="$(mktemp)"
      apkeep -a "$TARGET_PKG" -d "$src" -o acknowledge_dangers=true "$out" >"$alog" 2>&1
      if ! find "$out" -type f | grep -q .; then
        log "$(apkeep --version 2>&1 | head -1) said:"
        sed "s/${TARGET_PKG//./\\.}/<app>/g" "$alog" | tr '\r' '\n' | tail -15
      fi
      rm -f "$alog"
    done
  fi
  # APKPure's own direct links, for when apkeep comes back empty-handed. Same signature check.
  local kind code dl
  for kind in XAPK APK; do
    find "$out" -type f | grep -q . && break
    dl="$(mktemp)"
    code="$(curl -sSL --connect-timeout 30 --max-time 900 -o "$dl" -w '%{http_code}' \
      "https://d.apkpure.com/b/$kind/$TARGET_PKG?version=latest" 2>/dev/null)"
    if [ "$code" = 200 ] && unzip -Z1 "$dl" >/dev/null 2>&1; then
      if unzip -Z1 "$dl" | grep -qx 'AndroidManifest.xml'; then mv "$dl" "$out/app.apk"; else mv "$dl" "$out/app.xapk"; fi
      log "Got the app from the direct $kind link."
    else
      log "Direct $kind link: HTTP $code, no usable file."
      rm -f "$dl"
    fi
  done
  if ! find "$out" -type f | grep -q . && [ -n "${TARGET_APK_URL:-}" ]; then
    fetch_apks "$TARGET_APK_URL" "$out" "target"
  fi
  find "$out" -type f | grep -q . || return 1
}

# The only signing certificate the app may carry (SHA-256), taken from the developer's own
# published app links. It is kept in the private repo as target_cert.sha256.
expected_cert() {
  local c="${TARGET_CERT_SHA256:-}"
  [ -n "$c" ] || c="$(gh api "repos/${GH_REPO:-}/contents/target_cert.sha256" -H "Accept: application/vnd.github.raw" 2>/dev/null || true)"
  c="$(printf '%s' "$c" | tr -d ': \r\n\t' | tr 'A-F' 'a-f')"
  [[ "$c" =~ ^[0-9a-f]{64}$ ]] && printf '%s' "$c"
}

find_apksigner() {
  command -v apksigner 2>/dev/null && return 0
  local found
  # A missing folder makes find fail, so judge by what it printed, not by its exit code.
  found="$(find "${ANDROID_HOME:-/nonexistent}/build-tools" /usr/local/lib/android/sdk/build-tools \
    -maxdepth 2 -name apksigner -type f 2>/dev/null | sort -V | tail -1)"
  [ -n "$found" ] && printf '%s\n' "$found"
}

# Reduce a download to plain APK files, then require every one of them to be intact and signed
# by the expected certificate. A repackaged or altered APK cannot pass. Anything that cannot be
# checked is rejected.
verify_app() {
  local dir="$1" want signer clean f out got n=0
  want="$(expected_cert)" || { warn "No valid expected certificate (target_cert.sha256)."; return 1; }
  signer="$(find_apksigner)" || { warn "apksigner not found; cannot check the app."; return 1; }
  clean="$(mktemp -d)"
  for f in "$dir"/*; do
    [ -f "$f" ] || continue
    case "${f,,}" in
      *.apk) cp "$f" "$clean/" ;;
      *.xapk|*.apkm|*.apks|*.zip) unzip -o -j -q -C "$f" '*.apk' -d "$clean" || { warn "Could not unpack the app bundle."; return 1; } ;;
      *) warn "Unexpected file in the download."; return 1 ;;
    esac
  done
  for f in "$clean"/*; do
    [ -f "$f" ] || continue
    out="$("$signer" verify --print-certs "$f" 2>/dev/null)" || { warn "An APK has a broken or missing signature."; return 1; }
    got="$(grep -i 'certificate SHA-256 digest' <<< "$out" | grep -vi 'source stamp' | awk '{print tolower($NF)}' | sort -u)"
    [ "$got" = "$want" ] || { warn "An APK is signed by an unexpected certificate: ${got:-none}"; return 1; }
    n=$((n + 1))
  done
  [ "$n" -gt 0 ] || { warn "No APK files in the download."; return 1; }
  rm -f "$dir"/*
  mv "$clean"/* "$dir"/
  rmdir "$clean"
  log "Signature check passed for all $n APK file(s)."
}

upload_cache() {
  local dir="$1" f old
  [ -n "${GH_REPO:-}" ] || return 0
  gh release view "$CACHE_TAG" >/dev/null 2>&1 || gh release create "$CACHE_TAG" --prerelease \
    --title "App cache (private)" --notes "Cached copy of the app that is crawled." >/dev/null 2>&1 || return 0
  for old in $(gh release view "$CACHE_TAG" --json assets --jq '.assets[].name' 2>/dev/null); do
    gh release delete-asset "$CACHE_TAG" "$old" -y >/dev/null 2>&1 || true
  done
  for f in "$dir"/*; do
    [ -f "$f" ] && gh release upload "$CACHE_TAG" "$f" --clobber >/dev/null 2>&1
  done
  log "App cached in the private repo."
}

# A copy already held privately: the cache release, else app/target.apkm or .apk in the private repo.
private_copy() {
  local dir="$1"
  [ -n "${GH_REPO:-}" ] || return 1
  gh release download "$CACHE_TAG" -D "$dir" >/dev/null 2>&1 && find "$dir" -type f | grep -q . && return 0
  local name
  for name in target.apkm target.apk; do
    gh api "repos/$GH_REPO/contents/app/$name" -H "Accept: application/vnd.github.raw" > "$dir/$name" 2>/dev/null \
      && [ -s "$dir/$name" ] && return 0
    rm -f "$dir/$name"
  done
  return 1
}

app() {
  [ -n "$TARGET_PKG" ] || die "TARGET_PKG is not set."
  local tmp; tmp="$(mktemp -d)"
  if [ "$force" != force ] && private_copy "$tmp"; then
    log "Using the app held in the private repo."
    verify_app "$tmp" || die "The private copy failed the signature check. Nothing was installed."
  else
    rm -rf "$tmp"; tmp="$(mktemp -d)"
    if download_app "$tmp"; then
      verify_app "$tmp" || die "The downloaded app failed the signature check. Nothing was cached or installed."
      upload_cache "$tmp"
    else
      rm -rf "$tmp"; tmp="$(mktemp -d)"
      private_copy "$tmp" || die "Could not download the app. Add it to the private repo as app/target.apk."
      warn "Download refused; using the private copy."
      verify_app "$tmp" || die "The private copy failed the signature check. Nothing was installed."
    fi
  fi
  if [ "$what" != warm ]; then
    mkdir -p "$APK_DIR"
    # Replace older copies so the newest version is the one installed.
    find "$APK_DIR" -maxdepth 1 -type f \( -iname '*.apk' -o -iname '*.xapk' -o -iname '*.apkm' -o -iname '*.apks' \) -delete
    cp "$tmp"/* "$APK_DIR"/
  fi
  rm -rf "$tmp"
}

case "$what" in
  crawler) crawler_apk ;;
  app|warm) app ;;
  *) die "usage: get_app.sh crawler|app [force]|warm" ;;
esac
