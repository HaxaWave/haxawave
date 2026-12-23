#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_boot_from_ram.sh - boot_from_ram.sh with a stub for fastboot. Exit code 0 = every case behaved as it should.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); S=$HERE/../boot_from_ram.sh
X=$(mktemp -d); trap 'rm -rf "$X"' EXIT; fail=0
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1"; echo "     got:  $2"; echo "     want: $3"; fail=1; fi; }
# the stub: DEVICES (lines "serial<TAB>fastboot"), LK2ND ("yes" = lk2nd answers), BOOT_RC; logs the calls
cat > "$X/fastboot" << 'EOF'
#!/bin/sh
echo "$*" >> "$STUB_LOG"
case "$1" in
  devices) printf '%b' "$DEVICES" ;;
  getvar) case "$2" in lk2nd:version) [ "${LK2ND:-no}" = yes ] && echo "lk2nd:version: 23.1" >&2 || echo "FAILED (remote: unknown variable)" >&2 ;; product) echo "product: crackling" >&2 ;; esac ;;
  boot) exit ${BOOT_RC:-0} ;;
esac
EOF
chmod +x "$X/fastboot"
run() { (cd "$X" && STUB_LOG=$X/log FASTBOOT=$X/fastboot "$@" 2>&1); }
cp ~/work/Projects/HaxaWave/install_test/lk2nd-msm8916.img "$X/lk2nd-msm8916.img" 2>/dev/null || cp /tmp/opencode/lk2nd_try.img "$X/lk2nd-msm8916.img"
echo "not lk2nd" > "$X/other.img"
: > "$X/log"
ck "a wrong image is refused, fastboot is not even asked" "$(run env DEVICES='abc\tfastboot\n' bash "$S" "$X/other.img" | grep -c 'not lk2nd-msm8916 23.1'):$(wc -l < "$X/log")" "1:0"
ck "no phone: a clear message" "$(run env DEVICES='' bash "$S" "$X/lk2nd-msm8916.img" | grep -c 'no phone in fastboot mode')" 1
ck "two phones: refused" "$(run env DEVICES='a\tfastboot\nb\tfastboot\n' bash "$S" "$X/lk2nd-msm8916.img" | grep -c '2 phones in fastboot mode')" 1
: > "$X/log"
ck "a phone that already runs lk2nd: nothing is booted" "$(run env DEVICES='a\tfastboot\n' LK2ND=yes bash "$S" "$X/lk2nd-msm8916.img" | grep -c 'already runs lk2nd'):$(grep -c '^boot' "$X/log")" "1:0"
: > "$X/log"
out=$(run env DEVICES='a\tfastboot\n' bash "$S" "$X/lk2nd-msm8916.img"); rc=$?
ck "one phone: fastboot boot of exactly the image, nothing else is run" "$(grep -c '^boot ' "$X/log"):$(grep -cE '^(flash|erase|format|oem|set_active|reboot)' "$X/log")" "1:0"
ck "... and the message says where to log in" "$(echo "$out" | grep -c 'ssh user@172.16.4')" 1
ck "a bootloader that refuses fastboot boot: said so, exit code 1" "$(run env DEVICES='a\tfastboot\n' BOOT_RC=1 bash "$S" "$X/lk2nd-msm8916.img" | grep -c 'refused'):$(cd $X; STUB_LOG=$X/log FASTBOOT=$X/fastboot DEVICES='a\tfastboot\n' BOOT_RC=1 bash "$S" "$X/lk2nd-msm8916.img" >/dev/null 2>&1; echo $?)" "1:1"
ck "an image that does not exist as an argument" "$(run env DEVICES='a\tfastboot\n' bash "$S" "$X/nope.img" | grep -c 'does not exist')" 1
exit $fail
