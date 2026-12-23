#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# write_sd.sh IMAGE DEVICE EXPECTED_SECTORS   - writes the image to an SD card in the COMPUTER (not to the phone).
#
# The owner's consent is needed for this write (it overwrites the whole card). Safeguards, none of them optional:
#  - DEVICE must be a block device (not a file, not a directory) of the type SD, its size in 512 B sectors must be
#    EXPECTED_SECTORS (read it from `cat /sys/block/<dev>/size` of the card you mean, before inserting any other disk),
#  - no partition of it may be mounted, the image must fit,
#  - after the write the card is read back and compared with the image (md5).
# In an LXC/incus container a /dev/mmcblk0 that is bind-mounted by the host must NOT be unmounted: below it there is only an
# empty file layer, and the write would go to a file in the computer's memory (that is why the type check is there).
set -u
IMG=${1:?usage: write_sd.sh IMAGE DEVICE EXPECTED_SECTORS}; DEV=${2:?}; WANT=${3:?}
kind=$(stat -c %F "$DEV" 2>/dev/null)
[ "$kind" = "block special file" ] || { echo "$DEV is not a block device (${kind:-missing}) - nothing written"; exit 1; }
name=$(basename "$DEV")
sec=$(cat "/sys/block/$name/size" 2>/dev/null); typ=$(cat "/sys/block/$name/device/type" 2>/dev/null)
if [ "$sec" != "$WANT" ] || [ "$typ" != "SD" ]; then
    echo "NOT THE CARD (sectors=$sec, type=$typ; expected $WANT, SD) - nothing written"; exit 1
fi
isize=$(stat -c %s "$IMG")
[ "$isize" -le $((sec * 512)) ] || { echo "the image ($isize B) is larger than the card"; exit 1; }
if awk -v d="$DEV" 'index($1, d) == 1 && $1 != d {f=1; print "   " $0} END {exit !f}' /proc/mounts; then
    echo "a partition of the card is mounted - nothing written"; exit 1
fi
echo "card: $DEV  $sec sectors ($(( sec * 512 / 1073741824 )) GiB), type $typ; image $IMG ($isize B)"
echo "first 1 MiB of the card before: md5 $(sudo -n dd if="$DEV" bs=1M count=1 status=none 2>/dev/null | md5sum | cut -c1-12)"
isum=$(md5sum "$IMG" | cut -c1-32)
echo "[$(date +%T)] WRITE $IMG -> $DEV"
sudo -n dd if="$IMG" of="$DEV" bs=4M conv=fsync status=none; rc=$?
[ "$rc" = 0 ] || { echo "WRITE FAILED (dd $rc) - do not use the card"; exit 1; }
rsum=$(sudo -n head -c "$isize" "$DEV" | md5sum | cut -c1-32)
if [ "$rsum" = "$isum" ]; then echo "RESULT: OK - the card holds exactly the image (md5 $rsum)"; else echo "RESULT: DIFFERENT (card $rsum, image $isum) - do not use the card"; exit 1; fi
