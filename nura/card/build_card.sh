#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# build_card.sh BASE.img KERNEL_OUT OUT.img [--sdr SDR_OUT | --no-sdr] [--lg-sim-unlock] [--ssh]   (OFFLINE, no root, nothing is mounted)
#
# One card for every phone of this repository, from a Nura image and the kernel build of nura/kernel:
#   boot partition   our kernel + initramfs + the device trees of every board + "stock" (the image's kernel: the way back)
#   root partition   the image's own, plus: /usr/lib/modules/<release> (all our modules), the project's scripts and
#                    services (nura/rootfs), the board selection (nura/card/overlay), what one board needs
#                    (nura/<board>/overlay), the UUIDs of the card for the kernel command line.
#                    NO EFS: the card is universal and holds nothing private. The first time it runs in a phone it has not
#                    seen, nura-efs copies that phone's own EFS (read only) to the card, one directory per phone.
#   the sample stream is on the card from the first boot (--no-sdr: without it): sdrd,
#          sample_server, the DSP programs, hotpatch-apply and the hotpatch manifests of every supported phone
#          (hotpatch/manifests/*: hotpatch-apply picks the one that matches the modem firmware), sdr-sdrd.service enabled.
#   --sdr SDR_OUT: the output of sdr/build.sh (default: ${TMPDIR:-/tmp}/modem-fw-build/sdr, the default WORKDIR of firmware/build.sh)
#   the root partition is grown to the whole card at the first boot (nura-grow-root.service)
#   --lg-sim-unlock: the SIM lock of the LG Leon is off from the first boot: a unit of the first boot makes the unlocked modem
#          image from the phone's own firmware (nura/lg-leon/sim-unlock; nothing of LG's is in the image) and the modem starts from it
#   --ssh: sshd starts at boot (the image has it off until it is switched on in the phone's settings; for working without a
#          screen. The password of the image is public: use it on a network you trust)
# The result is checked part by part. Nothing is written to a card here: write_sd.sh does that, with the owner's consent.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); NURA=$(cd "$HERE/.." && pwd)
BASE=$(readlink -f "${1:?usage: build_card.sh BASE.img KERNEL_OUT OUT.img [--sdr SDR_OUT | --no-sdr] [--lg-sim-unlock] [--ssh]}")
K=$(readlink -f "${2:?}"); OUT=${3:?}; shift 3
SSH=0; UNLOCK=0; SDR=${TMPDIR:-/tmp}/modem-fw-build/sdr; NOSDR=0
while [ $# -gt 0 ]; do
  case "$1" in --ssh) SSH=1; shift ;; --lg-sim-unlock) UNLOCK=1; shift ;; --sdr) SDR=$2; shift 2 ;; --no-sdr) NOSDR=1; shift ;; *) echo "unknown option $1"; exit 1 ;; esac
done
REL=$(cat "$K/kernelrelease")
if [ "$NOSDR" = 0 ]; then
  for f in dsp_blobs.bin wtr_luts.bin ccs_tune.bin sdrd sample_server; do
    [ -s "$SDR/$f" ] || { echo "$SDR/$f not found: run firmware/build.sh and sdr/build.sh (the card carries the sample stream), give --sdr DIR, or --no-sdr"; exit 1; }
  done
  SDR=$(readlink -f "$SDR")
fi
REPO=$(cd "$NURA/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT

read -r P1START P1SECT P2START < <(python3 - "$BASE" <<'PY'
import struct, sys
mbr = open(sys.argv[1], 'rb').read(512)
assert mbr[510:512] == b'\x55\xaa', 'no MBR'
a = struct.unpack('<II', mbr[446 + 8:446 + 16]); b = struct.unpack('<I', mbr[462 + 8:462 + 12])
print(a[0], a[1], b[0])
PY
)
echo "== 1/4 boot partition"
bash "$HERE/make_boot_dir.sh" "$K" "$BASE" "$T/boot" > "$T/boot.log"; tail -n +1 "$T/boot.log" | grep -E "^image:|initramfs-" | cut -c1-170
bash "$HERE/build_boot_partition.sh" "$T/boot" "$T/p1.img" $((P1SECT / 2048)) | grep -E "UUID|read back|clean|/ files"
[ "$(stat -c %s "$T/p1.img")" = "$((P1SECT * 512))" ] || { echo "the boot partition has not the size of partition 1 of the image"; exit 1; }

echo "== 2/4 the image and its boot partition"
cp "$BASE" "$OUT"
dd if="$T/p1.img" of="$OUT" bs=512 seek="$P1START" conv=notrunc status=none

echo "== 3/4 the root partition"
mkdir -p "$T/mods" && tar -xzf "$K/modules-$REL.tar.gz" -C "$T/mods"
ROOT_UUID=$(cat "$T/boot.root_uuid"); BOOT_UUID=$(cat "$T/boot.boot_uuid")
mkdir -p "$T/cmdline"; printf 'pmos_boot_uuid=%s pmos_root_uuid=%s\n' "$BOOT_UUID" "$ROOT_UUID" > "$T/cmdline/50-nura-card.conf"
# the project's files; the blacklist of the audio modules is installed DISABLED (sound works; nura-audio off blacklists them)
cp -a "$NURA/rootfs" "$T/rootfs"
mv "$T/rootfs/etc/modprobe.d/blacklist-audio-unstable.conf" "$T/rootfs/etc/modprobe.d/blacklist-audio-unstable.conf.disabled"
S=$T/sdr; mkdir -p "$S"
if [ "$NOSDR" = 0 ]; then
# the sample stream (what sdr/install.sh puts on a phone) and the hotpatch manifest of every phone
mkdir -p "$S/usr/lib/sdr" "$S/usr/lib/hotpatch" "$S/usr/local/bin" "$S/etc/systemd/system"
install -m 644 "$SDR/dsp_blobs.bin" "$SDR/wtr_luts.bin" "$SDR/ccs_tune.bin" "$S/usr/lib/sdr/"
install -m 755 "$SDR/sdrd" "$SDR/sample_server" "$S/usr/lib/sdr/"
install -m 755 "$REPO/hotpatch/hotpatch-apply" "$S/usr/local/bin/hotpatch-apply"
install -m 644 "$REPO/sdr/sdr-sdrd.service" "$S/etc/systemd/system/sdr-sdrd.service"
for m in "$REPO"/hotpatch/manifests/*/; do cp -a "$m" "$S/usr/lib/hotpatch/$(basename "$m")"; done
fi
OPS=(--tree "$T/mods/$REL:/usr/lib/modules/$REL"
     --link ../nura-grow-root.service:/etc/systemd/system/multi-user.target.wants/nura-grow-root.service
     --tree "$T/rootfs:/" --tree "$HERE/overlay:/"
     --file "$T/cmdline/50-nura-card.conf:/etc/kernel-cmdline.d/50-nura-card.conf"
     --link ../nura-board.service:/etc/systemd/system/sysinit.target.wants/nura-board.service
     --link ../sdr-tty-closing-wait.service:/etc/systemd/system/multi-user.target.wants/sdr-tty-closing-wait.service
     # a unit of the image that fails at every boot, masked: the socket of PipeWire's PulseAudio has no service (the image runs PulseAudio)
     --link /dev/null:/etc/systemd/user/pipewire-pulse.socket)
[ "$NOSDR" = 1 ] || OPS+=(--tree "$S:/" --link ../sdr-sdrd.service:/etc/systemd/system/multi-user.target.wants/sdr-sdrd.service)
[ "$SSH" = 0 ] || OPS+=(--link /usr/lib/systemd/system/sshd.service:/etc/systemd/system/multi-user.target.wants/sshd.service)
# The SIM lock of the LG Leon: the tool is on every card (it is the phone's own firmware that is patched, on the phone); with
# --lg-sim-unlock the unit of the first boot (nura/lg-leon/overlay) makes and selects the unlocked image
OPS+=(--tree "$NURA/lg-leon/sim-unlock:/usr/lib/lg-sim-unlock" --file "$REPO/firmware/pil_split.py:/usr/lib/lg-sim-unlock/pil_split.py")
[ "$UNLOCK" = 0 ] || OPS+=(--link /etc/systemd/system/nura-lg-sim-unlock.service:/etc/systemd/system/multi-user.target.wants/nura-lg-sim-unlock.service)
# what only one board needs (nura/<board>/overlay): its units say which phone they are for (ConditionFirmware)
for o in "$NURA"/*/overlay; do [ "$o" = "$HERE/overlay" ] || [ ! -d "$o" ] || OPS+=(--tree "$o:/"); done
python3 "$HERE/bake_rootfs.py" "$OUT" $((P2START * 512)) "${OPS[@]}"

echo "== 4/4 check of the whole image"
fail=0
chk() { if [ "$2" = "$3" ]; then echo "ok  $1"; else echo "DIFFERENT $1"; fail=1; fi; }
m() { dd if="$1" bs=512 skip="$2" count="$3" status=none | md5sum | cut -c1-32; }
chk "partition table + gap (sectors 0..$((P1START - 1))) as in the image" "$(m "$OUT" 0 "$P1START")" "$(m "$BASE" 0 "$P1START")"
chk "boot partition == the one built" "$(m "$OUT" "$P1START" "$P1SECT")" "$(md5sum < "$T/p1.img" | cut -c1-32)"
e2fsck -fn "$OUT?offset=$((P1START * 512))" >/dev/null 2>&1 && echo "ok  e2fsck -fn of the boot partition" || { echo "PROBLEM e2fsck of the boot partition"; fail=1; }
e2fsck -fn "$OUT?offset=$((P2START * 512))" >/dev/null 2>&1 && echo "ok  e2fsck -fn of the root partition" || { echo "PROBLEM e2fsck of the root partition"; fail=1; }
[ $fail = 0 ] || { echo "do not use $OUT"; exit 1; }
ls -la "$OUT" | awk '{print $5" B", $9}'; sha256sum "$OUT"
