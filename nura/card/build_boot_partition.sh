#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# build_boot_partition.sh BOOT_DIR OUT.img [SIZE_MIB] [UUID]   (OFFLINE, no root, nothing is mounted)
#
# Builds the Nura boot partition (ext2 "pmOS_boot") from a directory (make_boot_dir.sh makes it). Everything in the
# directory is put on the partition, and every file is read back and compared. The file system has the parameters of
# the one that pmbootstrap made and that lk2nd reads: ext2, 4 KiB blocks, 256 B inodes, features ext_attr resize_inode
# dir_index filetype sparse_super large_file, 487 MiB by default. UUID: that of the image the card is made from (the
# partition keeps the identity the root file system and extlinux.conf refer to); default: BOOT_DIR.boot_uuid.
set -eu
DIR=$(readlink -f "${1:?usage: build_boot_partition.sh BOOT_DIR OUT.img [SIZE_MIB] [UUID]}"); OUT=${2:?}; SIZE=${3:-487}
UUID=${4:-$(cat "$DIR.boot_uuid" 2>/dev/null || true)}
[ -n "$UUID" ] || { echo "no UUID given and no $DIR.boot_uuid"; exit 1; }
for f in extlinux/extlinux.conf; do [ -f "$DIR/$f" ] || { echo "missing $DIR/$f"; exit 1; }; done
need=$(du -sk "$DIR" | cut -f1); [ "$need" -lt $(( SIZE * 1024 * 8 / 10 )) ] || { echo "the content (${need} KiB) does not fit in ${SIZE} MiB"; exit 1; }
rm -f "$OUT"
mke2fs -q -F -t ext2 -b 4096 -I 256 -N $((SIZE * 256)) -L pmOS_boot -U "$UUID" -d "$DIR" "$OUT" "${SIZE}M"
echo "== $OUT: $(stat -c %s "$OUT") B"
dumpe2fs -h "$OUT" 2>/dev/null | grep -E "volume name|UUID|features|Block size|Inode size"
n=0; bad=0
while IFS= read -r f; do
    rel=${f#"$DIR"/}
    a=$(md5sum < "$f" | cut -c1-32); b=$(debugfs -R "cat /$rel" "$OUT" 2>/dev/null | md5sum | cut -c1-32)
    if [ "$a" = "$b" ]; then n=$((n + 1)); else echo "DIFFERENT $rel ($a vs $b)"; bad=$((bad + 1)); fi
done < <(find "$DIR" -type f | sort)
echo "read back: $n files equal, $bad different"
e2fsck -fn "$OUT" 2>&1 | tail -1
[ "$bad" = 0 ]
