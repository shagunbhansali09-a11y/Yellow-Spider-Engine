#!/usr/bin/env bash
# Create a fresh AVD (same settings as the Codespace image). Used on the very first run, when
# no saved emulator exists yet, so nobody has to prepare one by hand.
set -euo pipefail
# shellcheck source=scripts/_common.sh
source "$(dirname "$0")/_common.sh"

AVD_ROOT="${ANDROID_AVD_HOME:-$HOME/.android/avd}"
IMG="${SYSTEM_IMAGE:-system-images;android-35;google_apis;x86_64}"
export ANDROID_SDK_ROOT="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-/opt/android-sdk}}"
# avdmanager only sees the system images of the SDK it lives in, so prefer that SDK's own copy.
AVDM="$ANDROID_SDK_ROOT/cmdline-tools/latest/bin/avdmanager"
[ -x "$AVDM" ] || AVDM="$(command -v avdmanager || true)"
[ -n "$AVDM" ] || AVDM=/usr/local/lib/android/sdk/cmdline-tools/latest/bin/avdmanager
[ -x "$AVDM" ] || die "avdmanager not found."

mkdir -p "$AVD_ROOT"
log "Creating a fresh emulator ($AVD_NAME)..."
echo no | "$AVDM" create avd --force -n "$AVD_NAME" -k "$IMG" -d "${AVD_DEVICE:-pixel_6}" >/dev/null
CFG="$AVD_ROOT/$AVD_NAME.avd/config.ini"
[ -f "$CFG" ] || die "The new AVD has no config.ini."
sed -i -E '/^(hw\.ramSize|disk\.dataPartition\.size|hw\.keyboard|hw\.cpu\.ncore|hw\.gpu\.enabled|hw\.gpu\.mode|vm\.heapSize|hw\.audioInput|hw\.audioOutput|hw\.camera\.back|hw\.camera\.front)=/d' "$CFG"
want=$(( $(nproc) > 4 ? 4 : $(nproc) ))
printf '%s\n' "hw.ramSize=4096" "disk.dataPartition.size=8G" "hw.keyboard=yes" "hw.cpu.ncore=$want" \
  "hw.gpu.enabled=yes" "hw.gpu.mode=swiftshader_indirect" "vm.heapSize=512" "hw.audioInput=no" \
  "hw.audioOutput=no" "hw.camera.back=none" "hw.camera.front=none" >> "$CFG"
log "Fresh emulator ready."
