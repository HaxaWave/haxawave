#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_grow_root.sh - nura-grow-root on a fake sysfs and fake sfdisk/resizepart/resize2fs. Exit code 0 = passed.
set -u
S=$(cd "$(dirname "$0")" && pwd)/../overlay/usr/local/sbin/nura-grow-root
X=$(mktemp -d); trap 'rm -rf "$X"' EXIT; fail=0
mkdir -p "$X/bin"
for t in resizepart resize2fs; do printf '#!/bin/sh\necho "%s $*" >> "$NURA_LOG"\n' $t > "$X/bin/$t"; done
cat > "$X/bin/sfdisk" << 'EOF'
#!/bin/sh
if [ "$1" = -d ]; then printf 'label: %s\ndevice: %s\n' "${FAKE_LABEL:-dos}" "$2"; exit 0; fi
echo "sfdisk $* <$(cat)" >> "$NURA_LOG"
EOF
printf '#!/bin/sh\necho "Filesystem Size Used Avail Use%% Mounted"\necho "/dev/x 28G 2G 26G 8%% /"\n' > "$X/bin/df"
chmod +x "$X/bin/"*
# case NAME ROOTDEV TYPE TOTAL P2START P2SIZE [EXTRA_PARTITION_START]
run() {
  local n=$1 dev=$2 type=$3 total=$4 p2s=$5 p2z=$6 extra=${7:-}
  local t=$X/$n; mkdir -p "$t/sys/block/mmcblk1/device" "$t/sys/block/mmcblk1/mmcblk1p1" "$t/sys/block/mmcblk1/mmcblk1p2" "$t/state"
  echo "$type" > "$t/sys/block/mmcblk1/device/type"; echo "$total" > "$t/sys/block/mmcblk1/size"
  echo 2048 > "$t/sys/block/mmcblk1/mmcblk1p1/start"; echo 997376 > "$t/sys/block/mmcblk1/mmcblk1p1/size"
  echo "$p2s" > "$t/sys/block/mmcblk1/mmcblk1p2/start"; echo "$p2z" > "$t/sys/block/mmcblk1/mmcblk1p2/size"
  if [ -n "$extra" ]; then mkdir -p "$t/sys/block/mmcblk1/mmcblk1p3"; echo "$extra" > "$t/sys/block/mmcblk1/mmcblk1p3/start"; echo 1000 > "$t/sys/block/mmcblk1/mmcblk1p3/size"; fi
  echo "$dev / ext4 rw 0 0" > "$t/mounts"; : > "$t/log"
  PATH=$X/bin:$PATH NURA_LOG=$t/log NURA_SYS=$t/sys NURA_MOUNTS=$t/mounts NURA_STATE=$t/state FAKE_LABEL=${FAKE_LABEL:-dos} sh "$S" > "$t/out" 2>&1
  echo "rc=$? mark=$([ -e "$t/state/root-grown" ] && echo yes || echo no) saved=$([ -s "$t/state/partition-table-before-grow.sfdisk" ] && echo yes || echo no) log=$(tr '\n' ';' < "$t/log")"
}
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1"; echo "     got:  $2"; echo "     want: $3"; fail=1; fi; }
ck "grows: sfdisk, resizepart to the end, resize2fs" "$(run grow /dev/mmcblk1p2 SD 62333952 999424 4999168)" \
   "rc=0 mark=yes saved=yes log=sfdisk --no-reread --no-tell-kernel -N 2 /dev/mmcblk1 <,+;resizepart /dev/mmcblk1 2 61334528;resize2fs /dev/mmcblk1p2;"
ck "eMMC (type MMC) is never touched" "$(run emmc /dev/mmcblk1p2 MMC 62333952 999424 4999168)" "rc=0 mark=yes saved=no log="
ck "root not on a card: nothing" "$(run loop /dev/loop0 SD 62333952 999424 4999168)" "rc=0 mark=yes saved=no log="
ck "root not the last partition: the table is left alone" "$(run notlast /dev/mmcblk1p2 SD 62333952 999424 4999168 6000000)" "rc=0 mark=yes saved=no log="
ck "already fills the card: only resize2fs" "$(run full /dev/mmcblk1p2 SD 5998592 999424 4999168)" "rc=0 mark=yes saved=no log=resize2fs /dev/mmcblk1p2;"
ck "a GPT table is left alone" "$(FAKE_LABEL=gpt run gpt /dev/mmcblk1p2 SD 62333952 999424 4999168)" "rc=0 mark=yes saved=no log="
ck "a card over 2 TiB: the partition ends at 2^32-1 sectors" "$(run big /dev/mmcblk1p2 SD 9000000000 999424 4999168 | sed 's/.*resizepart/resizepart/')" "resizepart /dev/mmcblk1 2 4293967871;resize2fs /dev/mmcblk1p2;"
t=$X/grow; : > "$t/log"; touch "$t/state/root-grown"
PATH=$X/bin:$PATH NURA_LOG=$t/log NURA_SYS=$t/sys NURA_MOUNTS=$t/mounts NURA_STATE=$t/state sh "$S"
ck "with the mark nothing runs again" "$(cat "$t/log")" ""
exit $fail
