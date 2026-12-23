#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_efs.sh - nura-efs on fake phones: a fake sysfs and partition files. Exit code 0 = every case behaved as it should.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); S=$HERE/../overlay/usr/local/sbin/nura-efs
X=$(mktemp -d); trap 'chmod -R u+w "$X" 2>/dev/null; rm -rf "$X"' EXIT; fail=0
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1"; echo "     got:  $2"; echo "     want: $3"; fail=1; fi; }

# phone NAME COMPAT CID SOC [TYPE]: a root tree holding one phone's eMMC (4 partitions with their own contents) and the card
phone() {
  local t=$X/$1; mkdir -p "$t/proc/device-tree" "$t/sys/block/mmcblk0/device" "$t/sys/devices/soc0" "$t/dev/disk/by-partlabel" "$t/var/lib/nura"
  printf '%s\0qcom,msm8916\0' "$2" > "$t/proc/device-tree/compatible"
  echo "${5:-MMC}" > "$t/sys/block/mmcblk0/device/type"; echo "$3" > "$t/sys/block/mmcblk0/device/cid"; echo "$4" > "$t/sys/devices/soc0/serial_number"
  local n=10; for p in modemst1 modemst2 fsc fsg; do
    n=$((n + 1)); head -c $((4096 * n)) /dev/urandom > "$t/dev/mmcblk0p$n"; chmod 444 "$t/dev/mmcblk0p$n"; ln -s "../../mmcblk0p$n" "$t/dev/disk/by-partlabel/$p"
  done
}
efs() { NURA_ROOT=$X/$1 NURA_WAIT=0 sh "$S" "${@:2}" 2>&1; }
dirs() { ls -d "$X/$1"/var/lib/nura/efs/*/* 2>/dev/null | sed "s|$X/$1||" | tr '\n' ' '; }

phone lg_a 'lg,c50' 11111111111111111111111111111111 2644893864
phone lg_b 'lg,c50' 22222222222222222222222222222222 1234567890    # another phone of the same model
phone wf   'longcheer,l8150' 33333333333333333333333333333333 555
SRC_BEFORE=$(cd "$X" && md5sum lg_a/dev/mmcblk0p* lg_b/dev/mmcblk0p* wf/dev/mmcblk0p* | md5sum)

out=$(efs lg_a ensure); d=$(echo "$out" | tail -n 1); u=$(basename "$d")
ck "first use: the path is /var/lib/nura/efs/<model>/<12 hex>" "$(echo "$d" | sed "s|$X/lg_a||; s|/[0-9a-f]\{12\}\$|/UNIT|")" "/var/lib/nura/efs/lg,c50/UNIT"
same=1; for p in "modemst1:modem_fs1" "modemst2:modem_fs2" "fsc:modem_fsc" "fsg:modem_fsg"; do cmp -s "$X/lg_a/dev/disk/by-partlabel/${p%%:*}" "$d/${p#*:}" || same=0; done
ck "the four files are copies of the phone's partitions" "$same" 1
ck "the files are 0600, the directories 0700" "$(stat -c %a "$d/modem_fs1") $(stat -c %a "$d") $(stat -c %a "$X/lg_a/var/lib/nura/efs")" "600 700 700"
ck "an owner file says whose it is" "$(sed -n 's/^unit=//p' "$d/owner")" "$u"
before=$(stat -c %Y "$d/modem_fs1" "$d/owner" | tr '\n' ' '); sleep 1
ck "the second boot finds it and copies nothing" "$(efs lg_a ensure | tail -n 1)|$(stat -c %Y "$d/modem_fs1" "$d/owner" | tr '\n' ' ')" "$d|$before"

# a card that is moved: the tree of phone A, but in phone B (the same model, another eMMC) - it must not use A's files
cp -a "$X/lg_a/var/lib/nura" "$X/lg_b/var/lib/" 
out=$(efs lg_b ensure); db=$(echo "$out" | tail -n 1)
ck "another phone of the same model gets its own directory" "$([ "$db" != "$d" ] && [ "$(basename "$db")" != "$u" ] && echo different)" different
ck "... made from ITS partitions, not the first phone's" "$(cmp -s "$X/lg_b/dev/disk/by-partlabel/fsg" "$db/modem_fsg" && ! cmp -s "$d/modem_fsg" "$db/modem_fsg" && echo yes)" yes
ck "the first phone's EFS is still there, untouched" "$(cmp -s "$X/lg_a/dev/disk/by-partlabel/fsg" "$X/lg_b/var/lib/nura/efs/lg,c50/$u/modem_fsg" && echo yes)" yes
ck "both are on the card, this phone is marked" "$(efs lg_b list | grep -c 'lg,c50')|$(efs lg_b list | grep -c 'this phone')" "2|1"

# a phone of another model
out=$(efs wf ensure); ck "another model: its own directory" "$(echo "$out" | tail -n 1 | sed "s|$X/wf||; s|/[0-9a-f]\{12\}\$|/UNIT|")" "/var/lib/nura/efs/longcheer,l8150/UNIT"

# refusals
phone sd 'lg,c50' 44444444444444444444444444444444 1 SD
ck "a partition on an SD card is refused" "$(efs sd ensure | grep -c 'not the phone.s internal eMMC')|$(dirs sd)" "1|"
phone nopart 'lg,c50' 55555555555555555555555555555555 1; rm "$X/nopart/dev/disk/by-partlabel/modemst1"
ck "no modem partitions: refused, nothing copied" "$(efs nopart ensure | grep -c 'no partition modemst1')|$(dirs nopart)" "1|"
cp -a "$X/lg_a" "$X/broken"; rm "$X/broken/var/lib/nura/efs/lg,c50/$u/modem_fsc"
ck "an incomplete directory is not silently overwritten" "$(efs broken ensure | grep -c 'incomplete')" 1
cp -a "$X/lg_a" "$X/moved"; sed -i 's/^unit=.*/unit=000000000000/' "$X/moved/var/lib/nura/efs/lg,c50/$u/owner"
ck "a directory whose owner file says another unit is refused" "$(efs moved ensure | grep -c 'does not belong')" 1
phone flaky 'lg,c50' 66666666666666666666666666666666 1
mkdir -p "$X/flakybin"; printf '#!/bin/sh\ncase "$1" in if=*modemst2*|if=*p12) head -c 8192 /dev/urandom > "${2#of=}" ;; *) exec /bin/dd "$@" ;; esac\n' > "$X/flakybin/dd"; chmod +x "$X/flakybin/dd"
ck "a partition that changes while it is read is not copied" "$(PATH=$X/flakybin:$PATH efs flaky ensure | grep -c 'changes while it is read')|$(ls -A "$X/flaky/var/lib/nura/efs/lg,c50" 2>/dev/null | wc -l)" "1|0"

# management
ck "forget refuses this phone" "$(efs lg_b forget "$(basename "$db")" | grep -c refusing)" 1
ck "forget removes another phone's EFS" "$(efs lg_b forget "$u" >/dev/null; dirs lg_b | grep -c "$u")" 0
before=$(efs lg_b status | grep -c 'on the card')
efs lg_b refresh >/dev/null
ck "refresh keeps the old copy and the next boot copies again" "$(ls "$X/lg_b/var/lib/nura/efs/lg,c50" | grep -c 'old-')|$(efs lg_b ensure >/dev/null; ls "$X/lg_b/var/lib/nura/efs/lg,c50" | grep -vc 'old-')" "1|1"
# the sources are never written: the partitions of the three phones are as they were
ck "the partitions are untouched by all of it" "$(cd "$X" && md5sum lg_a/dev/mmcblk0p* lg_b/dev/mmcblk0p* wf/dev/mmcblk0p* | md5sum)" "$SRC_BEFORE"
exit $fail
