#!/usr/bin/env bash
# Hooks for Spider crawler APK (package com.example.yellowspider, classes in
# com.example.spidercrawler), sourced by run_crawl.sh when CRAWLER_PROFILE=spidercrawler.
#
# How that app works (read from the APK):
#  - Settings live in SharedPreferences "target_pid_storage": saved_prids_full / saved_prids_test,
#    saved_pincodes_full / saved_pincodes_test (one per line, commas also work), saved_fields
#    (columns), sheet_url (Apps Script webhook), schedule_enabled / schedule_times (daily alarms).
#  - A run visits every pincode in turn: it switches the target app's delivery location through the UI
#    (search the pincode, pick a result, confirm), then crawls every PRID at that location.
#    Date, Time, Pincode and PRID columns are added automatically. A pincode that cannot be set
#    or is unserviceable gets a status row instead.
#  - CrawlAlarmReceiver (not exported) starts a run of the FULL buckets through the service.
#    It needs root to trigger from adb; the google_apis emulator image allows `adb root`.
#    It also re-arms the daily alarms, so schedule_times is cleared on the emulator.
#  - The CSV (target_backup_<time>.csv) is written to Downloads when the run ends or is
#    stopped with "Stop & Flush Data".
#
# The engine always hands the app ONE batch at a time (one pincode, a few PRIDs): profile_set_run_list
# writes that batch into the "full" buckets and the receiver runs it. Work items are "pincode:prid".

MC_PREFS=""      # settings file, found in the installed APK (mc_discover)
MC_RECEIVER=""   # run receiver class, found in the installed APK (mc_discover)
MC_FIELDS="${CRAWLER_FIELDS:-Title, Pack Size, Selling Price, MRP, Discount, Delivery Time, Stock Status}"
PIDS_DIR="${PIDS_DIR:-$REPO_ROOT/pids}"
CRAWLER_STOP_TEXT="${CRAWLER_STOP_TEXT:-Stop & Flush}"
PREFS_PY=(python3 "$REPO_ROOT/scripts/crawler_prefs.py")
MERGE_PY=(python3 "$REPO_ROOT/scripts/crawl_merge.py")

mc_root() {
  if [ "$(ashell id -u)" = "0" ]; then return 0; fi
  log "Switching adbd to root (needed to trigger the crawler's run receiver)..."
  adbs root >/dev/null 2>&1 || true
  sleep 2
  timeout 60 adb -s "$ANDROID_SERIAL" wait-for-device || die "Emulator did not come back after adb root."
  wait_responsive 120 || die "Emulator did not respond after adb root."
  sleep 3
  [ "$(ashell id -u)" = "0" ] || die "adb root is not available on this system image (use a google_apis image, not google_apis_playstore)."
}

# Find the settings file name and the run receiver in the installed crawler APK, so neither
# name has to be written down in this (public) repo.
mc_discover() {
  [ -n "$MC_PREFS" ] && [ -n "$MC_RECEIVER" ] && return 0
  local apk="$STATE_DIR/crawler_installed.apk" path found
  path="$(ashell pm path "$CRAWLER_PACKAGE" | head -1 | sed 's/^package://')"
  [ -n "$path" ] || die "Could not find the installed crawler APK on the emulator."
  adbs pull "$path" "$apk" >/dev/null 2>&1 || die "Could not pull the crawler APK from the emulator."
  found="$(python3 -I - "$apk" "$CRAWLER_PACKAGE" <<'PY'
import re, sys, zipfile
apk, pkg = sys.argv[1], sys.argv[2]
prefs = recv = ""
with zipfile.ZipFile(apk) as z:
    for n in z.namelist():
        if n.endswith(".dex"):
            data = z.read(n)
            m = re.search(rb"[a-z0-9_]{3,40}_pid_storage", data)
            if m and not prefs:
                prefs = m.group(0).decode() + ".xml"
print(prefs)
PY
)"
  [ -n "$found" ] || die "Could not find the crawler's settings file name in its APK."
  MC_PREFS="shared_prefs/$found"
  MC_RECEIVER="$(ashell dumpsys package "$CRAWLER_PACKAGE" | grep -oE '[A-Za-z0-9_.$]+CrawlAlarmReceiver' | head -1)"
  [ -n "$MC_RECEIVER" ] || die "Could not find the crawler's run receiver."
}

mc_pull_prefs() {
  mc_discover
  adbs exec-out run-as "$CRAWLER_PACKAGE" cat "$MC_PREFS" > "$1" 2>/dev/null || : > "$1"
  grep -q '<map' "$1" || : > "$1"
}

mc_push_prefs() {
  mc_discover
  # The emulator can drop off adb for a moment (e.g. right after adbd restarts as root);
  # wait for it to come back and retry instead of failing the whole attempt.
  local file="$1" tmp="/data/local/tmp/mc_prefs.xml" try
  for try in 1 2 3; do
    timeout 60 adb -s "$ANDROID_SERIAL" wait-for-device >/dev/null 2>&1 || true
    if adbs push "$file" "$tmp" >/dev/null 2>&1 \
       && adbs shell chmod 644 "$tmp" >/dev/null 2>&1 \
       && adbs shell "run-as $CRAWLER_PACKAGE sh -c 'mkdir -p shared_prefs && cp $tmp $MC_PREFS && chmod 660 $MC_PREFS'" >/dev/null 2>&1; then
      adbs shell rm -f "$tmp" >/dev/null 2>&1 || true
      return 0
    fi
    warn "Could not write the crawler's settings (try $try/3); waiting for the emulator..."
    sleep $(( try * 3 ))
    wait_responsive 60 || break
  done
  die "Could not write the crawler's settings (the emulator is not responding)."
}

# Write the settings the app needs for one list of work items ("pincode:prid" lines):
# its pincodes and PRIDs go into the "full" buckets, which the run receiver crawls.
mc_write_settings() {
  local items="$1" cur="$STATE_DIR/mc_prefs_current.xml" new="$STATE_DIR/mc_prefs_new.xml"
  local pins="$STATE_DIR/mc_pins.txt" prids="$STATE_DIR/mc_prids.txt" args=()
  cut -d: -f1 "$items" | awk 'NF && !s[$0]++' > "$pins"
  cut -d: -f2 "$items" | awk 'NF && !s[$0]++' > "$prids"
  [ -s "$pins" ] && [ -s "$prids" ] || die "The work list has no pincode:PRID items."
  args+=(--set-file "saved_pincodes_full=$pins" --set-file "saved_prids_full=$prids")
  args+=(--set "saved_fields=$MC_FIELDS")
  if [ "${CRAWLER_APP_UPLOADS:-0}" = 1 ]; then
    [ -n "${GSHEETS_WEBHOOK_URL:-}" ] || die "CRAWLER_APP_UPLOADS=1 needs the GSHEETS_WEBHOOK_URL secret."
    args+=(--set "sheet_url=$GSHEETS_WEBHOOK_URL")
  else
    args+=(--set "sheet_url=")
  fi
  args+=(--bool "schedule_enabled=false" --set "schedule_times=")
  mc_pull_prefs "$cur"
  "${PREFS_PY[@]}" apply "$cur" "$new" "${args[@]}"
  mc_push_prefs "$new"
  MC_PID_COUNT="$(grep -c . "$items" || true)"
  MC_PIN_COUNT="$(grep -c . "$pins" || true)"
}

# Put the emulator's GPS at the pincode being crawled. Coordinates come from the private
# repo (pincode_gps.txt: "pincode latitude longitude"). A pincode without an entry is left alone.
mc_set_gps() {
  local items="${1:-$STATE_DIR/mc_current_batch.txt}" table="$STATE_DIR/pincode_gps.txt" pin lat lon
  [ -s "$items" ] || return 0
  [ -s "$table" ] || table="$PIDS_DIR/pincode_gps.txt"
  [ -s "$table" ] || return 0
  pin="$(head -1 "$items" | cut -d: -f1)"
  read -r lat lon < <(awk -v p="$pin" '$1==p{print $2, $3; exit}' "$table") || return 0
  [ -n "${lon:-}" ] || return 0
  adbs shell cmd location set-location-enabled true >/dev/null 2>&1 || true
  adbs emu geo fix "$lon" "$lat" >/dev/null 2>&1 || warn "Could not set GPS location"
}
profile_tick() { mc_set_gps; }

# Called with the crawler's service disabled. Builds the list of work items for this run and
# writes the first settings (turns off the app's own upload unless CRAWLER_APP_UPLOADS=1,
# and its daily alarms).
profile_prepare() {
  local list="$STATE_DIR/mc_run_list.txt"
  mc_root
  adbs shell am force-stop "$CRAWLER_PACKAGE" >/dev/null 2>&1 || true
  if [ -s "$PIDS_DIR/$CRAWL_MODE.txt" ]; then
    # CI: fetch_pids.sh already wrote this machine's share ("pincode:prid" per line).
    cp "$PIDS_DIR/$CRAWL_MODE.txt" "$list"
  else
    # Codespace: build pincodes x PRIDs from pids/prids_<mode>.txt and pids/pincodes_<mode>.txt.
    "${MERGE_PY[@]}" cross "$PIDS_DIR/prids_$CRAWL_MODE.txt" "$PIDS_DIR/pincodes_$CRAWL_MODE.txt" "$list" > /dev/null
  fi
  [ -s "$list" ] || die "Nothing to crawl. Add PRIDs and pincodes to pids/prids_$CRAWL_MODE.txt and pids/pincodes_$CRAWL_MODE.txt (one per line)."
  cp "$list" "$STATE_DIR/mc_current_batch.txt"
  mc_set_gps
  mc_write_settings "$list"
  log "Crawler settings written: $MC_PID_COUNT items over $MC_PIN_COUNT pincode(s) ($CRAWL_MODE), app upload $([ "${CRAWLER_APP_UPLOADS:-0}" = 1 ] && echo ON || echo OFF), daily alarms OFF."
}

profile_trigger() {
  local comp attempt
  for _ in $(seq 1 20); do
    ashell dumpsys accessibility | grep -q "${CRAWLER_SERVICE##*/}" && break
    sleep 1
  done
  for attempt in 1 2; do
    # Go Home first so "the target app in front" really means the crawler opened it.
    adbs shell input keyevent KEYCODE_HOME >/dev/null 2>&1 || true
    sleep 2
    log "Starting crawl through ${CRAWLER_PACKAGE}/${MC_RECEIVER} (attempt $attempt)..."
    adbs shell am broadcast -n "${CRAWLER_PACKAGE}/${MC_RECEIVER}" >/dev/null || die "Broadcast to the crawler failed."
    for _ in $(seq 1 30); do
      sleep 1
      comp="$(focused_component)"
      [[ "$comp" == "$TARGET_PKG/"* ]] && { log "Crawler opened the target app; crawl is running ($MC_PID_COUNT items)."; return 0; }
    done
    warn "the target app did not open within 30s; the service may not be connected yet."
    sleep 5
  done
  die "The crawl did not start. Run ./scripts/debug_screen.sh and check that the crawler's AccessibilityService is ON."
}

# Stall or timeout: press "Stop & Flush Data" so the app writes the CSV it has so far.
profile_stop() {
  local xy dump="$STATE_DIR/stop_dump.xml"
  log "Stopping the crawler with \"$CRAWLER_STOP_TEXT\" so it saves its CSV..."
  adbs shell monkey -p "$CRAWLER_PACKAGE" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1 || true
  sleep 4
  adbs shell uiautomator dump /sdcard/stop_dump.xml >/dev/null 2>&1 || true
  adbs pull /sdcard/stop_dump.xml "$dump" >/dev/null 2>&1 || true
  if xy="$("${PREFS_PY[@]}" tap-target "$dump" "$CRAWLER_STOP_TEXT" 2>/dev/null)"; then
    # shellcheck disable=SC2086
    adbs shell input tap $xy
    sleep 20
  else
    warn "Could not find the \"$CRAWLER_STOP_TEXT\" button; the CSV may be missing."
  fi
}

# Nothing to put back: every batch rewrites the buckets.
profile_finish() { return 0; }

# Path of the work list the current run uses (written by profile_prepare).
profile_run_list() { printf '%s' "$STATE_DIR/mc_run_list.txt"; }

# Replace the batch the crawler runs. Crawler must not be running.
profile_set_run_list() {
  local list="$1"
  set_accessibility "$CRAWLER_SERVICE" 0
  adbs shell am force-stop "$CRAWLER_PACKAGE" >/dev/null 2>&1 || true
  mc_write_settings "$list"
  cp "$list" "$STATE_DIR/mc_current_batch.txt"
  mc_set_gps
  relaunch_target
}
