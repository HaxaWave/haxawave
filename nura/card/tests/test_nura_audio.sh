#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_nura_audio.sh - nura-audio on a copy of modprobe.d. Exit code 0 = passed.
set -u
S=$(cd "$(dirname "$0")" && pwd)/../../rootfs/usr/local/sbin/nura-audio
D=$(mktemp -d); trap 'rm -rf "$D"' EXIT; fail=0
run() { NURA_MODPROBE_D=$D sh "$S" "$@" 2>&1; }
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: '$2' != '$3'"; fail=1; fi; }
echo "# the audio modules" > "$D/blacklist-audio-unstable.conf.disabled"
ck "status: on (installed disabled)" "$(run status)" "audio: on"
run off >/dev/null; ck "off: the blacklist is a .conf" "$([ -f $D/blacklist-audio-unstable.conf ] && echo yes)" yes
ck "status: off" "$(run status | cut -c1-10)" "audio: off"
ck "off again changes nothing" "$(run off)" "audio is off already"
run on >/dev/null; ck "on: the blacklist is disabled again" "$([ -f $D/blacklist-audio-unstable.conf.disabled ] && [ ! -f $D/blacklist-audio-unstable.conf ] && echo yes)" yes
ck "on again changes nothing" "$(run on)" "audio is on already"
rm "$D"/*; ck "off without the file refuses" "$(run off; echo rc=$?)" "no $D/blacklist-audio-unstable.conf.disabled to enable
rc=1"
ck "usage on a bad argument" "$(run foo | cut -c1-6)" "usage:"
exit $fail
