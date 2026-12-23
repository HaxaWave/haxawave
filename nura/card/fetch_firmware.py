#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""fetch_firmware.py - the modem firmware of a phone, for the card that is being made. Run on the PC, by the owner.

We distribute no firmware. The owner takes it from the public source named in firmware_table.json, and this script reads
from that source only the modem partition (about 30 MB): a ZIP or a KDZ of 0.7-1.1 GB is never downloaded whole, its
members are read with HTTP range requests. What it took is accepted only when sha256 of modem.mdt equals the table's value;
nothing else is ever written to the output directory.

  fetch_firmware.py list                      the images the table knows and where each can be had
  fetch_firmware.py fetch KEY [KEY...]        into the cache (default ~/.cache/nura/fw/KEY/; NURA_FW_CACHE or --cache)
  fetch_firmware.py fetch --phone lg,c50      every image of that phone model
  fetch_firmware.py path KEY                  the cache directory of KEY, if it holds a verified image (exit 1 if not)
  fetch_firmware.py keys [--public]           the names of the images (those with a public source)
  options for fetch: --kdz FILE   (LG) take the modem partition from a KDZ the owner already has
                     --force      fetch again although the cache holds the image

Sources: 'zip-range' (Wileyfox: the Internet Archive keeps the factory ZIP), 'lgrom' (LG: lgrom.com, whose download page
has an invisible reCAPTCHA v3 - nothing is solved or typed: the owner's own Chromium-family browser is opened on the page
with a throw-away profile, it gets the token by itself a few seconds later, and the link the page gives is used for range
requests; the owner is not asked for anything), 'partition' (no public source: the phone's own partition, see
qcom-sdr-fw-fetch on the phone).
Needs: python3, mtools (mcopy) or 7z, git (for kdztools, GPL, pinned commit, only for LG), for lgrom a Chrome/Chromium."""
import argparse, base64, select, hashlib, http.client, io, json, os, shutil, socket, ssl, struct, subprocess, sys, tempfile, time, urllib.parse, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = json.load(open(os.environ.get("NURA_FW_TABLE_JSON") or os.path.join(HERE, "firmware_table.json")))["images"]   # the variable is for the tests
CACHE = os.environ.get("NURA_FW_CACHE", os.path.expanduser("~/.cache/nura/fw"))
KDZTOOLS_REPO, KDZTOOLS_COMMIT = "https://github.com/ehem/kdztools.git", "4eaa7f711512ec2887a81e220155c0915205d980"


def log(msg):
    print("fetch_firmware: %s" % msg, flush=True)


# ---------------------------------------------------------------- HTTP range reads
class RangeFile:
    """A read-only, seekable view of a remote file, read with range requests. read() always has a length: the file is never
    read 'to the end' (that would be the whole ZIP/KDZ)."""
    BLOCK = 256 * 1024

    def __init__(self, url, retries=10):
        self.url, self.retries, self.conn, self.base, self.pos = url, retries, None, 0, 0
        self.cache = {}
        data, rng = self._get(0, 0)
        self.size = int(rng.split("/")[1])
        self.length = self.size

    def _open(self, u):
        p = urllib.parse.urlsplit(u)
        self.scheme, self.host, self.path = p.scheme, p.netloc, p.path + ("?" + p.query if p.query else "")
        cls = http.client.HTTPConnection if p.scheme == "http" else http.client.HTTPSConnection
        self.conn = cls(self.host, timeout=90)

    def _get(self, a, b):
        redirects = 0
        for attempt in range(self.retries):
            try:
                if self.conn is None:
                    self._open(self.url)
                self.conn.request("GET", self.path, headers={"Range": "bytes=%d-%d" % (a, b), "User-Agent": "Mozilla/5.0"})
                r = self.conn.getresponse(); d = r.read()
                if r.status in (301, 302, 303, 307, 308) and redirects < 6:
                    redirects += 1
                    self.url = urllib.parse.urljoin("%s://%s%s" % (self.scheme, self.host, self.path), r.getheader("Location"))
                    self.conn = None
                    continue
                if r.status == 429:
                    raise SystemExit("the host answers 429 (a daily request limit, e.g. Cloudflare error 1027): run this again tomorrow")
                if r.status != 206:
                    raise IOError("HTTP %d" % r.status)
                return d, r.getheader("Content-Range")
            except SystemExit:
                raise
            except Exception as e:
                log("retry %d/%d at byte %d: %s" % (attempt + 1, self.retries, a, e))
                try:
                    self.conn.close()
                except Exception:
                    pass
                self.conn = None
                time.sleep(min(2 * (attempt + 1), 15))
        raise SystemExit("giving up at byte %d of %s" % (a, self.url[:80]))

    def sub(self, off, length):
        s = RangeFile.__new__(RangeFile); s.__dict__.update(self.__dict__)
        s.base, s.length, s.pos = self.base + off, length, 0
        return s

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.length + off
        return self.pos

    def read(self, n=-1):
        if n is None or n < 0:
            return b""
        n = max(0, min(n, self.length - self.pos))
        if n == 0:
            return b""
        a = self.base + self.pos
        if n >= self.BLOCK:
            d, _ = self._get(a, a + n - 1)
        else:
            out = bytearray(); p = a
            while p < a + n:
                blk = p // self.BLOCK
                if blk not in self.cache:
                    s = blk * self.BLOCK
                    self.cache[blk], _ = self._get(s, min(s + self.BLOCK, self.size) - 1)
                    if len(self.cache) > 16:
                        self.cache.pop(next(iter(self.cache)))
                page = self.cache[blk]; o = p - blk * self.BLOCK
                take = min(len(page) - o, a + n - p)
                out += page[o:o + take]; p += take
            d = bytes(out)
        self.pos += len(d)
        return d

    def readinto(self, b):
        d = self.read(len(b)); b[:len(d)] = d
        return len(d)


# ---------------------------------------------------------------- ZIP member by range requests
def zip_member(rf, name):
    tail_len = min(rf.size, 65536 + 22)
    rf.seek(rf.size - tail_len); tail = rf.read(tail_len)
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        sys.exit("not a ZIP (no end-of-central-directory record)")
    _, _, _, _, total, cdsize, cdoff, _ = struct.unpack("<4sHHHHIIH", tail[i:i + 22])
    if cdoff == 0xFFFFFFFF:                       # ZIP64
        j = tail.rfind(b"PK\x06\x07")
        z64, = struct.unpack("<Q", tail[j + 8:j + 16])
        rf.seek(z64); rec = rf.read(56)
        total, cdsize, cdoff = struct.unpack("<QQQ", rec[24:48])
    rf.seek(cdoff); cd = rf.read(cdsize)
    p = 0
    while p < len(cd) and cd[p:p + 4] == b"PK\x01\x02":
        (_, _, _, flag, meth, _, _, crc, csz, usz, nl, el, cl, _, _, _, off) = struct.unpack("<4sHHHHHHIIIHHHHHII", cd[p:p + 46])
        nm = cd[p + 46:p + 46 + nl].decode("utf8", "replace")
        if nm == name:
            ex = cd[p + 46 + nl:p + 46 + nl + el]; q = 0
            while q + 4 <= len(ex):
                tag, ln = struct.unpack("<HH", ex[q:q + 4])
                if tag == 1:
                    f = ex[q + 4:q + 4 + ln]; k = 0
                    if usz == 0xFFFFFFFF: usz, = struct.unpack("<Q", f[k:k + 8]); k += 8
                    if csz == 0xFFFFFFFF: csz, = struct.unpack("<Q", f[k:k + 8]); k += 8
                    if off == 0xFFFFFFFF: off, = struct.unpack("<Q", f[k:k + 8])
                q += 4 + ln
            rf.seek(off); h = rf.read(30)
            n2, e2 = struct.unpack("<HH", h[26:30])
            rf.seek(off + 30 + n2 + e2)
            log("reading %s: %d MB compressed of the %d MB ZIP" % (name, csz // 2**20, rf.size // 2**20))
            data = rf.read(csz)
            if meth == 8:
                data = zlib.decompress(data, -15)
            elif meth != 0:
                sys.exit("unsupported ZIP method %d" % meth)
            if len(data) != usz or zlib.crc32(data) & 0xFFFFFFFF != crc:
                sys.exit("the member %s is damaged (size or CRC32)" % name)
            return data
        p += 46 + nl + el + cl
    sys.exit("the ZIP has no member %s" % name)


# ---------------------------------------------------------------- a FAT image of a modem partition -> the split files
def fat_files(image_path, fat_dir):
    """The files modem.* and mba.mbn of a FAT image (mtools or 7z); returns {name: bytes}."""
    tmp = tempfile.mkdtemp(prefix="nura-fat-")
    try:
        if shutil.which("mcopy"):
            subprocess.run(["mcopy", "-s", "-n", "-i", image_path, "::", tmp + "/"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif shutil.which("7z"):
            subprocess.run(["7z", "x", "-y", "-o" + tmp, image_path], check=True, stdout=subprocess.DEVNULL)
        else:
            sys.exit("need mtools (mcopy) or 7z to read the FAT image of the modem partition")
        src = os.path.join(tmp, fat_dir) if fat_dir else tmp
        if not os.path.isdir(src):
            sys.exit("the FAT image has no directory %r" % fat_dir)
        return {n: open(os.path.join(src, n), "rb").read() for n in sorted(os.listdir(src)) if n.startswith("modem.") or n == "mba.mbn"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- the check and the write (the only place that writes)
def accept(key, files, out_dir, source_note):
    img = TABLE[key]
    if "modem.mdt" not in files:
        sys.exit("no modem.mdt in what was read")
    got = hashlib.sha256(files["modem.mdt"]).hexdigest()
    if got != img["modem_mdt_sha256"]:
        sys.exit("modem.mdt is %s, the table wants %s for %s: this is not that firmware - nothing written" % (got[:16], img["modem_mdt_sha256"][:16], key))
    if "mba_sha256" in img and hashlib.sha256(files.get("mba.mbn", b"")).hexdigest() != img["mba_sha256"]:
        sys.exit("mba.mbn does not match the table - nothing written")
    tmp = out_dir.rstrip("/") + ".part"
    shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
    for n, d in files.items():
        open(os.path.join(tmp, n), "wb").write(d)
    open(os.path.join(tmp, "SOURCE.txt"), "w").write("%s\n%s\nmodem.mdt sha256 %s (checked against firmware_table.json)\n" % (img["name"], source_note, got))
    shutil.rmtree(out_dir, ignore_errors=True)
    os.rename(tmp, out_dir)
    log("%s: %d files, modem.mdt sha256 %s... matches -> %s" % (key, len(files), got[:16], out_dir))


# ---------------------------------------------------------------- the sources
def from_zip_range(key, out_dir):
    src = TABLE[key]["source"]
    rf = RangeFile(src["url"])
    data = zip_member(rf, src["member"])
    tmp = tempfile.mkdtemp(prefix="nura-img-")
    try:
        p = os.path.join(tmp, "member.img"); open(p, "wb").write(data)
        files = fat_files(p, src.get("fat_dir"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    accept(key, files, out_dir, "taken from %s (member %s, range requests)" % ("http" + src["url"].split("/http")[-1], src["member"]))


def kdztools():
    d = os.environ.get("KDZTOOLS") or os.path.join(os.path.dirname(CACHE.rstrip("/")), "kdztools")
    if not os.path.exists(os.path.join(d, "undz.py")):
        if not shutil.which("git"):
            sys.exit("need git to fetch kdztools (or set KDZTOOLS=DIR of https://github.com/ehem/kdztools)")
        log("fetching kdztools (pinned %s) into %s" % (KDZTOOLS_COMMIT[:8], d))
        os.makedirs(os.path.dirname(d), exist_ok=True)
        subprocess.run(["git", "clone", "-q", KDZTOOLS_REPO, d], check=True)
        subprocess.run(["git", "-C", d, "checkout", "-q", KDZTOOLS_COMMIT], check=True)
    sys.path.insert(0, d); sys.path.insert(0, os.path.join(d, "libexec"))


def modem_from_kdz(rf, dz_name_hint=None):
    """The modem partition (a FAT image, bytes) out of a KDZ (a RangeFile or a local file object): only the DZ chunk headers
    and the chunks of the modem slice are read. The checks of undz are kept, except a zero CRC32 (old DZ files have none):
    the MD5 of every chunk is always checked."""
    kdztools()
    import unkdz, undz
    size = rf.size
    k = unkdz.KDZFileTools(); k.infile = rf; k.kdz_length = size
    k.header_type = k.kdz_header[rf.read(8)]
    k.getPartitions()
    dz = next(p for p in k.partitions if p["name"].endswith(b".dz"))
    sub = rf.sub(dz["offset"], dz["length"])
    real_open = io.open
    io.open = lambda name, *a, **kw: sub if name == "remote:dz" else real_open(name, *a, **kw)
    ok = [0]
    def _extract(self):
        self.dz.dzfile.seek(self.dataOffset, io.SEEK_SET)
        buf = zlib.decompress(self.dz.dzfile.read(self.dataSize))
        if self.crc32 and zlib.crc32(buf) & 0xFFFFFFFF != self.crc32:
            sys.exit("CRC32 mismatch in a chunk of the DZ")
        if any(self.md5):
            if hashlib.md5(buf).digest() != self.md5:
                sys.exit("MD5 mismatch in a chunk of the DZ")
            ok[0] += 1
        return buf
    undz.UNDZChunk.extract = _extract
    try:
        d = undz.UNDZFile("remote:dz")
    finally:
        io.open = real_open
    sl = next(s for s in d.slices if (s.getSliceName().decode() if isinstance(s.getSliceName(), bytes) else s.getSliceName()).split(".")[0] == "modem")
    tmp = tempfile.mkdtemp(prefix="nura-modem-")
    part = os.path.join(tmp, "modem.img")
    with real_open(part, "wb") as f:
        sl.extractSlice(f, part)
    log("the modem slice of %s: %d B, %d chunks verified by MD5" % (dz["name"].decode(), os.path.getsize(part), ok[0]))
    return tmp, part


class LocalFile:
    """A local KDZ as the same interface as RangeFile."""
    def __init__(self, path):
        self.f = open(path, "rb"); self.size = os.path.getsize(path); self.length = self.size; self.base = 0; self.pos = 0
    def sub(self, off, length):
        s = LocalFile.__new__(LocalFile); s.__dict__.update(self.__dict__); s.base, s.length, s.pos = off, length, 0; return s
    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.length + off; return self.pos
    def read(self, n=-1):
        if n is None or n < 0: return b""
        n = max(0, min(n, self.length - self.pos)); self.f.seek(self.base + self.pos); d = self.f.read(n); self.pos += len(d); return d
    def readinto(self, b):
        d = self.read(len(b)); b[:len(d)] = d; return len(d)


def from_kdz(key, rf, out_dir, note):
    src = TABLE[key]["source"]
    if "kdz_size" in src and rf.size != src["kdz_size"]:
        sys.exit("the KDZ is %d bytes, %s is %d: another firmware" % (rf.size, key, src["kdz_size"]))
    tmp, part = modem_from_kdz(rf)
    try:
        files = fat_files(part, "image")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    accept(key, files, out_dir, note)


# ---- lgrom: the link made by the owner's own browser (Chromium family, DevTools protocol, a throw-away profile)
class WebSocket:
    """A minimal client (RFC 6455): text frames, masked, enough for the DevTools protocol."""
    def __init__(self, url, timeout=60):
        u = urllib.parse.urlsplit(url)
        self.s = socket.create_connection((u.hostname, u.port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n"
                        % (u.path, u.hostname, u.port, key)).encode())
        head = b""
        while b"\r\n\r\n" not in head:
            c = self.s.recv(1)
            if not c:
                raise IOError("websocket handshake failed")
            head += c
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise IOError("websocket refused: %s" % head.split(b"\r\n")[0])

    def send(self, text):
        d = text.encode(); n = len(d); hdr = bytearray([0x81])
        if n < 126: hdr.append(0x80 | n)
        elif n < 65536: hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else: hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.s.sendall(bytes(hdr) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(d)))

    def _read(self, n):
        b = b""
        while len(b) < n:
            c = self.s.recv(n - len(b))
            if not c:
                raise IOError("websocket closed")
            b += c
        return b

    def recv(self, timeout=None):
        """The next text message; with a timeout (seconds), None when nothing arrives (nothing is consumed then)."""
        if timeout is not None and not select.select([self.s], [], [], timeout)[0]:
            return None
        msg = b""
        while True:
            h = self._read(2); fin, op = h[0] & 0x80, h[0] & 0x0F; n = h[1] & 0x7F
            if n == 126: n, = struct.unpack(">H", self._read(2))
            elif n == 127: n, = struct.unpack(">Q", self._read(8))
            d = self._read(n)
            if op == 8: raise IOError("websocket closed by the browser")
            if op == 9: continue
            msg += d
            if fin: return msg.decode("utf8", "replace")

    def close(self):
        try: self.s.close()
        except OSError: pass


# What the page does when the captcha is invisible (reCAPTCHA v3): it gets a token by itself and posts its own request.
AUTO_JS = """(async () => {
    const t0 = Date.now(); let tok = '';
    while (Date.now() - t0 < @SECS@) {
        try { tok = await Promise.race([new Promise(res => grecaptcha.ready(() => grecaptcha.execute('@SITEKEY@').then(res).catch(() => res('')))),
                                        new Promise(res => setTimeout(() => res(''), 4000))]); } catch (e) { tok = ''; }
        if (tok) break; await new Promise(r => setTimeout(r, 500));
    }
    if (!tok) return JSON.stringify({error: 'the page gave no captcha token without a person'});
    const csrf = (document.documentElement.innerHTML.match(/X-CSRF-TOKEN"\\s*:\\s*"([^"]+)"/) || [])[1];
    const rr = await fetch(location.origin + '/downloadnow', {method: 'POST', headers: {'X-CSRF-TOKEN': csrf,
        'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
        body: new URLSearchParams(Object.assign(@POST@, {token: tok}))});
    const j = await rr.json();
    return JSON.stringify(j.code == 200 ? {url: j.url} : {error: 'the site answered code ' + j.code + ' ' + (j.message || '')});
})()"""


def find_browser(browser):
    for cand in (browser, "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome", "brave-browser", "microsoft-edge"):
        if cand and shutil.which(cand):
            return shutil.which(cand)
    sys.exit("no Chrome/Chromium found: give --browser PATH, or take the KDZ yourself and use --kdz FILE")


def lgrom_link(src, browser=None, keep=False, wait=600):
    """The download link of the lgrom page, made in the owner's Chromium-family browser (a throw-away profile).
    1. Automatically: the page has an invisible reCAPTCHA v3 - it gets its token by itself, the page's own request is posted.
    2. When the site wants a person (no token, or it refuses it): the window stays open on the page, the owner solves the
       captcha and presses the page's download button, and this waits (up to `wait` seconds; 0 = do not wait) for the
       page's own answer of /downloadnow, whose link it takes. Nothing is solved or typed by this script, and the browser
       is not allowed to download the file itself."""
    chrome = find_browser(browser)
    profile = tempfile.mkdtemp(prefix="nura-lgrom-")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    log("opening %s in %s (a throw-away profile)" % (src["page"], os.path.basename(chrome)))
    flags = os.environ.get("NURA_FW_BROWSER_FLAGS", "").split()      # for the tests: --headless=new
    proc = subprocess.Popen([chrome, "--user-data-dir=" + profile, "--no-first-run", "--no-default-browser-check", "--disable-sync",
                             "--remote-debugging-port=%d" % port, "--remote-allow-origins=*", "--window-size=900,700"] + flags + [src["page"]],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sockets = []
    try:
        def devtools(path):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=2); c.request("GET", path)
            r = json.loads(c.getresponse().read()); c.close(); return r
        tgt = None
        for _ in range(240):
            if proc.poll() is not None:
                sys.exit("the browser exited at once (no display? run this on the desktop, or use --kdz FILE)")
            try:
                tgt = next((t for t in devtools("/json/list") if t["type"] == "page" and src["page"].split("//")[1].split("/")[0] in t["url"]), None)
                if tgt: break
            except Exception:
                pass
            time.sleep(0.5)
        if not tgt:
            sys.exit("the browser did not show the page within 2 minutes (is the site reachable?)")
        n = [0]
        events = []                                     # what the browser says about the page (the requests it makes), kept for stage 2
        def call(ws, method, params=None, expect=True, timeout=30):
            n[0] += 1; mid = n[0]
            ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
            end = time.time() + timeout
            while expect and time.time() < end:
                m = ws.recv(timeout=1)
                if m is None:
                    continue
                r = json.loads(m)
                if r.get("id") == mid:
                    return r
                if "method" in r and ws is not bws:
                    events.append(r)
            return None
        bws = None
        try:                                            # the browser may not download the file the page opens: only the link is wanted
            bws = WebSocket(devtools("/json/version")["webSocketDebuggerUrl"], timeout=30); sockets.append(bws)
            call(bws, "Browser.setDownloadBehavior", {"behavior": "deny"})
        except Exception as e:
            log("could not forbid downloads in the browser (%s): it may start downloading the file; close that tab" % e)
        ws = WebSocket(tgt["webSocketDebuggerUrl"], timeout=90); sockets.append(ws)
        def evaluate(expression, await_promise=False, timeout=30):
            r = call(ws, "Runtime.evaluate", {"expression": expression, "awaitPromise": await_promise, "returnByValue": True}, timeout=timeout)
            return None if not r or "error" in r else r.get("result", {}).get("result", {}).get("value")
        call(ws, "Network.enable")                      # from now on the page's own request /downloadnow is seen, whenever it is made
        # 1. automatically
        auto = float(os.environ.get("NURA_FW_AUTO_SECONDS", "30"))
        js = AUTO_JS.replace("@SECS@", str(int(auto * 1000))).replace("@SITEKEY@", src.get("recaptcha_sitekey", "")).replace("@POST@", json.dumps(src["post"]))
        res = None
        t_end = time.time() + auto + 45
        while time.time() < t_end:                      # the page may reload once while it starts: try until it answers
            if evaluate("document.readyState + '|' + typeof grecaptcha") == "complete|object":
                v = evaluate(js, True, timeout=auto + 20)
                if v:
                    res = json.loads(v); break
            time.sleep(1)
        if res and "url" in res:
            return res["url"]
        why = (res or {}).get("error", "the page did not become ready")
        # 2. a person
        if wait <= 0:
            sys.exit("%s, and waiting for a person is off (--wait 0): take the KDZ yourself and use --kdz FILE" % why)
        log("the site wants a person (%s)." % why)
        log(">>> In the browser window that is open: solve the captcha if there is one and press the download button of the page."
            " Waiting up to %d s; the file itself will not be downloaded by the browser." % wait)
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "Nura: firmware", "Solve the captcha in the open browser window and press Download"], check=False)
        call(ws, "Page.bringToFront", expect=False)
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):      # a window manager often keeps a new window behind the others
            subprocess.run(["xdotool", "search", "--onlyvisible", "--pid", str(proc.pid), "windowactivate"], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pending, deadline, quiet = {}, time.time() + wait, True
        while time.time() < deadline:
            if not events:
                m = ws.recv(timeout=1)
                if m is None:
                    quiet = False                       # the events of stage 1 are done; the answers from now on are the person's
                    continue
                events.append(json.loads(m))
            e = events.pop(0); p = e.get("params", {})
            if e.get("method") == "Network.responseReceived" and urllib.parse.urlsplit(p["response"]["url"]).path.endswith("/downloadnow"):
                pending[p["requestId"]] = 1
                if not quiet:
                    log("the page asked the site for the link (HTTP %s)" % p["response"].get("status"))
            elif e.get("method") == "Network.loadingFinished" and p.get("requestId") in pending:
                del pending[p["requestId"]]
                r = call(ws, "Network.getResponseBody", {"requestId": p["requestId"]})
                try:
                    j = json.loads(r["result"]["body"])
                except Exception:
                    continue
                if j.get("code") == 200 and j.get("url"):
                    log("the page gave the link")
                    return j["url"]
                if not quiet:
                    log("the site answered code %s %s: try again in the window" % (j.get("code"), j.get("message", "")))
        sys.exit("nobody solved the captcha within %d s: nothing fetched (take the KDZ yourself and use --kdz FILE)" % wait)
    finally:
        for w in sockets:
            w.close()
        if not keep:
            proc.terminate()
            try: proc.wait(timeout=10)
            except Exception: proc.kill()
            shutil.rmtree(profile, ignore_errors=True)


def from_lgrom(key, out_dir, kdz=None, browser=None, wait=600):
    src = TABLE[key]["source"]
    if kdz:
        return from_kdz(key, LocalFile(kdz), out_dir, "taken from the KDZ %s given by the owner" % os.path.basename(kdz))
    link = lgrom_link(src, browser, wait=wait)
    log("the link is made by the owner's browser (%d characters, host %s)" % (len(link), urllib.parse.urlsplit(link).netloc))
    from_kdz(key, RangeFile(link), out_dir, "taken from lgrom.com (%s) with a link made by the owner's browser; range requests, only the modem partition" % src["page"])


# ---------------------------------------------------------------- the commands
def cache_dir(key):
    return os.path.join(CACHE, key)


def verified(key, d=None):
    d = d or cache_dir(key)
    p = os.path.join(d, "modem.mdt")
    return os.path.exists(p) and hashlib.sha256(open(p, "rb").read()).hexdigest() == TABLE[key]["modem_mdt_sha256"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    f = sub.add_parser("fetch"); f.add_argument("keys", nargs="*"); f.add_argument("--phone"); f.add_argument("--kdz"); f.add_argument("--browser"); f.add_argument("--force", action="store_true"); f.add_argument("--wait", type=int, default=600)
    li = sub.add_parser("link"); li.add_argument("key"); li.add_argument("--browser"); li.add_argument("--wait", type=int, default=600)
    pa = sub.add_parser("path"); pa.add_argument("key")
    ke = sub.add_parser("keys"); ke.add_argument("--public", action="store_true", help="only the images that have a public source (not 'partition')")
    a = ap.parse_args()
    global CACHE
    if a.cache:
        CACHE = a.cache
    if a.cmd == "list":
        for k, v in TABLE.items():
            print("%-26s %-18s %-10s %s\n%26s source: %s%s" % (k, v["phone"], v["manifest"], "cached" if verified(k) else "", "", v["source"]["type"],
                  "  (" + v["source"].get("note", "")[:80] + ")" if v["source"].get("note") else ""))
        return 0
    if a.cmd == "keys":
        for k, v in TABLE.items():
            if not a.public or v["source"]["type"] != "partition":
                print(k)
        return 0
    if a.cmd == "link":                                  # what the browser made: for the tests and for a look; the link is not kept
        print(lgrom_link(TABLE[a.key]["source"], a.browser, wait=a.wait)); return 0
    if a.cmd == "path":
        if a.key not in TABLE or not verified(a.key):
            return 1
        print(cache_dir(a.key)); return 0
    keys = list(a.keys)
    if a.phone:
        keys += [k for k, v in TABLE.items() if v["phone"] == a.phone and k not in keys]
    if not keys:
        sys.exit("name an image (fetch_firmware.py list) or --phone MODEL")
    rc = 0
    for k in keys:
        if k not in TABLE:
            sys.exit("unknown image %r (fetch_firmware.py list)" % k)
        if verified(k) and not a.force:
            log("%s is in the cache already: %s" % (k, cache_dir(k))); continue
        t = TABLE[k]["source"]["type"]
        os.makedirs(CACHE, exist_ok=True)
        if t == "zip-range":
            from_zip_range(k, cache_dir(k))
        elif t == "lgrom":
            from_lgrom(k, cache_dir(k), a.kdz, a.browser, a.wait)
        else:
            log("%s: no public source (%s) - skipped" % (k, TABLE[k]["source"].get("note", ""))); rc = rc or 0
    return rc


if __name__ == "__main__":
    sys.exit(main())
