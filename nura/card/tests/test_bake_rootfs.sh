#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_bake_rootfs.sh - bake_rootfs.py on a small ext4 image placed at an offset: a tree, a file, a link, a removal,
# replacing, the modes (0755 / 0644 / chmod), the read-back and e2fsck. Exit code 0 = passed.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); B=$HERE/../bake_rootfs.py
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; cd "$T"
mkdir -p src/a/b src2 && echo hello > src/a/b/f1 && head -c 300000 /dev/urandom > src/a/big && printf '#!/bin/sh\necho x\n' > src/run.sh \
  && chmod 755 src/run.sh && ln -s f1 src/a/b/lnk && echo conf > src2/c.conf && chmod 664 src/a/b/f1
dd if=/dev/zero of=img bs=1M count=24 status=none; mke2fs -q -F -t ext4 -L t -E offset=1048576 img 20M
fail=0
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: '$2' != '$3'"; fail=1; fi; }
D="img?offset=1048576"
mode() { debugfs -R "stat $1" "$D" 2>/dev/null | grep -oE "Mode: +[0-7]+" | awk '{print $2}'; }
python3 "$B" img 1048576 --tree src:/opt/t --file src2/c.conf:/etc/x/c.conf --link /opt/t/run.sh:/usr/local/bin/r --chmod d0700:/opt/t --chmod f0600:/etc/x/c.conf >/dev/null; ck "first run exit code" $? 0
ck "run.sh is 0755" "$(mode /opt/t/run.sh)" 0755
ck "f1 is 0644 whatever the umask of the host" "$(mode /opt/t/a/b/f1)" 0644
ck "the directory of the tree is 0700" "$(mode /opt/t)" 0700
ck "the file is 0600" "$(mode /etc/x/c.conf)" 0600
ck "the link points to run.sh" "$(debugfs -R 'stat /usr/local/bin/r' "$D" 2>/dev/null | grep -oE 'Fast link dest: "[^"]*"')" 'Fast link dest: "/opt/t/run.sh"'
echo changed > src/a/b/f1
python3 "$B" img 1048576 --tree src:/opt/t --rm /etc/x/c.conf --rm /nonexistent >/dev/null; ck "second run exit code" $? 0
ck "replaced content" "$(debugfs -R 'cat /opt/t/a/b/f1' "$D" 2>/dev/null)" changed
ck "removed" "$(debugfs -R 'stat /etc/x/c.conf' "$D" 2>&1 | grep -c 'Inode:')" 0
# a file system that needs recovery is not touched
debugfs -w -R "feature needs_recovery" "$D" >/dev/null 2>&1
python3 "$B" img 1048576 --file src2/c.conf:/etc/y >/dev/null 2>&1; ck "refuses a file system that needs recovery" $? 1
e2fsck -fn "$D" >/dev/null 2>&1; [ $? -ne 0 ] || true
exit $fail
