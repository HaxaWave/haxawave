#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""make_patched_aboot.py FACTORY_ABOOT.img PATCHED.bin [--regress SAMPLE_STOCK.img SAMPLE_PATCHED.bin]

OFFLINE (nothing is sent to a phone): builds the patched `aboot` of the LG-H340n (c50, Android 5.0.1, V10b) from the
`aboot` image read from THE SAME phone (`partitions.py aboot --dump aboot.img`).

Why: the factory aboot checks the certificate of the image in `boot`/`recovery` and, for an unsigned image such as lk2nd,
prints "ERROR : boot certification verify", waits 5 s and restarts the phone. The patch makes the result of that check
ignored: the same 4 instruction words that the community's patched aboot changes, plus the recomputed SHA-256 of the code
in the signature header (this aboot checks only that hash, not a signature). 41 bytes differ from the factory image.

Safety: the instruction pair must be found exactly once. A factory image whose md5 is known gets its result compared
with the known patched md5; an unknown build only gets a warning (a different build needs a new look at the code). `--regress` applies the same substitution to a second, different aboot
and compares the code with a patched file made by someone else (the original regression check; those files are not
in this repository). A bad aboot cannot be undone on this model (no EDL): write it only with the owner's consent,
only with `partitions.py aboot --restore`, and check it with verify_partitions.py afterwards."""
import struct, hashlib, sys

# factory aboot md5 -> md5 of the patched file that was written to the phone and booted (V10b)
KNOWN = {'3dcd30b54e84adbb433d54e2f22f689e': 'c661c28fe2b8929522910ba1a13540f2'}

CMP_R0_0 = bytes.fromhex('000050e3')          # cmp r0, #0
BNE = 0x1A000021                              # bne  (target = the beq below)
BEQ = 0x0AFFFFDD                              # beq  (back to the first cmp)
NOP_A, NOP_B = bytes.fromhex('00f020e3'), bytes.fromhex('00e020e3')   # nop ; nop
GAP = 0x88                                    # distance between the first and the second cmp

def word(img, o):
    return struct.unpack_from('<I', img, o)[0]

def find_pair(img):
    """The only pair: cmp r0,#0 ; bne <+0x84>  ...  (0x88 B later)  cmp r0,#0 ; beq <-0x90>."""
    return [i for i in range(0x8000, len(img) - GAP - 8, 4)
            if img[i:i + 4] == CMP_R0_0 and word(img, i + 4) == BNE
            and img[i + GAP:i + GAP + 4] == CMP_R0_0 and word(img, i + GAP + 4) == BEQ]

def code_region(img):
    phoff = struct.unpack_from('<I', img, 28)[0]
    pe, pn = struct.unpack_from('<HH', img, 42)
    for k in range(pn):
        t, off, va, pa, fsz = struct.unpack_from('<5I', img, phoff + k * pe)
        if t == 1 and fsz:
            return off, fsz
    raise SystemExit('no PT_LOAD segment with code')

def code_sha256(img):
    off, fsz = code_region(img)
    return hashlib.sha256(img[off:off + fsz]).digest()

def build(src, dst):
    img = bytearray(open(src, 'rb').read())
    assert len(img) == 2097152, 'an aboot image is 2 MiB'
    off, fsz = code_region(img)
    slot = bytes(img).find(code_sha256(img), 0x1000, 0x8000)
    assert slot >= 0, 'code hash not found in the header'
    hits = find_pair(img)
    assert len(hits) == 1, 'the instruction pair must be unique, found: %s' % [hex(h) for h in hits]
    i = hits[0]
    img[i:i + 8] = NOP_A + NOP_B              # cmp ; bne -> nop ; nop   (the verification result is ignored)
    img[i + GAP:i + GAP + 4] = NOP_A          # cmp  -> nop
    img[i + GAP + 7] = 0xEA                   # beq  -> b   (condition AL, same operand)
    img[slot:slot + 32] = code_sha256(img)    # the recomputed hash of the code
    open(dst, 'wb').write(img)
    return i, slot, off, fsz

if __name__ == '__main__':
    args = sys.argv[1:]
    if len(args) not in (2, 5) or (len(args) == 5 and args[2] != '--regress'):
        sys.exit(__doc__)
    src, dst = args[0], args[1]
    i, slot, off, fsz = build(src, dst)
    a, b = open(src, 'rb').read(), open(dst, 'rb').read()
    d = [k for k, (x, y) in enumerate(zip(a, b)) if x != y]
    ma, mb = hashlib.md5(a).hexdigest(), hashlib.md5(b).hexdigest()
    print('source : %s  md5=%s' % (src, ma))
    print('output : %s  size=%d  md5=%s' % (dst, len(b), mb))
    print('         sha256=%s' % hashlib.sha256(b).hexdigest())
    print('code   : 0x%x-0x%x; patched at 0x%x and 0x%x; hash slot 0x%x' % (off, off + fsz, i, i + GAP, slot))
    print('differs: %d bytes = %d in the code + %d in the hash slot; nothing else' % (
        len(d), sum(1 for k in d if off <= k < off + fsz), sum(1 for k in d if slot <= k < slot + 32)))
    ok = bytes(b).find(code_sha256(b), 0x1000, 0x8000) == slot
    print('hash in the header matches the code:', ok)
    if not ok or len(d) != 41:
        raise SystemExit('unexpected result - do not use')
    if ma in KNOWN:
        same = KNOWN[ma] == mb
        print('known factory image: the result %s the tested patched file' % ('EQUALS' if same else 'DIFFERS FROM'))
        if not same:
            raise SystemExit('do not use')
    else:
        print('WARNING: this factory aboot is not one of the known builds; the patch pattern was unique, nothing more is proven')
    if len(args) == 5:
        r, c = args[3], args[4]
        tmp = dst + '.regress'
        j, _, _, _ = build(r, tmp)
        x, y = open(tmp, 'rb').read(), open(c, 'rb').read()
        same = x[0x8000:0x8000 + 0xaf930] == y[0x8000:0x8000 + 0xaf930]
        print('REGRESSION: the same substitution on %s (at 0x%x) gives the code of %s: %s' % (r, j, c, same))
        import os
        os.remove(tmp)
        if not same:
            raise SystemExit('REGRESSION FAILED - do not use the output')
