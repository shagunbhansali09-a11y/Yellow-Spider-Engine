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
      apkeep -a "$TARGET_PKG" -d "$src" "$out" >"$alog" 2>&1
      if ! find "$out" -type f | grep -q .; then
        log "$(apkeep --version 2>&1 | head -1) said:"
        sed "s/${TARGET_PKG//./\\.}/<app>/g" "$alog" | tr '\r' '\n' | tail -15
      fi
      rm -f "$alog"
    done
  fi
  if ! find "$out" -type f | grep -q . && [ -n "${TARGET_APK_URL:-}" ]; then
    fetch_apks "$TARGET_APK_URL" "$out" "target"
  fi
  find "$out" -type f | grep -q . || return 1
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

app() {
  [ -n "$TARGET_PKG" ] || die "TARGET_PKG is not set."
  local tmp; tmp="$(mktemp -d)"
  if [ "$force" != force ] && [ -n "${GH_REPO:-}" ] \
     && gh release download "$CACHE_TAG" -D "$tmp" >/dev/null 2>&1 && find "$tmp" -type f | grep -q .; then
    log "Using the app cached in the private repo."
  else
    rm -rf "$tmp"; tmp="$(mktemp -d)"
    download_app "$tmp" || die "Could not download the app (APKPure/Google Play failed). Set TARGET_APK_URL to a direct link, or add APKEEP_EMAIL + APKEEP_AAS_TOKEN."
    upload_cache "$tmp"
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
