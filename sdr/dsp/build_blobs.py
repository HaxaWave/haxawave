#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""Builds the DSP programs of the sample stream into one file, dsp_blobs.bin, for every firmware alike:

  build_blobs.py --tools HEXAGON_DIR --out dsp_blobs.bin

HEXAGON_DIR is the Hexagon tools directory that contains gnu/bin (for example .../6.4.06.a).

The programs contain no firmware addresses: every firmware function or variable they use goes through the Import
Address Table in IMEM (../../hotpatch/IAT_DESIGN.md; the slots are listed in ../../hotpatch/resolve_addrs.py), which
hotpatch-apply fills for the firmware that runs. They are also position independent (checked: a program that still
references a firmware symbol, or an absolute address, does not link/relocate here), so the blob is linked at an
arbitrary address and sdrd runs it from wherever the worker thread's scratch area is. Therefore building needs no
firmware image at all; which programs a firmware can run is decided at run time: sdrd does not run a program whose
IAT slots are empty.

File format "SDR3": "SDR3", u32 count, u64 firmware fingerprint (always 0: a legacy field), then per program {char
name[16]; u32 entry (offset of the entry point in the code); u32 size; u32 offset}, then the code bytes."""

import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The Import Address Table layout is shared with resolve_addrs.py, which resolves the slots for a firmware image.
sys.path.insert(0, str(HERE.parent.parent / 'hotpatch'))
from resolve_addrs import IAT_BASE, IAT  # noqa: E402

IAT_VALUES = {'IAT_BASE': IAT_BASE, **{s.macro: slot for slot, s in enumerate(IAT)}}
IAT_BY_MACRO = {s.macro: s for s in IAT}
PROGRAMS = [
    ('reg_read', 'reg_read.s'),
    ('reg_write', 'reg_write.c'),
    ('mem_alloc', 'mem_alloc.s'),
    ('nv_bands', 'nv_bands.c'),
    ('ccs_replay', 'ccs_replay.s'),
    ('mcdma', 'mcdma.c'),
    ('pll_calc', 'pll_calc.c'),  # specific to the WTR4905 transceiver's driver: not run where IAT slot 3 is empty
]
LINK_BASE = 0x10000  # arbitrary (the code is position independent), 16-byte aligned like any function
MAX_CODE = 0x800  # the scratch area (hotpatch/resolve_addrs.py SCRATCH_BYTES)


def run(cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        sys.exit('%s failed:\n%s' % (cmd[0], r.stderr[-1200:]))
    return r.stdout


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--tools', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    hb = Path(a.tools) / 'gnu/bin'
    # the compiler's own helper routines (register save/restore) are linked into the program, not taken from the firmware
    libgccs = sorted((hb.parent / 'lib/gcc/hexagon').glob('*/v5/G0/libgcc.a'))
    if not libgccs:
        sys.exit('libgcc.a for -mv5 -G0 not found under %s' % (hb.parent / 'lib/gcc/hexagon'))
    libgcc = libgccs[-1]
    blobs = []
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        def link(o, base, elf):
            # libgcc's save/restore object also holds the stack-checking variants, which call abort() and are never used
            # (abort is put at the program's start so that even that dead code stays position independent)
            (td / 'l.ld').write_text(
                'SECTIONS { .text 0x%08x : { *(.text.entry) *(.text) *(.text.*) *(.rodata*) *(.sdata*) } abort = ADDR(.text); }\n' % base
            )
            # nothing else may be undefined: a direct reference to the firmware would tie the program to one build
            try:
                run([hb / 'hexagon-ld', '-T', td / 'l.ld', '-o', elf, o, libgcc])
            except SystemExit as e:
                sys.exit('%s: link failed (a direct reference to a firmware symbol? use an IAT slot instead)\n%s' % (o.stem, e))
            run([hb / 'hexagon-objcopy', '-O', 'binary', elf, elf.with_suffix('.bin')])
            m = re.search(r'^([0-9a-f]{8}) [Tt] fn$', run([hb / 'hexagon-nm', elf]), re.M)
            if not m:
                sys.exit('%s: entry symbol fn not found' % o.stem)
            return int(m.group(1), 16) - base, elf.with_suffix('.bin').read_bytes()

        for name, src in PROGRAMS:
            o = td / (name + '.o')
            # every IAT slot the program names must exist in the table (a typo in a slot macro would read the wrong word)
            used = set(re.findall(r'\bIAT_[A-Z0-9_]+\b', (HERE / src).read_text()))
            unknown = used - set(IAT_BY_MACRO) - {'IAT_BASE', 'IAT_DESIGN'}  # IAT_DESIGN.md appears in comments
            if unknown:
                sys.exit('%s names IAT slots that do not exist: %s' % (src, ', '.join(sorted(unknown))))
            if src.endswith('.c'):
                run(
                    [
                        hb / 'hexagon-gcc',
                        '-mv5',
                        '-std=gnu99',
                        '-O2',
                        '-G0',
                        '-fno-pic',
                        '-ffreestanding',
                        *['-D%s=0x%xu' % (n, v) if n == 'IAT_BASE' else '-D%s=%du' % (n, v) for n, v in IAT_VALUES.items()],
                        '-c',
                        HERE / src,
                        '-o',
                        o,
                    ]
                )
            else:
                run([hb / 'hexagon-as', '-mv5', *sum((['--defsym', '%s=%d' % kv] for kv in IAT_VALUES.items()), []), '-o', o, HERE / src])
            entry, code = link(o, LINK_BASE, td / (name + '.elf'))
            # position independence: the same code, whichever (equally aligned) address it is linked at
            entry2, code2 = link(o, LINK_BASE + 0x10000000, td / (name + '_b.elf'))
            if (entry, code) != (entry2, code2):
                sys.exit('%s: the code is not position independent (an absolute address in it?)' % name)
            if len(code) > MAX_CODE:
                sys.exit('%s: %d bytes does not fit the %d-byte scratch area' % (name, len(code), MAX_CODE))
            blobs.append((name, entry, code))
            print('%-10s entry +0x%-4x %4d bytes%s' % (name, entry, len(code), '' if entry == 0 else '   (entry not at the start?)'))
    table = 16 + 28 * len(blobs)
    off = table
    out = bytearray(b'SDR3' + struct.pack('<IQ', len(blobs), 0))
    for name, entry, code in blobs:
        out += name.encode().ljust(16, b'\0') + struct.pack('<III', entry, len(code), off)
        off += len(code)
    for _, _, code in blobs:
        out += code
    Path(a.out).write_bytes(bytes(out))
    print('wrote %s (%d bytes, %d programs, no firmware addresses)' % (a.out, len(out), len(blobs)))


if __name__ == '__main__':
    main()
