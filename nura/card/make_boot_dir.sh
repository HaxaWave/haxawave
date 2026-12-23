#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# make_boot_dir.sh KERNEL_OUT BASE.img OUT_DIR   (OFFLINE, no root, nothing is mounted)
#
# The content of the boot partition of the card, from the kernel build (nura/kernel/build_kernel.sh) and the Nura image
# the card is made from:
#   vmlinuz-<release>, initramfs-<release>   our kernel; the initramfs is that of the image with our modules and the modules of
#                                            every board (make_initramfs.py, initramfs.modules)
#   vmlinuz, initramfs                       the kernel of the image (label "stock": the way back)
#   haxawave/<board>.dtb                     the device trees of every board of the build
#   extlinux/extlinux.conf                   boot/extlinux.conf.in with the release and the UUIDs of the image
# KERNEL_OUT is the out/ directory of the kernel build; BASE.img the Nura image (MBR: p1 pmOS_boot ext2, p2 pmOS_root ext4).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
K=$(readlink -f "${1:?usage: make_boot_dir.sh KERNEL_OUT BASE.img OUT_DIR}"); BASE=$(readlink -f "${2:?}"); OUT=${3:?}
REL=$(cat "$K/kernelrelease")
for f in vmlinuz "modules-$REL.tar.gz"; do [ -s "$K/$f" ] || { echo "missing $K/$f"; exit 1; }; done
ls "$K"/*.dtb >/dev/null

read -r P1START P1SECT P2START < <(python3 - "$BASE" <<'PY'
import struct, sys
mbr = open(sys.argv[1], 'rb').read(512)
assert mbr[510:512] == b'\x55\xaa', 'no MBR'
a = struct.unpack('<II', mbr[446 + 8:446 + 16]); b = struct.unpack('<I', mbr[462 + 8:462 + 12])
print(a[0], a[1], b[0])
PY
)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
dd if="$BASE" of="$T/p1.img" bs=512 skip="$P1START" count="$P1SECT" status=none
BOOT_UUID=$(dumpe2fs -h "$T/p1.img" 2>/dev/null | awk '/^Filesystem UUID/{print $3}')
ROOT_UUID=$(dumpe2fs -h "$BASE?offset=$((P2START * 512))" 2>/dev/null | awk '/^Filesystem UUID/{print $3}')
[ -n "$BOOT_UUID" ] && [ -n "$ROOT_UUID" ] || { echo "cannot read the UUIDs of the image"; exit 1; }
echo "image: pmOS_boot $BOOT_UUID, pmOS_root $ROOT_UUID"

rm -rf "$OUT"; mkdir -p "$OUT/extlinux"
for f in vmlinuz initramfs; do debugfs -R "dump /$f $OUT/$f" "$T/p1.img" >/dev/null 2>&1; [ -s "$OUT/$f" ] || { echo "no /$f in the image"; exit 1; }; done
cp "$K/vmlinuz" "$OUT/vmlinuz-$REL"
# the device trees in a directory of their own: boot-deploy (an update of a package) writes /boot/<board>.dtb of the image
mkdir -p "$OUT/haxawave"; cp "$K"/*.dtb "$OUT/haxawave/"
python3 "$HERE/make_initramfs.py" "$OUT/initramfs" "$K/modules-$REL.tar.gz" "$OUT/initramfs-$REL" --release "$REL" --modules "$HERE/initramfs.modules"
sed -e "s|@REL@|$REL|g" -e "s|@BOOT_UUID@|$BOOT_UUID|g" -e "s|@ROOT_UUID@|$ROOT_UUID|g" "$HERE/boot/extlinux.conf.in" | grep -v '^#' > "$OUT/extlinux/extlinux.conf"
echo "== $OUT"; ls -la "$OUT" | awk 'NR>1 {print $5, $9}'
echo "== extlinux.conf"; cat "$OUT/extlinux/extlinux.conf"
# next to the directory, not in it: the directory becomes the file system
printf '%s\n' "$BOOT_UUID" > "$OUT.boot_uuid"; printf '%s\n' "$ROOT_UUID" > "$OUT.root_uuid"
