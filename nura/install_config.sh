#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# install_config.sh - apply the configuration that a card made by nura/card carries to a Nura that is installed in the phone's
#   memory (so it was not made by nura/card), over SSH. Idempotent.
#   - the blacklist of the unstable mainline audio modules is installed DISABLED (blacklist-audio-unstable.conf.disabled):
#       sound works; enable it (remove the suffix, reboot) only if the kernel oopses on modem restarts
#   - qcom-sdr-switch-fw: the firmware the modem starts from: the stock one or a custom image in /var/lib/qcom-sdr/modem
#       (see ../firmware/install_firmware.sh); the phone stays on the stock firmware until you ask for the custom one
#   - board profiles /usr/share/qcom-sdr/boards/<DT compatible>.conf: what differs per board and cannot be derived (see PORTING.md)
#   - /etc/qcom-sdr/sdrd.conf: the firmware the sample service works with (stock by default; sdrd switches the modem to it
#       when another one runs) - "sudo qcom-sdr-switch-fw use custom" to change
#   - qcom-sdr-modem-fw.service (installed, NOT enabled): use the custom image at every boot
#       (enable with: sudo systemctl enable qcom-sdr-modem-fw.service)
#   - sdr-tty-closing-wait.service: no 30 s UART drain wait when the console is closed (faster reboot)
#   - /usr/share/nura/firmware_table.json: the modem firmware images the project knows (for qcom-sdr-fw-fetch)
# Login is by password, typed by you: SSH asks once (shared connection), sudo on the phone asks once.
# No SSH keys or passwordless sudo are required.
# The DIAG port
# (/dev/wwan0qcdm0, needed for FTM) and /dev/mem writes need the kernel of nura/kernel: this script does not install it.
# Usage: install_config.sh [user@HOST]      (default user@172.16.42.1)
set -euo pipefail
HOST=${1:-user@172.16.42.1}
HERE=$(cd "$(dirname "$0")" && pwd)
STAGE=$(mktemp -d /tmp/qcom-sdr-stage-XXXXXX)
cp -a "$HERE/rootfs/." "$STAGE/"
mkdir -p "$STAGE/usr/share/nura" && cp "$HERE/card/firmware_table.json" "$STAGE/usr/share/nura/"
CP=$(mktemp -u /tmp/qcom-sdr-ssh-XXXXXX)
SSHO=(-o StrictHostKeyChecking=accept-new -o ControlMaster=auto -o ControlPath="$CP" -o ControlPersist=120)
trap 'ssh "${SSHO[@]}" -O exit "$HOST" 2>/dev/null || true; rm -rf "$STAGE"' EXIT

echo "[1/2] copying files to the phone (SSH password)"
tar -C "$STAGE" -cf - . | ssh "${SSHO[@]}" "$HOST" \
  'rm -rf /tmp/sdr_rootfs && mkdir /tmp/sdr_rootfs && tar -C /tmp/sdr_rootfs -xf -'

echo "[2/2] installing (sudo password)"
ssh -t "${SSHO[@]}" "$HOST" 'set -e
sudo sh -c "
  chown -R root:root /tmp/sdr_rootfs
  install -m 644 /tmp/sdr_rootfs/etc/modprobe.d/blacklist-audio-unstable.conf /etc/modprobe.d/blacklist-audio-unstable.conf.disabled
  mkdir -p /etc/qcom-sdr /var/lib/qcom-sdr/modem
  [ -f /etc/qcom-sdr/modem-fw.conf ] || cp /tmp/sdr_rootfs/etc/qcom-sdr/modem-fw.conf /etc/qcom-sdr/
  [ -f /etc/qcom-sdr/sdrd.conf ] || cp /tmp/sdr_rootfs/etc/qcom-sdr/sdrd.conf /etc/qcom-sdr/
  cp -a /tmp/sdr_rootfs/usr/local/sbin/. /usr/local/sbin/
  mkdir -p /usr/share/qcom-sdr/boards /usr/share/nura && cp -a /tmp/sdr_rootfs/usr/share/qcom-sdr/boards/. /usr/share/qcom-sdr/boards/
  cp -a /tmp/sdr_rootfs/usr/share/nura/. /usr/share/nura/
  cp -a /tmp/sdr_rootfs/etc/systemd/system/. /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable sdr-tty-closing-wait.service
  rm -rf /tmp/sdr_rootfs
"
echo "OK. Reboot the phone so the audio module blacklist takes effect."'
echo "IMPORTANT: change the default pmOS password when you are done:  ssh -t $HOST passwd"
