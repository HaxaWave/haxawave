#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# readonly_props.sh - ONLY READS from the phone through adb: getprop, /proc, sysfs (QFPROM).
# It sends nothing to the phone, does not restart it, does not get root, does not open a partition.
# The phone: its adb serial in $LG_SERIAL. The results are written to the directory next to the script.
#
# adb sees this phone only when its USB mode is PTP ("Transfer photos"; USB 1004:631d = PTP + adb). An ANDROID_SERIAL left over from
# another project would point adb at another phone: it is unset for the calls below.
S=${LG_SERIAL:?set LG_SERIAL: the adb serial of the phone (adb devices -l); ANDROID_SERIAL may point at another phone}
OUT="$(cd "$(dirname "$0")" && pwd)"
A() { env -u ANDROID_SERIAL adb -s "$S" "$@"; }

st=$(A get-state 2>&1 | tail -1)
if [ "$st" != "device" ]; then
  echo "adb: state \"$st\" - stopped; nothing was done."
  echo "On the phone: Developer options -> USB debugging = on; USB mode = PTP (\"Transfer photos\")."
  exit 1
fi
echo "[$(date '+%F %T')] adb: device ($S)   USB: $(lsusb 2>/dev/null | grep -o 'ID 1004:[0-9a-f]*' | head -1)"

A shell getprop > "$OUT/getprop.txt" 2>&1
A shell 'cat /proc/version; echo; id' > "$OUT/proc_version_id.txt" 2>&1
A shell 'getenforce' > "$OUT/getenforce.txt" 2>&1
A shell 'ls -l /dev/block/platform/ /dev/block/platform/*/by-name/ 2>&1' > "$OUT/by_name.txt" 2>&1
A shell 'cat /proc/partitions' > "$OUT/proc_partitions.txt" 2>&1
A shell 'ls /sys/devices/platform/lge-qfprom/ 2>&1' > "$OUT/qfprom_nodes.txt" 2>&1
A shell 'cd /sys/devices/platform/lge-qfprom; for f in qfusing qfusing_verification antirollback sec_read hwstatus; do echo "$f=$(cat $f 2>&1)"; done' > "$OUT/qfprom.txt" 2>&1

echo
echo "=============== identity and software version ==============="
grep -E '^\[(ro\.product\.(brand|manufacturer|model|name|device|board)|ro\.build\.(display\.id|id|date|type|tags|fingerprint|version\.(release|sdk|codename|incremental|security_patch|baseband)))\]' "$OUT/getprop.txt"
echo
echo "=============== what the bootloader passed to the kernel (ro.boot.*), the modem, the USB mode ==============="
grep -E '^\[(ro\.boot\.|gsm\.version|ro\.baseband|ro\.bootloader|ro\.bootmode|sys\.boot_completed|persist\.sys\.usb\.config|sys\.usb\.config|init\.svc\.adbd)' "$OUT/getprop.txt"
echo
echo "=============== LG version markers (ro.lge.*) ==============="
grep -iE '^\[ro\.lge\..*(version|swver|build|fingerprint|carrier|country|operator|factory|hidden|kddi|sprint|verizon|att|tmobile)' "$OUT/getprop.txt"
echo
echo "=============== kernel / uid ==============="
cat "$OUT/proc_version_id.txt"
echo
echo "=============== SELinux ==============="
cat "$OUT/getenforce.txt"
echo
echo "=============== partitions (the list only; it may be refused) ==============="
head -70 "$OUT/by_name.txt"
echo "--- /proc/partitions ---"
cat "$OUT/proc_partitions.txt"
echo
echo "=============== QFPROM - gate B1 (read) ==============="
cat "$OUT/qfprom.txt"
echo "--- nodes in /sys/devices/platform/lge-qfprom/ ---"
tr '\n' ' ' < "$OUT/qfprom_nodes.txt"; echo
