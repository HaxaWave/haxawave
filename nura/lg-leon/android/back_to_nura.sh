#!/bin/bash
# back_to_nura.sh IMAGES_DIR - from Download Mode, puts lk2nd back into `recovery` and the boot flag into
# `misc`, so the phone boots Nura from the SD card again (the reverse of reboot-to-android). Each write is
# verified by reading the partition back. The phone must be in Download Mode (Volume Up + USB cable).
# IMAGES_DIR holds lk2nd_recovery.img and misc_boot_recovery.img from android/make_lk2nd_images.py.
set -euo pipefail
IMG=${1:?usage: back_to_nura.sh IMAGES_DIR}
cd "${LG_DIR:?set LG_DIR: the work directory that holds lglaf/ lgvenv/}"
P() { timeout 300 sudo -n lgvenv/bin/python lglaf/partitions.py "$@" 2>&1 | grep -v -iE 'deprecat|_logger'; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT

n=$(P --list | grep -c "Number of GPT partitions") || true
[ "$n" = 1 ] || { echo "LAF does not answer - is the phone in Download Mode? Nothing was written."; exit 1; }
for f in lk2nd_recovery.img misc_boot_recovery.img; do
  [ -s "$IMG/$f" ] || { echo "missing $IMG/$f"; exit 1; }
done
[ "$(md5sum < "$IMG/lk2nd_recovery.img" | cut -c1-8)" = 676c961c ] || { echo "lk2nd_recovery.img is not the expected image"; exit 1; }
P misc --dump "$T/misc_before.img" >/dev/null

echo "1/2 recovery <- lk2nd_recovery.img"
P recovery --restore "$IMG/lk2nd_recovery.img" | tail -1
P recovery --dump "$T/recovery_after.img" >/dev/null
cmp -s "$T/recovery_after.img" "$IMG/lk2nd_recovery.img" || { echo "recovery does not read back as written - STOP"; exit 1; }
echo "   recovery verified"

echo "2/2 misc <- misc_boot_recovery.img (first 2048 bytes; the rest of misc stays as it is)"
python3 - "$T" "$IMG" <<'PY'
import sys
t, img = sys.argv[1], sys.argv[2]
m = bytearray(open(f'{t}/misc_before.img', 'rb').read()); m[:2048] = open(f'{img}/misc_boot_recovery.img', 'rb').read()
open(f'{t}/misc_expected.img', 'wb').write(m)
PY
P misc --restore "$IMG/misc_boot_recovery.img" | tail -1
P misc --dump "$T/misc_after.img" >/dev/null
cmp -s "$T/misc_after.img" "$T/misc_expected.img" || { echo "misc does not read back as expected - STOP"; exit 1; }
echo "   misc verified"
echo "done: hold Power 10-15 s to leave Download Mode, then Power - lk2nd boots Nura from the card"
