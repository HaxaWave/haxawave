#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# build_card.sh BASE.img KERNEL_OUT OUT.img [--sdr SDR_OUT | --no-sdr] [--lg-sim-unlock] [--ssh] [--no-fetch-fw] [--fw-cache DIR] [--extra-tree DIR]
#                 [--ssh-key FILE]... [--autologin] [--no-lock] [--user NAME]   (no root, nothing is mounted)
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
#   the modem firmware images the owner can take (nura/card/fetch_firmware.py: the Wileyfox's from the Internet Archive, the LG's
#          V10z from lgrom.com with the owner's own browser; only the modem partition, ~30 MB each, checked against
#          firmware_table.json) are tried first and, when they are in the cache, put on the card in /var/lib/qcom-sdr/fw/KEY/.
#          A failure (no network, a daily limit, no browser) does not stop the build: that card simply has no image of its own,
#          and a phone that holds a known firmware itself uses that one (qcom-sdr-fw-fetch on the phone). No firmware is distributed.
#   --no-fetch-fw: do not try to fetch; images already in the cache are still put on the card.  --fw-cache DIR: the cache
#          (default ${NURA_FW_CACHE:-~/.cache/nura/fw}).  --fw-keys "KEY KEY": which images to fetch (default: every one with a source)
#   --extra-tree DIR: a directory of files to put on the root partition as they are (DIR/usr/local/bin/x -> /usr/local/bin/x; the
#          modes are kept, the owner is root): the owner's own programs, which do not belong to this repository.
#   --ssh: sshd starts at boot (the image has it off until it is switched on in the phone's settings; for working without a
#          screen. The password of the image is public: use it on a network you trust)
#   --ssh-key FILE: the public key FILE may log in as the user over ssh (repeat for more keys): the keys go to /etc/ssh/authorized_keys.d/USER,
#          sshd starts at boot (as with --ssh) and the password login is OFF (only the keys). Without this option the image's password login stays
#   --autologin: greetd starts the phone's session (phosh-session) for the user at boot, without the greeter's login
#   --no-lock: no lock screen (the screen is never locked, Phosh starts unlocked): a dconf set "no-lock" and a drop-in of Phosh's unit
#   --user NAME: the user of the session for --autologin and --ssh-key (default "user", the one of the Nura image)
#   --extra-tree also gets what the files need to work: a sudoers file gets mode 440 (sudo ignores other modes), a stale icon cache is
#          removed when the tree brings icons (GTK then reads the icon directories), and a warning is printed for a desktop entry without
#          X-Purism-FormFactor (Phosh hides such an application from its app grid).
# The result is checked part by part. Nothing is written to a card here: write_sd.sh does that, with the owner's consent.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); NURA=$(cd "$HERE/.." && pwd)
BASE=$(readlink -f "${1:?usage: build_card.sh BASE.img KERNEL_OUT OUT.img [--sdr SDR_OUT | --no-sdr] [--lg-sim-unlock] [--ssh]}")
K=$(readlink -f "${2:?}"); OUT=${3:?}; shift 3
SSH=0; UNLOCK=0; AUTOLOGIN=0; NOLOCK=0; CUSER=user; KEYS=(); SDR=${TMPDIR:-/tmp}/modem-fw-build/sdr; NOSDR=0; FETCHFW=1; FWKEYS=""; EXTRA=""
export NURA_FW_CACHE=${NURA_FW_CACHE:-$HOME/.cache/nura/fw}
while [ $# -gt 0 ]; do
  case "$1" in --ssh) SSH=1; shift ;; --lg-sim-unlock) UNLOCK=1; shift ;; --sdr) SDR=$2; shift 2 ;; --no-sdr) NOSDR=1; shift ;;
    --no-fetch-fw) FETCHFW=0; shift ;; --fw-cache) NURA_FW_CACHE=$(readlink -m "$2"); export NURA_FW_CACHE; shift 2 ;; --fw-keys) FWKEYS=$2; shift 2 ;; --extra-tree) EXTRA=$(readlink -f "$2"); [ -d "$EXTRA" ] || { echo "$2 is not a directory"; exit 1; }; shift 2 ;;
    --autologin) AUTOLOGIN=1; shift ;; --no-lock) NOLOCK=1; shift ;; --user) CUSER=$2; shift 2 ;;
    --ssh-key) [ -s "$2" ] && ssh-keygen -l -f "$2" >/dev/null 2>&1 || { echo "$2 is not a public key file"; exit 1; }; KEYS+=("$(readlink -f "$2")"); SSH=1; shift 2 ;;
    *) echo "unknown option $1"; exit 1 ;; esac
done
REL=$(cat "$K/kernelrelease")
if [ "$NOSDR" = 0 ]; then
  for f in dsp_blobs.bin wtr_luts.bin sdrd sample_server; do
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
install -m 644 "$SDR/dsp_blobs.bin" "$SDR/wtr_luts.bin" "$S/usr/lib/sdr/"
install -m 755 "$SDR/sdrd" "$SDR/sample_server" "$S/usr/lib/sdr/"
install -m 755 "$REPO/hotpatch/hotpatch-apply" "$S/usr/local/bin/hotpatch-apply"
install -m 644 "$REPO/sdr/sdr-sdrd.service" "$S/etc/systemd/system/sdr-sdrd.service"
for m in "$REPO"/hotpatch/manifests/*/; do cp -a "$m" "$S/usr/lib/hotpatch/$(basename "$m")"; done
fi
# the modem firmware images of the owner's phones: fetched (failure is not fatal) and taken from the cache
FW=$T/fw; mkdir -p "$FW"
if [ "$FETCHFW" = 1 ]; then
  [ -n "$FWKEYS" ] || FWKEYS=$(python3 "$HERE/fetch_firmware.py" keys --public)
  echo "== firmware images: $(echo $FWKEYS) (cache $NURA_FW_CACHE)"
  for k in $FWKEYS; do python3 "$HERE/fetch_firmware.py" fetch "$k" || echo "!! $k not fetched: the card is made without it (nothing stops)"; done
fi
NFW=0
for k in $(python3 "$HERE/fetch_firmware.py" keys); do
  if d=$(python3 "$HERE/fetch_firmware.py" path "$k"); then mkdir -p "$FW/$k"; cp "$d"/modem.* "$d"/mba.mbn "$d"/SOURCE.txt "$FW/$k/" 2>/dev/null; chmod 700 "$FW/$k"; NFW=$((NFW + 1)); echo "   on the card: $k"; fi
done
[ "$NFW" -gt 0 ] || echo "   no firmware image on this card (a phone that holds a known firmware uses its own; see nura/card/README.md)"
OPS=(--tree "$T/mods/$REL:/usr/lib/modules/$REL"
     --link ../nura-grow-root.service:/etc/systemd/system/multi-user.target.wants/nura-grow-root.service
     --tree "$T/rootfs:/" --tree "$HERE/overlay:/"
     --file "$T/cmdline/50-nura-card.conf:/etc/kernel-cmdline.d/50-nura-card.conf"
     --link ../nura-board.service:/etc/systemd/system/sysinit.target.wants/nura-board.service
     --link ../sdr-tty-closing-wait.service:/etc/systemd/system/multi-user.target.wants/sdr-tty-closing-wait.service
     # a unit of the image that fails at every boot, masked: the socket of PipeWire's PulseAudio has no service (the image runs PulseAudio)
     --link /dev/null:/etc/systemd/user/pipewire-pulse.socket)
OPS+=(--file "$HERE/firmware_table.json:/usr/share/nura/firmware_table.json")
[ "$NFW" = 0 ] || OPS+=(--tree "$FW:/var/lib/qcom-sdr/fw")
[ "$NOSDR" = 1 ] || OPS+=(--tree "$S:/" --link ../sdr-sdrd.service:/etc/systemd/system/multi-user.target.wants/sdr-sdrd.service)
[ "$SSH" = 0 ] || OPS+=(--link /usr/lib/systemd/system/sshd.service:/etc/systemd/system/multi-user.target.wants/sshd.service)
# The SIM lock of the LG Leon: the tool is on every card (it is the phone's own firmware that is patched, on the phone); with
# --lg-sim-unlock the unit of the first boot (nura/lg-leon/overlay) makes and selects the unlocked image
OPS+=(--tree "$NURA/lg-leon/sim-unlock:/usr/lib/lg-sim-unlock" --file "$REPO/firmware/pil_split.py:/usr/lib/lg-sim-unlock/pil_split.py")
[ "$UNLOCK" = 0 ] || OPS+=(--link /etc/systemd/system/nura-lg-sim-unlock.service:/etc/systemd/system/multi-user.target.wants/nura-lg-sim-unlock.service)
# the session of the owner: what the image of the base has is read from the base and changed here (nothing is guessed)
CF=$T/cfg; mkdir -p "$CF"; BASEFS="$BASE?offset=$((P2START * 512))"
base_file() { debugfs -R "cat $1" "$BASEFS" 2>/dev/null; }
if [ "$AUTOLOGIN" = 1 ]; then
  base_file /etc/phrog/greetd-config.toml > "$CF/greetd-config.toml"
  grep -q '^\[default_session\]' "$CF/greetd-config.toml" || { echo "the base has no /etc/phrog/greetd-config.toml: --autologin does not know this greeter"; exit 1; }
  if grep -q '^\[initial_session\]' "$CF/greetd-config.toml"; then echo "   autologin: the base has an initial_session already: left as it is"
  else printf '\n[initial_session]\ncommand = "phosh-session"\nuser = "%s"\n' "$CUSER" >> "$CF/greetd-config.toml"; echo "   autologin: phosh-session for $CUSER"; fi
  OPS+=(--file "$CF/greetd-config.toml:/etc/phrog/greetd-config.toml")
fi
if [ "$NOLOCK" = 1 ]; then
  base_file /usr/lib/systemd/user/mobi.phosh.Shell.service | grep -q '^ExecStart=/usr/libexec/phosh$' || { echo "the base's mobi.phosh.Shell.service does not start /usr/libexec/phosh: --no-lock does not know this Phosh"; exit 1; }
  mkdir -p "$CF/nolock"; printf '[Service]\nExecStart=\nExecStart=/usr/libexec/phosh --unlocked\n' > "$CF/nolock/unlocked.conf"
  printf 'no-lock\n' > "$CF/dconf-extra"
  OPS+=(--file "$CF/nolock/unlocked.conf:/etc/systemd/user/mobi.phosh.Shell.service.d/unlocked.conf" --file "$CF/dconf-extra:/etc/nura/dconf-extra")
  echo "   no lock screen: dconf set no-lock + Phosh --unlocked"
fi
if [ "${#KEYS[@]}" -gt 0 ]; then
  cat "${KEYS[@]}" > "$CF/authorized_keys"
  printf '%s\n' '# Written by build_card.sh --ssh-key: the keys of /etc/ssh/authorized_keys.d/USER (root owns them, the user cannot change them) and no passwords' \
    'AuthorizedKeysFile /etc/ssh/authorized_keys.d/%u .ssh/authorized_keys' 'PubkeyAuthentication yes' 'PasswordAuthentication no' \
    'KbdInteractiveAuthentication no' 'AuthenticationMethods publickey' > "$CF/10-nura-keys-only.conf"
  base_file /etc/ssh/sshd_config | grep -qE '^Include +/etc/ssh/sshd_config.d/\*\.conf' || { echo "the base's sshd_config does not include sshd_config.d: --ssh-key would not turn the passwords off"; exit 1; }
  OPS+=(--file "$CF/authorized_keys:/etc/ssh/authorized_keys.d/$CUSER" --file "$CF/10-nura-keys-only.conf:/etc/ssh/sshd_config.d/10-nura-keys-only.conf")
  echo "   ssh: ${#KEYS[@]} key(s) for $CUSER, passwords off"
fi
# what only one board needs (nura/<board>/overlay): its units say which phone they are for (ConditionFirmware)
for o in "$NURA"/*/overlay; do [ "$o" = "$HERE/overlay" ] || [ ! -d "$o" ] || OPS+=(--tree "$o:/"); done
if [ -n "$EXTRA" ]; then
  OPS+=(--tree "$EXTRA:/")
  for f in "$EXTRA"/etc/sudoers.d/*; do [ -f "$f" ] || continue; OPS+=(--chmod "f0440:/etc/sudoers.d/$(basename "$f")")
    ! command -v visudo >/dev/null || visudo -c -q -f "$f" || { echo "$f is not a valid sudoers file"; exit 1; }; done
  [ ! -d "$EXTRA/usr/share/icons/hicolor" ] || [ -e "$EXTRA/usr/share/icons/hicolor/icon-theme.cache" ] || OPS+=(--rm /usr/share/icons/hicolor/icon-theme.cache)
  for f in "$EXTRA"/usr/share/applications/*.desktop; do [ -f "$f" ] || continue
    grep -q '^X-Purism-FormFactor=' "$f" || echo "!! $(basename "$f"): no X-Purism-FormFactor=Workstation;Mobile; - Phosh will not show it in the app grid"; done
fi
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
