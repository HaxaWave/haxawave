#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""lg_simlock_unlock.py - the network (SIM) lock of the LG Leon LTE (LG-H340n, c50) taken off, by patching a copy of the
phone's own modem firmware image. Nothing is written to the phone: the image lives on the SD card.

The method (verified on a LG-H340n V10b, MPSS.DPM.2.0.c11-00005, variant EAAAANWZQ):
  v6c: in security_multi_simlock_check_status (segment 17) the one common exit sets output_result->lock_state = 3
       ("unlocked"). LG's engine then takes its own "unlocked" branch (perso_state = INIT_COMPLETED and the event
       INIT_COMPLETED), which finishes the personalization. Segment 17 is not compressed (no Q6ZIP): the patch works
       on the plain stock image and on an expanded one.
  v6d: (images with diagnostic probes only, which destroy r16 in send_mmgsdi_event) the default next perso_state for the
       event INIT_COMPLETED becomes 5 instead of 0x7fffffff. Needs segment 30 (Q6ZIP). Not needed on a plain image.

Usage:
  lg_simlock_unlock.py info     IMAGE
  lg_simlock_unlock.py discover IMAGE [--loose]
  lg_simlock_unlock.py apply    IMAGE [--sig NAME] [--va VA] [--with-v6d|--no-v6d] [--dry-run]
  lg_simlock_unlock.py verify   IMAGE
  lg_simlock_unlock.py revert   IMAGE [--sig NAME] [--va VA]

IMAGE = a directory with modem.mdt + modem.bNN (a PIL image in split form). `apply` recomputes the hash table
and verifies the whole image with pil_split.py --verify (firmware/pil_split.py of this repository; on a card it is next to this file).
The script qcom-sdr-lg-sim-unlock (nura/lg-leon) makes that directory from the phone's modem partition and runs this.
"""
import argparse, hashlib, os, struct, subprocess, sys

TOOLS = os.path.dirname(os.path.abspath(__file__))   # this directory
SPLIT = os.path.join(TOOLS, "pil_split.py")           # on a card: next to this file (build_card.sh puts it there)
if not os.path.exists(SPLIT):                          # in the repository: firmware/pil_split.py
    SPLIT = os.path.join(TOOLS, "..", "..", "..", "firmware", "pil_split.py")
PY = sys.executable

# ---------------------------------------------------------------- signatures
# Another firmware build: add an entry here (easiest after `discover` and a check with a disassembler).
SIGS = [
    {
        "name": "lg-h340n-v10z",
        "desc": "LG-H340n (c50) V10z, MPSS.DPM.2.0.c11-00018 (the build lgrom.com serves as 10f; V11a is another link)",
        "v6c": {"file": "modem.b17", "seg_va": 0xC080A000, "va": 0xC0E7B4B4,
                "orig": "11400078004010915fe2a148",
                "patched": "114000786040007800c2b0a1",
                "why": "check_status: the common epilogue -> output_result->lock_state = 3 (the return register is r17 here, r20 in V10b)"},
    },
    {
        "name": "lg-h340n-v10b",
        "desc": "LG-H340n (c50) V10b, MPSS.DPM.2.0.c11-00005, variant EAAAANWZQ",
        "v6c": {"file": "modem.b17", "seg_va": 0xC0826000, "va": 0xC0ED524C,
                "orig": "14400078004010915fe2a148",
                "patched": "144000786040007800c2b0a1",
                "why": "check_status: the common epilogue -> output_result->lock_state = 3"},
        "v6d": {"file": "modem.b30", "seg_va": 0xD0000000, "va": 0xD06EF434,
                "orig": "ff7fff07fa470078e0cf3d91",
                "patched": "00c0007fba400078e0cf3d91",
                "why": "send_mmgsdi_event: default perso_state = 5 for INIT_COMPLETED"},
        "probe_i": {"file": "modem.b30", "seg_va": 0xD0000000, "va": 0xD06EF4E8,
                    "orig": "ff7fff07803cf84b00c00075"},
    },
]

# the pattern that finds v6c in an unknown build:
#   { r20=#0 ; r0 = memub(r16+#0) ; memb(gp+#imm) = r0.new }
# third word: (w & 0xFFFEDF00) == 0x48A0C200  (imm in bits [7:0], [8], [9])
PREFIX_V6C = bytes.fromhex("1440007800401091")
MEMB_GP_MASK, MEMB_GP_VAL = 0xFFFEDF00, 0x48A0C200
MEMUB_R16 = bytes.fromhex("00401091")          # part of the looser pattern


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def seg_path(img, name):
    return os.path.join(img, name)


def read_bytes(img, patch):
    p = seg_path(img, patch["file"])
    if not os.path.exists(p):
        return None
    b = open(p, "rb").read()
    off = patch["va"] - patch["seg_va"]
    n = len(patch["orig"]) // 2
    if off < 0 or off + n > len(b):
        return None
    return b[off:off + n]


def state_of(img, patch):
    cur = read_bytes(img, patch)
    if cur is None:
        return "missing"
    if cur.hex() == patch["orig"]:
        return "orig"
    if "patched" in patch and cur.hex() == patch["patched"]:
        return "patched"
    return "other"


def find_sig(img, name=None):
    for s in SIGS:
        if name and s["name"] != name:
            continue
        st = state_of(img, s["v6c"])
        if st in ("orig", "patched"):
            return s
    return None


def has_seg30(img):
    return os.path.exists(seg_path(img, "modem.b30"))


def probes_present(img, sig):
    st = state_of(img, sig["probe_i"]) if "probe_i" in sig else "missing"
    return st == "other"        # the probes (or another edit) changed the place of probe I


def run(cmd, quiet=False):
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    if out and not quiet:
        print(out)
    return r.returncode, out


def fix_hash(img, seg_index):
    """The hash table entry of one segment in modem.mdt, recomputed for the file as it is now."""
    p = seg_path(img, "modem.mdt")
    mdt = bytearray(open(p, "rb").read())
    e_phoff, = struct.unpack_from("<I", mdt, 28)
    e_phentsize, e_phnum = struct.unpack_from("<HH", mdt, 42)
    b00 = 52 + e_phnum * 32                 # modem.b00: ELF header + program headers
    base = b00 + 40                         # + the MBN header: the hash table starts here
    if e_phoff != 52 or struct.unpack_from("<I", mdt, b00 + 20)[0] != e_phnum * 32:   # tbl_len: one entry per segment
        sys.exit("the hash table of %s does not have an entry per segment: unexpected layout" % p)
    slot = base + seg_index * 32
    path = seg_path(img, "modem.b%02d" % seg_index)
    digest = hashlib.sha256(open(path, "rb").read()).digest()
    if bytes(mdt[slot:slot + 32]) == digest:
        print("  modem.mdt: the hash of segment %d matches already" % seg_index)
        return 0
    mdt[slot:slot + 32] = digest
    open(p, "wb").write(bytes(mdt))
    print("  modem.mdt: the hash of segment %d recomputed" % seg_index)
    return 0


def verify_image(img):
    return run([PY, SPLIT, "--verify", img], quiet=True)


def seg_index(fname):
    return int(fname.rsplit("b", 1)[1])


def cmd_info(img):
    print("image: %s" % os.path.abspath(img))
    mdt = seg_path(img, "modem.mdt")
    if not os.path.exists(mdt):
        sys.exit("no %s" % mdt)
    print("  modem.mdt sha256: %s" % sha256_file(mdt))
    print("  segments: %s" % ("30 (plain stock)" if not has_seg30(img) else "31+ (Q6ZIP expanded)"))
    sig = find_sig(img)
    if not sig:
        print("  signature: UNKNOWN (use `discover` and add an entry to SIGS)")
        return 0
    print("  signature: %s  (%s)" % (sig["name"], sig["desc"]))
    for pid in ("v6c", "v6d"):
        if pid in sig:
            st = state_of(img, sig[pid])
            print("    %s @%#x [%s]: %s" % (pid, sig[pid]["va"], sig[pid]["file"], st))
    if has_seg30(img) and "probe_i" in sig:
        print("    diagnostic probes: %s" % ("YES" if probes_present(img, sig) else "no"))
    return 0


def cmd_discover(img, loose=False):
    print("looking for the place of v6c in %s (pattern: r20=#0; r0=memub(r16+0); memb(gp+imm)=r0.new)" % img)
    hits = []
    for f in sorted(os.listdir(img)):
        if not (f.startswith("modem.b") and f[7:].isdigit()):
            continue
        b = open(os.path.join(img, f), "rb").read()
        i = 0
        while True:
            i = b.find(PREFIX_V6C, i)
            if i < 0:
                break
            if i + 12 <= len(b):
                w = struct.unpack_from("<I", b, i + 8)[0]
                if (w & MEMB_GP_MASK) == MEMB_GP_VAL:
                    hits.append((f, i, "exact"))
            i += 1
        if loose:
            j = 0
            while True:
                j = b.find(MEMUB_R16, j)
                if j < 0:
                    break
                if j + 8 <= len(b):
                    w = struct.unpack_from("<I", b, j + 4)[0]
                    if (w & MEMB_GP_MASK) == MEMB_GP_VAL:
                        hits.append((f, j - 4, "loose"))
                j += 1
    if not hits:
        print("  NO hits. For another source or compiler the function has to be found by hand:")
        print("  F3-QSR / LG descriptors -> `security_multi_simlock_check_status` -> the common epilogue.")
        return 1
    seen, uniq = set(), []
    for h in hits:
        k = (h[0], h[1])
        if k not in seen:
            seen.add(k)
            uniq.append(h)
    for f, off, kind in uniq:
        va = seg_va_of(img, f) + off   # VA: the base of the segment, from modem.mdt
        print("  %s off=%#x -> VA %#x  (%s)" % (f, off, va, kind))
    print("  NOTE: before using a candidate, check it with a disassembler (hexagon-objdump) and the context of the function.")
    return 0


def seg_va_of(img, fname):
    mdt = open(seg_path(img, "modem.mdt"), "rb").read()
    e_phoff, = struct.unpack_from("<I", mdt, 28)
    e_phentsize, e_phnum = struct.unpack_from("<HH", mdt, 42)
    idx = seg_index(fname)
    for i in range(e_phnum):
        o = e_phoff + i * e_phentsize
        t, off, va, pa, fsz, msz, fl, al = struct.unpack_from("<IIIIIIII", mdt, o)
        if t == 1 and i == idx:
            return va
    return 0


def write_patch(img, patch, data_hex, dry):
    p = seg_path(img, patch["file"])
    b = bytearray(open(p, "rb").read())
    off = patch["va"] - patch["seg_va"]
    new = bytes.fromhex(data_hex)
    if dry:
        print("  [dry-run] %s @%#x: %s -> %s" % (patch["file"], patch["va"], bytes(b[off:off + len(new)]).hex(), data_hex))
        return
    b[off:off + len(new)] = new
    open(p, "wb").write(bytes(b))
    print("  wrote %s @%#x: %s" % (patch["file"], patch["va"], data_hex))


def cmd_apply(img, sig_name=None, va=None, with_v6d=None, dry=False):
    sig = find_sig(img, sig_name)
    if not sig:
        if va:
            sig = {"name": "manual", "v6c": {"file": "modem.b17", "seg_va": 0xC0826000,
                                             "va": int(va, 0), "orig": None, "patched": None}}
            st = read_bytes(img, sig["v6c"])
            if st is None:
                sys.exit("--va: cannot read 12 bytes at %s" % va)
            sig["v6c"]["orig"] = st.hex()
            print("== manual mode --va %s: original %s ==" % (va, st.hex()))
            # by hand: the middle word (r0 = memub) becomes r0 = #3 and the last one the store to r16+0
            o = bytearray(st)
            if len(o) != 12:
                sys.exit("--va: 12 bytes expected")
            o[4:8] = bytes.fromhex("60400078")
            o[8:12] = bytes.fromhex("00c2b0a1")
            sig["v6c"]["patched"] = o.hex()
        else:
            sys.exit("no signature found; use `discover` or `--va 0x...`")

    print("== image: %s ==" % os.path.abspath(img))
    print("== signature: %s ==" % sig["name"])
    st = state_of(img, sig["v6c"])
    if st == "patched":
        print("v6c: patched already - nothing changed")
    elif st == "orig":
        write_patch(img, sig["v6c"], sig["v6c"]["patched"], dry)
        if not dry:
            fix_hash(img, seg_index(sig["v6c"]["file"]))
    else:
        sys.exit("v6c: unexpected bytes (%s) - stopped" % st)

    # v6d: only when the image has segment 30 AND (probes, or an explicit --with-v6d)
    if "v6d" in sig and has_seg30(img):
        need = with_v6d if with_v6d is not None else probes_present(img, sig)
        if need:
            st = state_of(img, sig["v6d"])
            if st == "patched":
                print("v6d: patched already")
            elif st == "orig":
                write_patch(img, sig["v6d"], sig["v6d"]["patched"], dry)
                if not dry:
                    fix_hash(img, seg_index(sig["v6d"]["file"]))
            else:
                sys.exit("v6d: unexpected bytes (%s) - stopped" % st)
        else:
            print("v6d: skipped (an image without probes: not needed there)")
    elif with_v6d:
        print("v6d: the image has no segment 30 - skipped (not needed)")

    if dry:
        print("[dry-run] nothing written")
        return 0
    rc, out = verify_image(img)
    print("== verification of the image: %s ==" % (out.splitlines()[-1] if out else "?"))
    return 0 if rc == 0 else 1


def cmd_verify(img):
    sig = find_sig(img)
    if not sig:
        sys.exit("unknown signature")
    ok = True
    for pid in ("v6c", "v6d"):
        if pid in sig:
            st = state_of(img, sig[pid])
            print("%s @%#x: %s" % (pid, sig[pid]["va"], st))
            ok = ok and st in ("patched", "missing")
    rc, out = verify_image(img)
    print("image: %s" % (out.splitlines()[-1] if out else "?"))
    return 0 if ok and rc == 0 else 1


def cmd_revert(img, sig_name=None, va=None):
    sig = find_sig(img, sig_name)
    if not sig:
        sys.exit("unknown signature")
    done = []
    for pid in ("v6d", "v6c"):
        if pid in sig:
            st = state_of(img, sig[pid])
            if st == "patched":
                write_patch(img, sig[pid], sig[pid]["orig"], False)
                done.append(seg_index(sig[pid]["file"]))
            elif st == "orig":
                print("%s: original already" % pid)
            elif st != "missing":
                sys.exit("%s: unexpected bytes" % pid)
    for i in done:   # the hash of every segment that was put back
        fix_hash(img, i)
    rc, out = verify_image(img)
    print("== verification: %s ==" % (out.splitlines()[-1] if out else "?"))
    return 0 if rc == 0 else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("info"); p.add_argument("img")
    p = sub.add_parser("discover"); p.add_argument("img"); p.add_argument("--loose", action="store_true")
    p = sub.add_parser("apply"); p.add_argument("img")
    p.add_argument("--sig"); p.add_argument("--va")
    p.add_argument("--with-v6d", dest="with_v6d", action="store_true", default=None)
    p.add_argument("--no-v6d", dest="with_v6d", action="store_false")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("verify"); p.add_argument("img")
    p = sub.add_parser("revert"); p.add_argument("img"); p.add_argument("--sig"); p.add_argument("--va")
    a = ap.parse_args()
    if a.cmd == "info":
        return cmd_info(a.img)
    if a.cmd == "discover":
        return cmd_discover(a.img, a.loose)
    if a.cmd == "apply":
        return cmd_apply(a.img, a.sig, a.va, a.with_v6d, a.dry_run)
    if a.cmd == "verify":
        return cmd_verify(a.img)
    if a.cmd == "revert":
        return cmd_revert(a.img, a.sig, a.va)
    return 2


if __name__ == "__main__":
    sys.exit(main())
