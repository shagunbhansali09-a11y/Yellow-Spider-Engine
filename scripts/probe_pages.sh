#!/usr/bin/env bash
# Test runs only: open each link listed privately (pids/probe_links.txt) and keep a picture and
# the screen layout of what the emulator shows. Used to check what gets read off a page.
set -uo pipefail
# shellcheck source=scripts/_common.sh
source "$(dirname "$0")/_common.sh"

links="$REPO_ROOT/.state/probe_links.txt"
[ -s "$links" ] && emulator_online || exit 0
out="$LOG_DIR/pages"; mkdir -p "$out"
n=0
while IFS= read -r url <&3; do
  [[ "$url" == http* ]] || continue
  n=$((n + 1))
  ADB_TIMEOUT=60 adbs shell am start -a android.intent.action.VIEW -d "$url" -p "$TARGET_PKG" >/dev/null 2>&1 || true
  sleep 20
  ADB_TIMEOUT=20 adbs exec-out screencap -p > "$out/$n.png" 2>/dev/null || true
  ADB_TIMEOUT=40 adbs shell uiautomator dump /sdcard/page.xml >/dev/null 2>&1 \
    && ADB_TIMEOUT=30 adbs pull /sdcard/page.xml "$out/$n.xml" >/dev/null 2>&1
  [ "$n" -ge 5 ] && break
done 3< "$links"
log "Captured $n page(s) for private review."
