#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_fw_fetch.sh - qcom-sdr-fw-fetch on a copy of the tree (NURA_ROOT): a device tree, the phone's modem partition, a firmware
# table and hotpatch manifests, with stubs for qcom-sdr-switch-fw / systemctl. Exit code 0 = every case behaved as it should.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); S=$HERE/../../rootfs/usr/local/sbin/qcom-sdr-fw-fetch
X=$(mktemp -d); trap 'rm -rf "$X"' EXIT; fail=0
mkdir -p "$X/bin"
printf '#!/bin/sh\necho "switch-fw $*" >> "$NURA_ROOT/calls"\n' > "$X/bin/qcom-sdr-switch-fw"
printf '#!/bin/sh\necho "systemctl $*" >> "$NURA_ROOT/calls"\n' > "$X/bin/systemctl"; chmod +x "$X/bin"/*
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1"; echo "     got:  $2"; echo "     want: $3"; fail=1; fi; }
has() { case "$2" in *"$3"*) echo "ok   $1" ;; *) echo "FAIL $1"; echo "     got:  $2"; echo "     want to contain: $3"; fail=1 ;; esac; }

# tree NAME COMPAT PARTITION_CONTENT [manifest]: a phone of the given model whose partition holds PARTITION_CONTENT
tree() {
  local t=$X/$1; local img=$t/run/msm-firmware-loader/mnt/modem/image
  mkdir -p "$img" "$t/proc/device-tree" "$t/etc/qcom-sdr" "$t/usr/share/nura" "$t/usr/lib/hotpatch"
  printf '%s\0qcom,msm8916\0' "$2" > "$t/proc/device-tree/compatible"
  for f in modem.mdt modem.b00 modem.b01 mba.mbn; do echo "$3 $f" > "$img/$f"; done
  [ -z "${4:-}" ] || mkdir -p "$t/usr/lib/hotpatch/$4"
  # the table: image A of phone "lg,c50" is what its partition holds when PARTITION_CONTENT is "A"; image B is the other one
  local ha hb; ha=$(echo "A modem.mdt" | sha256sum | cut -d' ' -f1); hb=$(echo "B modem.mdt" | sha256sum | cut -d' ' -f1)
  cat > "$t/usr/share/nura/firmware_table.json" << EOF
{"images": {
  "img-a": {"phone": "lg,c50", "name": "image A", "modem_mdt_sha256": "$ha", "manifest": "man_a", "source": {"type": "partition"}},
  "img-b": {"phone": "lg,c50", "name": "image B", "modem_mdt_sha256": "$hb", "manifest": "man_b", "source": {"type": "lgrom"}},
  "img-w": {"phone": "other,phone", "name": "image W", "modem_mdt_sha256": "$ha", "manifest": "man_w", "source": {"type": "partition"}}
}}
EOF
}
run() { local t=$X/$1; shift; PATH=$X/bin:$PATH NURA_ROOT=$t python3 "$S" "$@" 2>&1; }

# 1. the partition holds image A, its manifest is installed
tree a lg,c50 A man_a
o=$(run a status)
has "status: the model" "$o" "phone model: lg,c50"
has "status: the image of the partition is recognised, with its manifest" "$o" "[img-a, manifest man_a installed]"
has "status: nothing stored yet" "$o" "stored on the card: nothing"
has "status: stock is what the modem starts from" "$o" "the modem starts from: the partition (stock)"
run a fetch >/dev/null; r=$?
ck "fetch: succeeds" "$r" 0
ck "fetch: the image is in the store" "$(cat "$X/a/var/lib/qcom-sdr/fw/img-a/modem.b01")" "A modem.b01"
ck "fetch: mba.mbn is stored too" "$(cat "$X/a/var/lib/qcom-sdr/fw/img-a/mba.mbn")" "A mba.mbn"
ck "fetch: the partition is untouched" "$(cat "$X/a/run/msm-firmware-loader/mnt/modem/image/modem.mdt")" "A modem.mdt"
ck "fetch again: says it is stored" "$(run a fetch | grep -c 'stored already')" 1
has "status: the stored image is listed" "$(run a status)" "stored on the card: img-a"
# 2. use: the modem starts from the stored image
run a use >/dev/null
ck "use (no key): FW_DIR points into the store" "$(cat "$X/a/etc/qcom-sdr/modem-fw.conf")" "FW_DIR=$X/a/var/lib/qcom-sdr/fw/img-a"
has "use: sdrd is told to work with the custom image" "$(cat "$X/a/calls")" "switch-fw use custom"
has "use: the modem-fw service is enabled" "$(cat "$X/a/calls")" "systemctl enable qcom-sdr-modem-fw.service"
run a use stock >/dev/null
ck "use stock: FW_DIR is gone" "$(grep -c FW_DIR "$X/a/etc/qcom-sdr/modem-fw.conf")" 0
has "use stock: sdrd is told to work with the partition" "$(cat "$X/a/calls")" "switch-fw use stock"

# 3. the partition holds something the table does not know
tree b lg,c50 Z man_a
o=$(run b fetch); r=$?
ck "unknown image: fetch fails" "$r" 1
has "unknown image: says so and names the images of the model" "$o" "does not know"
has "unknown image: points to the PC script" "$o" "fetch_firmware.py"
ck "unknown image: nothing is stored" "$([ -d "$X/b/var/lib/qcom-sdr/fw" ] && ls "$X/b/var/lib/qcom-sdr/fw" | wc -l || echo 0)" 0
has "unknown image: status says it is not known" "$(run b status)" "not an image the table knows"
# 4. a known image without its hotpatch manifest: refused (the stream could not start)
tree c lg,c50 A
o=$(run c fetch); r=$?
ck "no manifest: fetch refuses" "$r" 1
has "no manifest: says why" "$o" "manifest man_a is not installed"
# 5. the model decides: the same partition on another model is not that image
tree d other,phone B
has "another model: the image of the other model's table entry is not matched" "$(run d status)" "not an image the table knows"
# 6. use with an image that was made on the PC (a card of img-b): stored and verified by the table
tree e lg,c50 A man_b
mkdir -p "$X/e/var/lib/qcom-sdr/fw/img-b"; for f in modem.mdt modem.b00; do echo "B $f" > "$X/e/var/lib/qcom-sdr/fw/img-b/$f"; done
has "a PC-made image is listed" "$(run e status)" "stored on the card: img-b"
run e use >/dev/null
ck "use picks the only stored image of this model that has a manifest" "$(cat "$X/e/etc/qcom-sdr/modem-fw.conf")" "FW_DIR=$X/e/var/lib/qcom-sdr/fw/img-b"
# 7. a stored image that does not match its hash is not trusted
echo tampered > "$X/e/var/lib/qcom-sdr/fw/img-b/modem.mdt"
has "a damaged stored image is not listed" "$(run e status)" "stored on the card: nothing"
exit $fail
