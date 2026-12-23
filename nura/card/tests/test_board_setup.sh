#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_board_setup.sh - nura-board-setup on a copy of the tree (NURA_ROOT), with stubs for hostname and systemctl and a
# fake device tree. Exit code 0 = every case behaved as it should.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); S=$HERE/../overlay; P=$HERE/../../rootfs/usr/share/qcom-sdr   # the board profiles are shared with sdrd
X=$(mktemp -d); trap 'rm -rf "$X"' EXIT; mkdir -p "$X/bin"
printf '#!/bin/sh\necho "hostname $*" >> "%s/calls"\n' "$X" > "$X/bin/hostname"
printf '#!/bin/sh\necho "systemctl $*" >> "%s/calls"\n' "$X" > "$X/bin/systemctl"
printf '#!/bin/sh\necho "dconf $*" >> "%s/calls"\n' "$X" > "$X/bin/dconf"
# nura-efs stubs (the real one has its own test): one finds the EFS of this phone, the other cannot
printf '#!/bin/sh\nmkdir -p "$NURA_ROOT/var/lib/nura/efs/model/unit"; echo "$NURA_ROOT/var/lib/nura/efs/model/unit"\n' > "$X/bin/efs_ok"
printf '#!/bin/sh\necho "no EFS" >&2; exit 1\n' > "$X/bin/efs_fail"; chmod +x "$X"/bin/*
export NURA_EFS_TOOL=$X/bin/efs_ok
fail=0
run() { # name compat expected-rc [efs: ok|fail] [realdir]
  local t=$X/$1; mkdir -p "$t/proc/device-tree" "$t/etc" "$t/run" "$t/var/lib" "$t/usr/share"; cp -r "$S/usr/share/nura" "$P" "$t/usr/share/"
  printf '%s\0qcom,msm8916\0' "$2" > "$t/proc/device-tree/compatible"
  [ "${5:-}" = realdir ] && mkdir -p "$t/var/lib/rmtfs"
  : > "$X/calls"
  PATH=$X/bin:$PATH NURA_ROOT=$t NURA_EFS_TOOL=$X/bin/efs_${4:-ok} sh "$S/usr/local/sbin/nura-board-setup" > "$t/out" 2>&1; local rc=$?
  local link; link=$(readlink "$t/var/lib/rmtfs" 2>/dev/null | sed "s|^$t||")
  if [ "$rc" = "$3" ]; then
    if [ "$3" = 0 ] && [ "$link" != "/var/lib/nura/efs/model/unit" ]; then echo "FAIL [$1]: the link is '$link'"; fail=1
    elif [ "$3" != 0 ] && [ -n "$link" ]; then echo "FAIL [$1]: refused but a link was made: $link"; fail=1
    else echo "ok   [$1] rc=$rc link='${link:--}'"; fi
  else echo "FAIL [$1]: rc=$rc, expected $3: $(head -c 200 "$t/out")"; fail=1; fi
}
run lg_ok 'lg,c50' 0 ok
run wf_ok 'longcheer,l8150' 0 ok
run efs_fails 'lg,c50' 1 fail
run unknown_board 'acme,phone' 1 ok
run real_dir 'lg,c50' 1 ok realdir
# the sound: the audio modules of the board are loaded unless the blacklist of the audio modules is on
for case in on off; do
  t=$X/audio_$case; mkdir -p "$t/proc/device-tree" "$t/etc/modprobe.d" "$t/run" "$t/var/lib/nura/efs/lg,c50" "$t/usr/share"; cp -r "$S/usr/share/nura" "$P" "$t/usr/share/"
  printf 'lg,c50\0qcom,msm8916\0' > "$t/proc/device-tree/compatible"
  [ $case = off ] && : > "$t/etc/modprobe.d/blacklist-audio-unstable.conf"
  PATH=$X/bin:$PATH NURA_ROOT=$t sh "$S/usr/local/sbin/nura-board-setup" >/dev/null 2>&1
  m=$(tr '\n' ' ' < "$t/etc/modules-load.d/nura-board.conf")
  case "$case:$m" in
    on:*q6routing*lm3632_bl*|on:*lm3632_bl*q6routing*) echo "ok   [audio $case] the audio modules are loaded with the board's" ;;
    off:*lm3632_bl*) case "$m" in *q6*|*snd_soc*) echo "FAIL [audio off] audio modules loaded: $m"; fail=1 ;; *) echo "ok   [audio off] the board's modules only" ;; esac ;;
    *) echo "FAIL [audio $case] $m"; fail=1 ;;
  esac
done
# the desktop settings of the board: each board gets its own set as a system database; the next boot changes nothing
for c in 'lg,c50' 'longcheer,l8150'; do
  t=$X/dc_$c; mkdir -p "$t/proc/device-tree" "$t/etc" "$t/run" "$t/var/lib/nura/efs/$c" "$t/usr/share"; cp -r "$S/usr/share/nura" "$P" "$t/usr/share/"
  printf '%s\0qcom,msm8916\0' "$c" > "$t/proc/device-tree/compatible"
  : > "$X/calls"; PATH=$X/bin:$PATH NURA_ROOT=$t sh "$S/usr/local/sbin/nura-board-setup" >/dev/null 2>&1
  first=$(grep -c "^dconf update" "$X/calls"); : > "$X/calls"; PATH=$X/bin:$PATH NURA_ROOT=$t sh "$S/usr/local/sbin/nura-board-setup" >/dev/null 2>&1
  second=$(grep -c "^dconf update" "$X/calls")
  have=$(ls "$t/etc/dconf/db/nura-board.d" 2>/dev/null | tr '\n' ' ')
  case "$c:$have:$first:$second" in
    "lg,c50:10-phosh-suspend 10-screen-on :1:0") echo "ok   [dconf lg] the screen and suspend sets are installed, dconf update once" ;;
    "longcheer,l8150:10-no-auto-suspend 10-phosh-suspend :1:0") echo "ok   [dconf wileyfox] the no-auto-suspend and phosh-suspend sets are installed, dconf update once" ;;
    *) echo "FAIL [dconf $c] have=$have first=$first second=$second"; fail=1 ;;
  esac
done
# the sets the card was built with (--no-lock) are added to every board's
t=$X/dc_extra; mkdir -p "$t/proc/device-tree" "$t/etc/nura" "$t/run" "$t/var/lib/nura/efs/lg,c50" "$t/usr/share"; cp -r "$S/usr/share/nura" "$P" "$t/usr/share/"
printf 'lg,c50\0qcom,msm8916\0' > "$t/proc/device-tree/compatible"; echo no-lock > "$t/etc/nura/dconf-extra"
: > "$X/calls"; PATH=$X/bin:$PATH NURA_ROOT=$t sh "$S/usr/local/sbin/nura-board-setup" >/dev/null 2>&1
have=$(ls "$t/etc/dconf/db/nura-board.d" 2>/dev/null | tr '\n' ' ')
if [ "$have" = "10-no-lock 10-phosh-suspend 10-screen-on " ] && grep -q "disable-lock-screen=true" "$S/usr/share/nura/dconf/no-lock.conf"; then echo "ok   [dconf extra] no-lock is added to the board's sets"; else echo "FAIL [dconf extra] have=$have"; fail=1; fi
grep -q "idle-delay=uint32 0" "$S/usr/share/nura/dconf/screen-on.conf" && grep -q "sleep-inactive-battery-type" "$S/usr/share/nura/dconf/no-auto-suspend.conf" && grep -qx "system-db:nura-board" "$S/etc/dconf/profile/user" && echo "ok   [dconf] the set and the profile are in the overlay" || { echo "FAIL [dconf] set or profile missing"; fail=1; }
# every phone has its own address on the USB network (written for the image's NetworkManager dispatcher)
ck_usb() { local got; got=$(grep -v '^#' "$X/$1/etc/unudhcpd.conf" 2>/dev/null | tr '\n' ' '); if [ "$got" = "$2" ]; then echo "ok   [usb $1] $2"; else echo "FAIL [usb $1] got '$got', want '$2'"; fail=1; fi; }
# both names are in the file: the older image's dispatcher reads the lower case ones, unudhcpd@usb0.service the upper case ones
ck_usb lg_ok "unudhcpd_host_ip=172.16.43.1 unudhcpd_client_ip=172.16.43.2 UNUDHCPD_SERVER=172.16.43.1 UNUDHCPD_CLIENT=172.16.43.2 "
ck_usb wf_ok "unudhcpd_host_ip=172.16.42.1 unudhcpd_client_ip=172.16.42.2 UNUDHCPD_SERVER=172.16.42.1 UNUDHCPD_CLIENT=172.16.42.2 "
if [ "$(grep -h '^UNUDHCPD_SERVER=' "$X/lg_ok/etc/unudhcpd.conf" "$X/wf_ok/etc/unudhcpd.conf" | sort -u | wc -l)" = 2 ]; then echo "ok   [usb] the LG and the Wileyfox have different addresses"; else echo "FAIL [usb] the same address on both"; fail=1; fi
t=$X/usb_again; cp -a "$X/lg_ok" "$t"; touch -d '2020-01-01' "$t/etc/unudhcpd.conf"
printf 'unudhcpd_host_ip=172.16.43.1\nunudhcpd_client_ip=172.16.43.2\nUNUDHCPD_SERVER=172.16.43.1\nUNUDHCPD_CLIENT=172.16.43.2\n' > "$t/etc/unudhcpd.conf"; touch -d '2020-01-01' "$t/etc/unudhcpd.conf"
PATH=$X/bin:$PATH NURA_ROOT=$t NURA_EFS_TOOL=$X/bin/efs_ok sh "$S/usr/local/sbin/nura-board-setup" >/dev/null 2>&1
if [ "$(stat -c %Y "$t/etc/unudhcpd.conf")" = "$(date -d 2020-01-01 +%s)" ]; then echo "ok   [usb] the same address: the file is not rewritten"; else echo "FAIL [usb] rewritten"; fail=1; fi
# a card moved from the LG to the Wileyfox gets the Wileyfox's address back
t=$X/usb_moved; cp -a "$X/lg_ok" "$t"
printf 'longcheer,l8150\0qcom,msm8916\0' > "$t/proc/device-tree/compatible"
PATH=$X/bin:$PATH NURA_ROOT=$t NURA_EFS_TOOL=$X/bin/efs_ok sh "$S/usr/local/sbin/nura-board-setup" >/dev/null 2>&1
ck_usb usb_moved "unudhcpd_host_ip=172.16.42.1 unudhcpd_client_ip=172.16.42.2 UNUDHCPD_SERVER=172.16.42.1 UNUDHCPD_CLIENT=172.16.42.2 "
# NetworkManager's profile of usb0 follows the board's address; the rest of the profile stays
t=$X/usb_nm; cp -a "$X/lg_ok" "$t"; mkdir -p "$t/etc/NetworkManager/system-connections"
printf '[connection]\nid=USB Networking\n[ipv4]\naddress1=172.16.42.1/16\nmethod=manual\n' > "$t/etc/NetworkManager/system-connections/USB Networking.nmconnection"
PATH=$X/bin:$PATH NURA_ROOT=$t NURA_EFS_TOOL=$X/bin/efs_ok sh "$S/usr/local/sbin/nura-board-setup" >/dev/null 2>&1
got=$(grep -E '^(address1|method|id)=' "$t/etc/NetworkManager/system-connections/USB Networking.nmconnection" | tr '\n' ' ')
if [ "$got" = "id=USB Networking address1=172.16.43.1/16 method=manual " ]; then echo "ok   [usb] the NetworkManager profile of usb0 has the board's address"; else echo "FAIL [usb] profile: $got"; fail=1; fi
# usb0 itself: the initramfs left 172.16.42.1/16 on it; the LG gets its own address (and unudhcpd@usb0 is restarted), the
# Wileyfox keeps the one it has (nothing restarted), and a second run changes nothing. `ip` is a stub that keeps the address in a file.
cat > "$X/bin/ip" <<'IP'
#!/bin/sh
echo "ip $*" >> "$IPLOG"
case "$*" in
  "-4 -o addr show dev usb0") [ -s "$IPSTATE" ] && echo "5: usb0    inet $(cat "$IPSTATE") scope global usb0" ;;
  "-4 addr flush dev usb0") : > "$IPSTATE" ;;
  "addr add "*" dev usb0") echo "$3" > "$IPSTATE" ;;
esac
exit 0
IP
chmod +x "$X/bin/ip"
usb0_run() { # name compat
  local t=$X/$1; mkdir -p "$t/proc/device-tree" "$t/etc" "$t/run" "$t/var/lib" "$t/usr/share" "$t/sys/class/net/usb0"; cp -r "$S/usr/share/nura" "$P" "$t/usr/share/"
  printf '%s\0qcom,msm8916\0' "$2" > "$t/proc/device-tree/compatible"
  : > "$X/calls"; : > "$X/iplog"
  IPLOG=$X/iplog IPSTATE=$X/ipstate PATH=$X/bin:$PATH NURA_ROOT=$t sh "$S/usr/local/sbin/nura-board-setup" > "$t/out" 2>&1
}
echo 172.16.42.1/16 > "$X/ipstate"; usb0_run u_lg 'lg,c50'
if [ "$(cat "$X/ipstate")" = 172.16.43.1/16 ] && grep -q "systemctl --no-block try-restart unudhcpd@usb0.service" "$X/calls"; then echo "ok   [usb0 lg] 172.16.42.1 became 172.16.43.1/16 and unudhcpd@usb0 was restarted"; else echo "FAIL [usb0 lg] state=$(cat "$X/ipstate") calls=$(cat "$X/calls")"; fail=1; fi
IPLOG=$X/iplog IPSTATE=$X/ipstate; export IPLOG IPSTATE
: > "$X/calls"; : > "$X/iplog"; PATH=$X/bin:$PATH NURA_ROOT=$X/u_lg sh "$S/usr/local/sbin/nura-board-setup" >/dev/null 2>&1
if ! grep -q "unudhcpd" "$X/calls" && ! grep -qE "addr (add|flush)" "$X/iplog"; then echo "ok   [usb0 lg again] nothing re-addressed, nothing restarted"; else echo "FAIL [usb0 lg again] $(cat "$X/iplog" "$X/calls")"; fail=1; fi
echo 172.16.42.1/16 > "$X/ipstate"; usb0_run u_wf 'longcheer,l8150'
if [ "$(cat "$X/ipstate")" = 172.16.42.1/16 ] && ! grep -qE "addr (add|flush)" "$X/iplog" && grep -q try-restart "$X/calls"; then echo "ok   [usb0 wileyfox] keeps 172.16.42.1 (the file is new, so the server is restarted once)"; else echo "FAIL [usb0 wileyfox] state=$(cat "$X/ipstate") ip=$(cat "$X/iplog") calls=$(cat "$X/calls")"; fail=1; fi
# a second run changes nothing and does not reload the modules
: > "$X/calls"; PATH=$X/bin:$PATH NURA_ROOT=$X/lg_ok sh "$S/usr/local/sbin/nura-board-setup" >/dev/null 2>&1
if ! grep -q systemctl "$X/calls"; then echo "ok   [again] no module reload"; else echo "FAIL [again] reloaded"; fail=1; fi
exit $fail
