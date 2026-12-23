#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_fetch_firmware.sh - fetch_firmware.py against a local HTTP server that supports range requests: a ZIP with a big dummy
# member and NON-HLOS.bin (a FAT image with image/modem.mdt ...). Checks that the image is taken, verified and cached, that the
# ZIP is NOT downloaded whole, and that a wrong hash writes nothing. Exit code 0 = every case behaved as it should.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); F=$HERE/../fetch_firmware.py
command -v mcopy >/dev/null && command -v mformat >/dev/null || { echo "skip: mtools not installed"; exit 0; }
X=$(mktemp -d); trap 'kill $SRV 2>/dev/null; rm -rf "$X"' EXIT; fail=0
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1"; echo "     got:  $2"; echo "     want: $3"; fail=1; fi; }
has() { case "$2" in *"$3"*) echo "ok   $1" ;; *) echo "FAIL $1"; echo "     got:  $2"; echo "     want to contain: $3"; fail=1 ;; esac; }

# the fake factory ZIP: a FAT image NON-HLOS.bin (image/modem.mdt, modem.b00, mba.mbn) and 6 MB of other things
mkdir -p "$X/src"; echo "the mdt of a test phone" > "$X/src/modem.mdt"; head -c 3000 /dev/urandom > "$X/src/modem.b00"; echo "mba" > "$X/src/mba.mbn"
mformat -C -f 1440 -i "$X/NON-HLOS.bin" :: ; mmd -i "$X/NON-HLOS.bin" ::image
for f in modem.mdt modem.b00 mba.mbn; do mcopy -i "$X/NON-HLOS.bin" "$X/src/$f" "::image/$f"; done
python3 - "$X" << 'EOF'
import sys, zipfile, os
x = sys.argv[1]
with zipfile.ZipFile(x + "/factory.zip", "w") as z:
    z.writestr("system.img", os.urandom(6 * 2**20), compress_type=zipfile.ZIP_STORED)   # the big member: must not be read
    z.write(x + "/NON-HLOS.bin", "NON-HLOS.bin", compress_type=zipfile.ZIP_DEFLATED)
    z.writestr("boot.img", os.urandom(2**20), compress_type=zipfile.ZIP_STORED)
EOF
SHA=$(sha256sum "$X/src/modem.mdt" | cut -d' ' -f1)
# a server with range requests that counts the bytes it sends
cat > "$X/srv.py" << 'EOF'
import http.server, os, re, sys
ROOT, LOG = sys.argv[1], sys.argv[2]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        p = os.path.join(ROOT, self.path.lstrip("/").split("?")[0]); d = open(p, "rb").read()
        m = re.match(r"bytes=(\d+)-(\d+)", self.headers.get("Range", ""))
        if not m: self.send_response(200); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d); open(LOG, "a").write("%d\n" % len(d)); return
        a, b = int(m.group(1)), min(int(m.group(2)), len(d) - 1); part = d[a:b + 1]
        self.send_response(206); self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, len(d))); self.send_header("Content-Length", str(len(part))); self.end_headers()
        self.wfile.write(part); open(LOG, "a").write("%d\n" % len(part))
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[3])), H).serve_forever()
EOF
PORT=$((20000 + RANDOM % 20000)); : > "$X/served"
python3 "$X/srv.py" "$X" "$X/served" $PORT & SRV=$!; sleep 1
table() {   # table HASH -> a firmware table with one image whose source is the local ZIP
cat > "$X/table.json" << EOF
{"images": {"test-phone": {"phone": "test,phone", "name": "a test phone", "modem_mdt_sha256": "$1", "manifest": "man",
  "source": {"type": "zip-range", "url": "http://127.0.0.1:$PORT/factory.zip", "member": "NON-HLOS.bin", "fat_dir": "image"}}}}
EOF
}
run() { NURA_FW_TABLE_JSON=$X/table.json NURA_FW_CACHE=$X/cache python3 "$F" "$@" 2>&1; }

table "$SHA"
ck "path before: not cached" "$(run path test-phone >/dev/null; echo $?)" 1
o=$(run fetch test-phone); r=$?
ck "fetch: succeeds" "$r" 0
has "fetch: says the hash matches" "$o" "matches"
ck "fetch: modem.mdt is the one of the image" "$(cat "$X/cache/test-phone/modem.mdt")" "the mdt of a test phone"
ck "fetch: modem.b00 is byte for byte the one of the image" "$(cmp "$X/cache/test-phone/modem.b00" "$X/src/modem.b00" && echo same)" same
ck "fetch: mba.mbn too" "$(cat "$X/cache/test-phone/mba.mbn")" mba
ck "fetch: SOURCE.txt is written" "$([ -s "$X/cache/test-phone/SOURCE.txt" ] && echo yes)" yes
ck "fetch: other files of the ZIP are not in the output" "$(ls "$X/cache/test-phone" | grep -c -E 'system|boot')" 0
total=$(awk '{s+=$1} END {print s}' "$X/served"); zipsize=$(stat -c %s "$X/factory.zip")
ck "the ZIP is not downloaded whole: $total of $zipsize bytes were served" "$([ "$total" -lt $((zipsize / 3)) ] && echo less)" less
ck "path after: the directory" "$(run path test-phone)" "$X/cache/test-phone"
has "fetch again: the cache is used" "$(run fetch test-phone)" "in the cache already"
# a wrong hash: refused, nothing written
table "0000000000000000000000000000000000000000000000000000000000000000"
rm -rf "$X/cache"
o=$(run fetch test-phone); r=$?
ck "wrong hash: fetch fails" "$([ $r -ne 0 ] && echo failed)" failed
has "wrong hash: says it is not that firmware" "$o" "not that firmware"
ck "wrong hash: nothing is written" "$([ -e "$X/cache/test-phone" ] || [ -e "$X/cache/test-phone.part" ] && echo written || echo nothing)" nothing
exit $fail
