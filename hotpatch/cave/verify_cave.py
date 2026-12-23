#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""verify_cave.py - is a window of a firmware image dead code that a hotpatch may overwrite? The independent
cross-check of the Ghidra script FindCaveAll.java (next to this file), done on the raw image with objdump:

  verify_cave.py --tools HEXAGON_DIR --split SPLIT_DIR LO HI      (LO, HI hex: the window [LO, HI))

A window is safe when nothing in the image refers to an address inside it:
  1. no direct call/jump targets an address inside (objdump decodes every packet, immext included; the objdump run
     over the executable segments is cached next to the split as <split>/..objdump.txt);
  2. no absolute constant (##imm) or pc-relative operand (add(pc, ##imm)) evaluates to an address inside, nor to
     within 32 bytes of its edges (the first and last cache line are shared with the neighbours);
  3. no 32-bit word anywhere in the image (code or data: pointer tables, the switch tables of the compiler hold
     absolute addresses) holds an address inside; a code address is word-aligned, so odd values are not counted;
  4. the window lies inside one executable region.
References from inside the window to itself do not count (dead code referring to dead code).
Exit status 0 = safe by this scan, 1 = not safe (the offending references are printed), 2 = usage error.

This cannot prove that code is dead - a computed entry that leaves no address anywhere is invisible to it - so use
it together with the Ghidra script, and prefer a whole function that both call dead."""

import argparse
import re
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from resolve_addrs import split_regions  # noqa: E402


def executable_elf(regions, out):
    """One PT_LOAD/.text per executable region of the split: what objdump needs to disassemble them."""
    execs = [(va, d) for va, d, x in regions if x]
    EH, PH, SH = 52, 32, 40
    off = EH + PH * len(execs)
    data, phs, offs = b"", b"", []
    for va, d in execs:
        offs.append(off + len(data))
        phs += struct.pack("<8I", 1, off + len(data), va, va, len(d), len(d), 5, 4)
        data += d
    shstr = b"\0.shstrtab\0" + b"".join(b".text%d\0" % i for i in range(len(execs)))
    names, pos = {}, 11
    for i in range(len(execs)):
        names[i] = pos
        pos += len(b".text%d\0" % i)
    shstr_off = off + len(data)
    sh_off = (shstr_off + len(shstr) + 3) & ~3
    shs = [struct.pack("<10I", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)]
    for i, (va, d) in enumerate(execs):
        shs.append(struct.pack("<10I", names[i], 1, 6, va, offs[i], len(d), 0, 0, 4, 0))
    shs.append(struct.pack("<10I", 1, 3, 0, 0, shstr_off, len(shstr), 0, 0, 1, 0))
    ehdr = (b"\x7fELF\x01\x01\x01\0" + b"\0" * 8 +
            struct.pack("<HHIIIIIHHHHHH", 2, 164, 1, execs[0][0], EH, sh_off, 0x3, EH, PH, len(execs), SH, len(shs), len(shs) - 1))
    out.write_bytes(ehdr + phs + data + shstr + b"\0" * (sh_off - shstr_off - len(shstr)) + b"".join(shs))


def disassembly(tools, split, regions):
    """objdump -d of the executable regions, cached next to the split (a run over 38 MB takes under a minute)."""
    cache = Path(split) / "..objdump.txt"
    stamp = Path(split) / "..objdump.stamp"
    sig = " ".join("%s:%d" % (Path(f).name, Path(f).stat().st_size) for f in sorted(Path(split).glob("modem.*")))
    if cache.exists() and stamp.exists() and stamp.read_text() == sig:
        return cache
    elf = Path(split) / "..executable.elf"
    executable_elf(regions, elf)
    r = subprocess.run([str(Path(tools) / "gnu/bin/hexagon-objdump"), "-d", str(elf)], capture_output=True, text=True)
    if r.returncode:
        sys.exit("objdump failed: %s" % r.stderr[-800:])
    cache.write_text(r.stdout)
    stamp.write_text(sig)
    elf.unlink()
    return cache


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tools", required=True, help="Hexagon tools directory (gnu/bin)")
    ap.add_argument("--split", required=True, help="the image as the phone loads it (modem.mdt + modem.bNN)")
    ap.add_argument("lo", help="window start (hex)")
    ap.add_argument("hi", help="window end, exclusive (hex)")
    a = ap.parse_args()
    lo, hi = int(a.lo, 16), int(a.hi, 16)
    regions = split_regions(a.split)
    dis = disassembly(a.tools, a.split, regions)

    branch, pat_b = [], re.compile(r"\b(?:call|jump(?::nt|:t)?)\s+0x([0-9a-f]+)")
    consts, pat_i, pat_pc = [], re.compile(r"##-?0x([0-9a-f]+)"), re.compile(r"\(pc,\s*##(-?0x[0-9a-f]+|-\d+)\)")
    lo_all = min(b for b, _, x in regions if x)
    hi_all = max(b + len(d) for b, d, x in regions if x)
    with open(dis) as f:
        for line in f:
            try:
                site = int(line.split(":")[0], 16)
            except ValueError:
                continue
            m = pat_b.search(line)
            if m:
                t = int(m.group(1), 16)
                if lo <= t < hi and not lo <= site < hi:
                    branch.append((t, site))
                continue
            if lo <= site < hi:
                continue
            m = pat_i.search(line)
            if m and (int(m.group(1), 16) & 3) == 0 and lo - 32 <= int(m.group(1), 16) < hi + 32:
                consts.append((int(m.group(1), 16), site, "##imm"))
                continue
            m = pat_pc.search(line)
            if m:
                v = int(m.group(1), 16) if m.group(1).startswith(("0x", "-0x")) else int(m.group(1))
                t = (site + v) & 0xFFFFFFFF
                if lo - 32 <= t < hi + 32:
                    consts.append((t, site, "pc-rel"))
    words = []
    for base, d, _ in regions:
        w = np.frombuffer(d[: (len(d) // 4) * 4], "<u4").astype(np.int64)
        idx = np.nonzero((w >= lo) & (w < hi) & ((w & 3) == 0))[0]
        words += [(base + 4 * int(i), int(w[i])) for i in idx if not lo <= base + 4 * int(i) < hi]
    inside = any(x and b <= lo and hi <= b + len(d) for b, d, x in regions)

    def show(items, fmt, n=10):
        return "%d %s" % (len(items), " ".join(fmt(i) for i in items[:n]))

    print("window %#x..%#x (%d B) in %s" % (lo, hi, hi - lo, a.split))
    print("1. branch targets inside, from outside the window: " + show(branch, lambda b: "%#x<-%#x" % b))
    print("2. ##imm / pc-rel constants inside (or within 32 B of the edges): " +
          show(consts, lambda c: "%s %#x at %#x" % (c[2], c[0], c[1])))
    print("3. words holding an address inside: " + show(words, lambda w: "%#x=%#x" % w))
    print("4. inside one executable region: %s" % inside)
    ok = not branch and not consts and not words and inside
    print("VERDICT: %s" % ("SAFE by this scan" if ok else "NOT SAFE (see above)"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
