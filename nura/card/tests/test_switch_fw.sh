#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_switch_fw.sh - qcom-sdr-switch-fw on a copy of the tree (NURA_ROOT): the firmware loader's directory, a fake remoteproc (a state
# file) and stubs for timeout / systemctl. Exit code 0 = every case behaved as it should.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); S=$HERE/../../rootfs/usr/local/sbin/qcom-sdr-switch-fw
X=$(mktemp -d); trap 'rm -rf "$X"' EXIT; fail=0
mkdir -p "$X/bin"
# `timeout N sh -c "echo stop|start > state"`: the fake remoteproc follows the write at once
cat > "$X/bin/timeout" << 'EOF'
#!/bin/sh
shift; "$@"; rc=$?
for s in "$NURA_ROOT"/sys/class/remoteproc/*/state; do case "$(cat "$s")" in stop) echo offline > "$s" ;; start) echo running > "$s" ;; esac; done
exit $rc
EOF
printf '#!/bin/sh\nexit 3\n' > "$X/bin/systemctl"; chmod +x "$X/bin"/*      # q6voiced is "not active"
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1"; echo "     got:  $2"; echo "     want: $3"; fail=1; fi; }

# tree NAME [conf-without-FW_DIR]: a phone with its stock firmware and (optionally) a custom image
tree() {
  local t=$X/$1; mkdir -p "$t/run/msm-firmware-loader/mnt/modem/image" "$t/run/msm-firmware-loader/target" "$t/etc/qcom-sdr" "$t/sys/class/remoteproc/remoteproc0"
  echo 4080000.remoteproc > "$t/sys/class/remoteproc/remoteproc0/name"; echo running > "$t/sys/class/remoteproc/remoteproc0/state"
  for f in modem.mdt modem.b00 modem.b01 mba.mbn; do echo "stock $f" > "$t/run/msm-firmware-loader/mnt/modem/image/$f"; done
  for f in modem.mdt modem.b00 modem.b01; do ln -s "$t/run/msm-firmware-loader/mnt/modem/image/$f" "$t/run/msm-firmware-loader/target/$f"; done
  ln -s "$t/run/msm-firmware-loader/target/modem.mdt" "$t/run/msm-firmware-loader/target/modem.mbn"
  ln -s "$t/run/msm-firmware-loader/mnt/modem/image/mba.mbn" "$t/run/msm-firmware-loader/target/mba.mbn"
  mkdir -p "$t/fw"; for f in modem.mdt modem.b00 modem.b01 modem.b02; do echo "custom $f" > "$t/fw/$f"; done
  [ "${2:-}" = nodir ] || echo "FW_DIR=$t/fw" > "$t/etc/qcom-sdr/modem-fw.conf"
}
run() { local t=$X/$1; shift; PATH=$X/bin:$PATH NURA_ROOT=$t sh "$S" "$@" 2>&1; }

tree a
ck "running: stock at first" "$(run a running)" stock
ck "status shows the modem, the firmware and what sdrd works with" "$(run a status)" "modem: running, firmware: stock, sdrd works with: stock"

# boot: the image is put in place, the modem is not touched
run a boot; r=$?
ck "boot: the files are the image's, the modem state is untouched" "$(run a running) $(cat "$X/a/run/msm-firmware-loader/target/modem.b02") $(cat "$X/a/sys/class/remoteproc/remoteproc0/state")" "custom custom modem.b02 running"
ck "boot: the stock-only partition files do not survive in the target" "$([ -L "$X/a/run/msm-firmware-loader/target/modem.b00" ] && echo link || echo file)" file
ck "boot: modem.mbn points at the target's modem.mdt" "$(readlink "$X/a/run/msm-firmware-loader/target/modem.mbn" | sed "s|$X/a||")" /run/msm-firmware-loader/target/modem.mdt

tree b; rm -f "$X/b/fw/modem.mdt"
run b boot; ck "boot without an image in FW_DIR changes nothing" "$(run b running)" stock
tree c nodir; mkdir -p "$X/c/var/lib/qcom-sdr/modem"; cp "$X/c/fw"/modem.* "$X/c/var/lib/qcom-sdr/modem/"
run c boot; ck "boot with no FW_DIR in the configuration uses /var/lib/qcom-sdr/modem" "$(run c running)" custom
tree d; rm -rf "$X/d/sys" "$X/d/run/msm-firmware-loader/target"; ln -s /nonexistent "$X/d/zz"
ck "boot needs no remoteproc and no loader directory (early boot): it just returns" "$(run d boot; echo rc=$?)" "rc=0"

# use
tree e
ck "use custom writes FIRMWARE" "$(run e use custom | cut -c1-35)|$(cat "$X/e/etc/qcom-sdr/sdrd.conf")" "sdrd works with the custom firmware|FIRMWARE=custom"
run e use stock >/dev/null; printf 'IDLE_ONLINE=60\n' >> "$X/e/etc/qcom-sdr/sdrd.conf"; run e use custom >/dev/null
ck "use replaces the line, keeps the others" "$(cat "$X/e/etc/qcom-sdr/sdrd.conf" | tr '\n' ' ')" "FIRMWARE=custom IDLE_ONLINE=60 "
ck "status says what sdrd works with" "$(run e status | sed 's/.*sdrd works with: //')" custom
ck "use rejects anything else" "$(run e use dark >/dev/null 2>&1; echo rc=$?)" "rc=2"

# the runtime switch
tree f
ck "custom restarts the modem with the image" "$(run f custom) / $(run f running) / $(cat "$X/f/sys/class/remoteproc/remoteproc0/state")" "custom firmware running / custom / running"
ck "custom again: already running, no restart" "$(run f custom)" "custom firmware already running"
echo stop > "$X/f/sys/class/remoteproc/remoteproc0/state"; echo running > "$X/f/sys/class/remoteproc/remoteproc0/state"
ck "custom force restarts anyway" "$(run f custom force)" "custom firmware running"
ck "stock puts the partition's files back" "$(run f stock) / $(run f running) / $(cat "$X/f/run/msm-firmware-loader/target/modem.b00")" "stock firmware running / stock / stock modem.b00"
ck "... and nothing of the image is left in the target" "$(ls "$X/f/run/msm-firmware-loader/target" | tr '\n' ' ')" "mba.mbn modem.b00 modem.b01 modem.mbn modem.mdt "
tree g; rm -f "$X/g/fw/modem.mdt"
ck "custom without an image refuses" "$(run g custom 2>&1 | grep -c 'no firmware image in .*modem.mdt missing')" 1
ck "a command that changes things needs root (without the test prefix)" "$(sh "$S" use custom 2>&1 | head -1)" "run as root"
exit $fail
