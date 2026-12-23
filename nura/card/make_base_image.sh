#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# make_base_image.sh ROOTFS_DIR OUT.img   (needs sudo to read the root-owned tree; nothing is mounted, no loop device)
#
# The Nura base image that build_card.sh starts from, made from the root file system that
# `pmbootstrap install --no-image` leaves in work/chroot_rootfs_<device>/ (make_base.sh runs it): an MBR disk image with
#   p1  pmOS_boot  ext2   the /boot of the tree (kernel, initramfs, the device trees, extlinux.conf)
#   p2  pmOS_root  ext4   the rest of the tree, with an /etc/fstab that names both partitions by UUID
# This is the step of pmbootstrap that needs partition devices of a loop device (not available in a container); here
# the file systems are made from the directories with `mke2fs -d`, as the rest of nura/card does.
# Environment: BOOT_MIB (512, the size pmbootstrap gives it), ROOT_EXTRA_MIB (256, free space in the root partition).
set -euo pipefail
ROOT=$(readlink -f "${1:?usage: make_base_image.sh ROOTFS_DIR OUT.img}"); OUT=${2:?}
BOOT_MIB=${BOOT_MIB:-512}; ROOT_EXTRA_MIB=${ROOT_EXTRA_MIB:-256}
[ -d "$ROOT/etc" ] && [ -d "$ROOT/boot" ] || { echo "$ROOT is not a root file system"; exit 1; }
if grep -q "^[^ ]* $ROOT/" /proc/mounts; then echo "something is still mounted under $ROOT: pmbootstrap shutdown"; exit 1; fi
T=$(mktemp -d); trap 'sudo rm -rf "$T"' EXIT
BOOT_UUID=$(uuidgen); ROOT_UUID=$(uuidgen)

echo "== the root tree (without /boot)"
sudo rsync -aHAX --numeric-ids --exclude='/boot/*' "$ROOT"/ "$T/root/"
sudo sh -c "printf '%s\n' '# <file system> <mount point> <type> <options> <dump> <pass>' \
    'UUID=$ROOT_UUID / ext4 defaults 0 0' 'UUID=$BOOT_UUID /boot ext2 nodev,nosuid,noexec 0 0' > '$T/root/etc/fstab'"
USED=$(sudo du -sxm "$T/root" | cut -f1)
ROOT_MIB=$((USED + USED / 8 + ROOT_EXTRA_MIB))

echo "== boot ext2 ${BOOT_MIB} MiB, root ext4 ${ROOT_MIB} MiB (the tree is ${USED} MiB)"
sudo mke2fs -q -F -t ext2 -b 4096 -I 256 -L pmOS_boot -U "$BOOT_UUID" -d "$ROOT/boot" "$T/p1.img" "${BOOT_MIB}M"
sudo mke2fs -q -F -t ext4 -i 8192 -L pmOS_root -U "$ROOT_UUID" -E nodiscard -d "$T/root" "$T/p2.img" "${ROOT_MIB}M"
sudo chown "$(id -u):$(id -g)" "$T/p1.img" "$T/p2.img"

echo "== the disk: an MBR and the two partitions"
python3 - "$OUT" "$T/p1.img" "$T/p2.img" << 'PY'
import os, struct, sys
out, p1, p2 = sys.argv[1:4]
START = 2048                                    # 1 MiB, as pmbootstrap
n1, n2 = os.path.getsize(p1) // 512, os.path.getsize(p2) // 512
mbr = bytearray(512)
for i, (first, count, flag) in enumerate(((START, n1, 0x80), (START + n1, n2, 0x00))):
    mbr[446 + 16 * i:446 + 16 * (i + 1)] = struct.pack('<B3sB3sII', flag, b'\xfe\xff\xff', 0x83, b'\xfe\xff\xff', first, count)
mbr[510:512] = b'\x55\xaa'
with open(out, 'wb') as f:
    f.truncate((START + n1 + n2) * 512)
    f.seek(0); f.write(mbr)
    for first, path in ((START, p1), (START + n1, p2)):
        f.seek(first * 512)
        with open(path, 'rb') as src:
            while True:
                b = src.read(1 << 22)
                if not b:
                    break
                f.write(b)
PY
dumpe2fs -h "$T/p1.img" 2>/dev/null | grep -E "volume name|UUID" | sed 's/^/   p1: /'
dumpe2fs -h "$T/p2.img" 2>/dev/null | grep -E "volume name|UUID" | sed 's/^/   p2: /'
ls -l "$OUT" | awk '{print "   " $5 " B  " $9}'
