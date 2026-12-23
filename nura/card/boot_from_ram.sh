#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# boot_from_ram.sh [LK2ND_IMAGE]  - the quick way to try the card: start lk2nd from the computer's memory, write NOTHING to the phone.
#
# The phone's own bootloader (in fastboot mode) loads lk2nd-msm8916.img into RAM and runs it (`fastboot boot`); lk2nd then does
# what it does when it is installed: it looks for an extlinux.conf on the SD card, and the card boots (nura/card/README.md).
# Switch the phone off and on again, and it is back to what it was: nothing was changed in its memory.
#
# What it needs from the phone: a bootloader that is unlocked and accepts `fastboot boot` (many MSM8916 phones do; check yours
# with `fastboot oem device-info`). The LG Leon does not: its aboot has no usable fastboot (see nura/lg-leon/README.md).
#   1. put the card in the phone and switch it off
#   2. start the phone in fastboot mode (usually: power + volume down; the phone says "FASTBOOT"), connect it to this computer
#   3. run this script (only ONE phone may be connected)
#
# LK2ND_IMAGE: lk2nd-msm8916.img of release 23.1; without an argument it is looked for in the current directory and downloaded
# from https://github.com/msm8916-mainline/lk2nd/releases (its sha256 is checked: any other image is refused).
# Needs: fastboot, and curl for the download. Environment: FASTBOOT (the command, default fastboot).
set -eu
LK2ND_SHA256=8f5f788b45b96447517ff121f20841e6bfc95a5d7c4b48fdedb855d90f593144
URL=https://github.com/msm8916-mainline/lk2nd/releases/download/23.1/lk2nd-msm8916.img
FB=${FASTBOOT:-fastboot}
die() { echo "boot_from_ram: $*" >&2; exit 1; }
command -v "$FB" >/dev/null || die "$FB not found (Debian/Ubuntu: apt install fastboot)"

IMG=${1:-lk2nd-msm8916.img}
if [ ! -f "$IMG" ]; then
  [ $# -eq 0 ] || die "$IMG does not exist"
  command -v curl >/dev/null || die "no $IMG here and no curl to download it from $URL"
  echo "downloading lk2nd 23.1 ..."
  curl -fL --progress-bar -o "$IMG.part" "$URL" || { rm -f "$IMG.part"; die "the download failed: $URL"; }
  mv "$IMG.part" "$IMG"
fi
GOT=$(sha256sum "$IMG" | cut -d' ' -f1)
[ "$GOT" = "$LK2ND_SHA256" ] || die "$IMG is not lk2nd-msm8916 23.1 (sha256 $GOT): refusing"

n=$("$FB" devices 2>/dev/null | grep -c 'fastboot$' || true)
[ "$n" -ge 1 ] || die "no phone in fastboot mode (power + volume down on most phones; the card inserted, the USB cable connected)"
[ "$n" -eq 1 ] || die "$n phones in fastboot mode: connect only one"
if "$FB" getvar lk2nd:version 2>&1 | grep -q 'lk2nd:version: *[0-9A-Za-z]'; then
  die "this phone already runs lk2nd (it is its fastboot): just switch it off and on with the card inserted"
fi
echo "phone: $("$FB" getvar product 2>&1 | head -1)"
echo "starting lk2nd from RAM (nothing is written to the phone) ..."
"$FB" boot "$IMG" || die "the bootloader refused 'fastboot boot' (locked? this phone cannot be tried this way)"
cat << 'EOF'

lk2nd was started. If it finds the card it boots it in a few seconds (the first boot of a card takes minutes: the root partition
grows and the phone copies its own modem data); if it finds no card (not inserted, not seated, unreadable) it boots the phone's
own system instead: then the host name is not the card's (`wileyfox-swift` / `lg-leon` are) and the kernel sees no mmcblk1.
When the card is up:
  Wileyfox Swift   ssh user@172.16.42.1        LG Leon   ssh user@172.16.43.1       (password 147147)
Switch the phone off to go back to its own system; to do this again, start it in fastboot mode.
EOF
