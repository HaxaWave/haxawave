#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# test_fetch_captcha.sh - the link of an lgrom-like page in a real (headless) Chrome, against a local fake of the site. The page's
# captcha is invisible (the page gets its token by itself) or needs a person (the page's button, which a script of the fake page
# "presses" after a few seconds, as a person would). Exit code 0 = every case behaved as it should.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); F=$HERE/../fetch_firmware.py
B=""; for c in google-chrome google-chrome-stable chromium chromium-browser chrome; do command -v $c >/dev/null && { B=$c; break; }; done
[ -n "$B" ] || { echo "skip: no Chrome/Chromium"; exit 0; }
X=$(mktemp -d); trap 'kill $SRV 2>/dev/null; rm -rf "$X"' EXIT; fail=0
ck() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1"; echo "     got:  $2"; echo "     want: $3"; fail=1; fi; }
has() { case "$2" in *"$3"*) echo "ok   $1" ;; *) echo "FAIL $1"; echo "     got:  $2"; echo "     want to contain: $3"; fail=1 ;; esac; }
PORT=$((20000 + RANDOM % 20000))
cat > "$X/srv.py" << 'EOF'
import http.server, json, sys, urllib.parse
PORT = int(sys.argv[1])
PAGE = """<html><body><script>var CSRF = {"X-CSRF-TOKEN": "csrf123"};</script>
<button id=b>I am not a robot</button>
<script>
var mode = new URLSearchParams(location.search).get('mode'), click = +new URLSearchParams(location.search).get('click');
window.grecaptcha = {ready: f => f(), execute: () => Promise.resolve(mode == 'v3' ? 'tok' : '')};
document.getElementById('b').onclick = async () => {
  const r = await fetch('/downloadnow', {method: 'POST', headers: {'X-CSRF-TOKEN': 'csrf123', 'Content-Type': 'application/x-www-form-urlencoded'},
                                         body: new URLSearchParams({id: '1', token: 'human'})});
  await r.json();
};
if (click) setTimeout(() => document.getElementById('b').click(), click);
</script></body></html>"""
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        d = PAGE.encode(); self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
    def do_POST(self):
        body = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
        ok = body.get("token", [""])[0] in ("tok", "human") and self.headers.get("X-CSRF-TOKEN") == "csrf123"
        d = json.dumps({"code": 200, "url": "http://127.0.0.1:%d/test.kdz" % PORT} if ok else {"code": 604}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
EOF
python3 "$X/srv.py" $PORT & SRV=$!; sleep 1
table() {   # table QUERY
cat > "$X/table.json" << EOF
{"images": {"t": {"phone": "test,phone", "name": "t", "modem_mdt_sha256": "0", "manifest": "m",
  "source": {"type": "lgrom", "page": "http://127.0.0.1:$PORT/firmware/T/X/1?$1", "post": {"id": "1"}, "recaptcha_sitekey": "k"}}}}
EOF
}
run() { NURA_FW_TABLE_JSON=$X/table.json NURA_FW_AUTO_SECONDS=2 NURA_FW_BROWSER_FLAGS="--headless=new" timeout 120 python3 "$F" link t --browser "$B" "$@" 2>&1; }
WANT="http://127.0.0.1:$PORT/test.kdz"

table "mode=v3"
o=$(run); r=$?
ck "invisible captcha: the link comes by itself" "$(echo "$o" | tail -1)" "$WANT"
case "$o" in *"wants a person"*) echo "FAIL invisible captcha: it asked for a person"; fail=1 ;; *) echo "ok   invisible captcha: nobody is asked for anything" ;; esac

table "mode=human&click=5000"
o=$(run --wait 60); r=$?
ck "captcha for a person, solved after 5 s: the link comes" "$(echo "$o" | tail -1)" "$WANT"
has "captcha for a person: the owner is told what to do" "$o" "solve the captcha"

table "mode=human"
o=$(run --wait 6); r=$?
ck "captcha for a person, nobody solves it: fails" "$([ $r -ne 0 ] && echo failed)" failed
has "nobody solves it: says so" "$o" "nobody solved the captcha"
case "$o" in *"$WANT"*) echo "FAIL nobody solves it: a link was made"; fail=1 ;; *) echo "ok   nobody solves it: no link" ;; esac

o=$(run --wait 0); r=$?
ck "captcha for a person, --wait 0: fails at once" "$([ $r -ne 0 ] && echo failed)" failed
has "--wait 0: says that waiting is off" "$o" "waiting for a person is off"
ck "the browser is gone after the runs" "$(ls -d /tmp/nura-lgrom-* 2>/dev/null | wc -l)" 0
exit $fail
