#!/bin/bash
# dump_modem_efs.sh - READ ONLY: dumps the modem EFS partitions in Download Mode through LGLAF.
# These four partitions hold the phone's own modem calibration and EFS; rmtfs serves them from
# files on the SD card, so they are the only thing that has to be taken off the phone.
# Uses only `partitions.py <name> --dump <file>`: no --restore and no offsets.
# Usage: bash android/dump_modem_efs.sh [OUT_DIR]
set -u
cd "${LG_DIR:?set LG_DIR: the work directory that holds lglaf/ lgvenv/}" || exit 1
D="${1:-modem-efs}"
mkdir -p "$D"
PARTS="modemst1 modemst2 fsc fsg"

timeout 60 sudo -n lgvenv/bin/python lglaf/partitions.py --list 2>/dev/null \
  | grep -v -iE "deprecat|_logger" > "$D/partition_list.txt"
echo "[$(date +%T)] start - dumping to: $D"

fail=0
for p in $PARTS; do
  if timeout 240 sudo -n lgvenv/bin/python lglaf/partitions.py "$p" --dump "$D/$p.img" > "$D/$p.log" 2>&1; then
    printf '[%s] %-10s %9d B  md5=%s\n' "$(date +%T)" "$p" "$(stat -c%s "$D/$p.img")" "$(md5sum "$D/$p.img" | cut -c1-32)"
  else
    fail=$((fail + 1))
    echo "[$(date +%T)] FAIL $p: $(grep -v -iE 'deprecat|_logger' "$D/$p.log" | tail -1)"
  fi
done
( cd "$D" && md5sum *.img > md5.txt 2>/dev/null )
rm -f "$D"/*.log
echo "[$(date +%T)] done - files: $(ls "$D"/*.img 2>/dev/null | wc -l), failed: $fail, directory: $D"
