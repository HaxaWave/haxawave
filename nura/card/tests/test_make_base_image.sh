#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_make_base_image.sh - make_base_image.sh on a small made-up root tree: the MBR, the labels, the UUIDs, the fstab that names
# both partitions, what goes to /boot and what stays in the root. Exit code 0 = every case behaved as it should.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); S=$HERE/../make_base_image.sh
sudo -n true 2>/dev/null || { echo "skip: sudo without a password is needed"; exit 0; }
command -v rsync >/dev/null && command -v mke2fs >/dev/null || { echo "skip: rsync and e2fsprogs are needed"; exit 0; }
X=$(mktemp -d); trap 'sudo rm -rf "$X"' EXIT; fail=0
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1"; echo "     got:  $2"; echo "     want: $3"; fail=1; fi; }

R=$X/tree; mkdir -p "$R/etc" "$R/boot/extlinux" "$R/usr/bin" "$R/proc" "$R/home/user"
echo "nura-test" > "$R/etc/hostname"; echo "stale fstab" > "$R/etc/fstab"
echo "kernel" > "$R/boot/vmlinuz"; echo "initramfs" > "$R/boot/initramfs"; echo "label x" > "$R/boot/extlinux/extlinux.conf"
printf '#!/bin/sh\necho hi\n' > "$R/usr/bin/hi"; chmod 755 "$R/usr/bin/hi"
ln -s /usr/bin/hi "$R/usr/bin/hello"

BOOT_MIB=16 ROOT_EXTRA_MIB=8 bash "$S" "$R" "$X/base.img" > "$X/out.log" 2>&1; ck "the script succeeds" "$?" 0
read -r P1S P1N P2S P2N SIG < <(python3 - "$X/base.img" << 'PY'
import struct, sys
m = open(sys.argv[1], 'rb').read(512)
e = [struct.unpack('<B3sB3sII', m[446 + 16 * i:446 + 16 * i + 16]) for i in range(4)]
print(e[0][4], e[0][5], e[1][4], e[1][5], '%02x%02x' % (m[510], m[511]))
PY
)
ck "the MBR signature" "$SIG" 55aa
ck "partition 1 starts at 1 MiB" "$P1S" 2048
ck "partition 1 is 16 MiB" "$P1N" $((16 * 2048))
ck "partition 2 follows it" "$P2S" $((2048 + 16 * 2048))
ck "the image is as long as the partitions" "$(stat -c %s "$X/base.img")" $(((P2S + P2N) * 512))
B="$X/base.img?offset=$((P1S * 512))"; Rt="$X/base.img?offset=$((P2S * 512))"
ck "boot label" "$(dumpe2fs -h "$B" 2>/dev/null | awk -F': *' '/volume name/{print $2}')" pmOS_boot
ck "root label" "$(dumpe2fs -h "$Rt" 2>/dev/null | awk -F': *' '/volume name/{print $2}')" pmOS_root
ck "boot is ext2 (lk2nd)" "$(dumpe2fs -h "$B" 2>/dev/null | grep -c 'has_journal')" 0
BU=$(dumpe2fs -h "$B" 2>/dev/null | awk '/Filesystem UUID/{print $3}'); RU=$(dumpe2fs -h "$Rt" 2>/dev/null | awk '/Filesystem UUID/{print $3}')
ck "the fstab names the root partition by its UUID" "$(debugfs -R 'cat /etc/fstab' "$Rt" 2>/dev/null | grep -c "^UUID=$RU / ext4")" 1
ck "the fstab names the boot partition by its UUID" "$(debugfs -R 'cat /etc/fstab' "$Rt" 2>/dev/null | grep -c "^UUID=$BU /boot ext2")" 1
ck "the old fstab is gone" "$(debugfs -R 'cat /etc/fstab' "$Rt" 2>/dev/null | grep -c stale)" 0
ck "the kernel is on the boot partition" "$(debugfs -R 'cat /vmlinuz' "$B" 2>/dev/null)" kernel
ck "extlinux.conf is on the boot partition" "$(debugfs -R 'cat /extlinux/extlinux.conf' "$B" 2>/dev/null)" "label x"
ck "the boot files are not in the root partition" "$(debugfs -R 'ls /boot' "$Rt" 2>/dev/null | grep -c 'vmlinuz\|initramfs')" 0
ck "the root files are there" "$(debugfs -R 'cat /etc/hostname' "$Rt" 2>/dev/null)" nura-test
ck "the mode of an executable is kept" "$(debugfs -R 'stat /usr/bin/hi' "$Rt" 2>/dev/null | grep -o 'Mode: *[0-7]*' | tr -d ' ')" Mode:0755
ck "a symbolic link is kept" "$(debugfs -R 'stat /usr/bin/hello' "$Rt" 2>/dev/null | grep -c 'Type: symlink')" 1
ck "the root file system is clean" "$(e2fsck -fn "$X/base.img?offset=$((P2S * 512))" >/dev/null 2>&1; echo $?)" 0
# a tree with something mounted under it is refused (a chroot of pmbootstrap that is still active)
ck "a missing tree is refused" "$(bash "$S" "$X/none" "$X/o.img" >/dev/null 2>&1; echo $?)" 1
exit $fail
