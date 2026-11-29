#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""build.py - build the hotpatch modules from a manifest produced by resolve_addrs.py.

Three modules linked at the address they are written to (position dependent by design):
  ftm_thread_entry.bin - the worker thread, linked at the cave (dead code of the image). It contains no
                         build-dependent address at all: everything comes from the manifest through -D.
  ftm_thread_stub.bin  - the FTM command handler body that starts the thread (the FTM launcher), linked
                         at the handler's address.
  test_program.bin     - { r0 = ##0x5A5A; jumpr r31 }: hotpatch-apply's CALL_FN round trip.
One position-independent module:
  ftm_trampoline.bin   - the other launcher (trampoline.c): run by the rf_sandbox task from its scratch area
                         on firmware that has it (hotpatch-apply --via-sandbox). Linked at two addresses
                         and compared: it must not contain an address.

Usage:
  build.py --tools HEXAGON_DIR --manifest ftm_thread.json [--out DIR]

The manifest is copied to the output directory with a "built" section added (file, address and size of
each module): that copy is what hotpatch-apply installs.
"""

import argparse, json, subprocess, sys
from pathlib import Path

CFLAGS = ["-mv5", "-std=gnu99", "-O2", "-G0", "-fno-pic", "-ffreestanding"]
TRAMPOLINE_BASE = 0x10000  # arbitrary: the trampoline is position independent, 16-byte aligned like any function


def run(cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        sys.exit("%s failed:\n%s" % (cmd[0], r.stderr[-1500:]))
    return r.stdout


def link(tools, obj, ld_script, defsyms, elf_out, libgcc):
    hb = Path(tools) / "gnu/bin"
    cmd = [hb / "hexagon-ld", "-T", str(ld_script)]
    for name, va in defsyms.items():
        cmd += ["--defsym", "%s=%s" % (name, va)]
    cmd += ["-o", str(elf_out), str(obj), str(libgcc)]
    run(cmd)


def libgcc_for(tools):
    """The compiler's own register save/restore helpers (-mv5 -G0), linked into every module: the firmware's
    TCM copies do not resolve by signature on the stock image, and the compiler's work everywhere. The
    `abort = ADDR(.text)` trick of the linker scripts keeps libgcc's unused stack-checking variants position
    independent."""
    cands = sorted((Path(tools) / "gnu/lib/gcc/hexagon").glob("*/v5/G0/libgcc.a"))
    if not cands:
        sys.exit("libgcc.a for -mv5 -G0 not found under %s/gnu/lib/gcc/hexagon" % tools)
    return cands[-1]


def symbol_va(hb, elf, name):
    out = run([hb / "hexagon-nm", str(elf)])
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3 and p[2] == name:
            return int(p[0], 16)
    sys.exit("symbol %s not found in %s" % (name, elf))


def to_binary(hb, elf, bin_out):
    run([hb / "hexagon-objcopy", "-O", "binary", str(elf), str(bin_out)])
    return bin_out.read_bytes()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tools", required=True, help="directory that contains gnu/bin")
    ap.add_argument("--manifest", required=True, help="resolve_addrs.py output (JSON)")
    ap.add_argument("--out", default=".", help="output directory")
    a = ap.parse_args()

    m = json.loads(Path(a.manifest).read_text())
    r = m["resolved"]
    th = m["thread"]
    here = Path(__file__).parent
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    hb = Path(a.tools) / "gnu/bin"
    libgcc = libgcc_for(a.tools)

    cave_va      = int(th["cave"], 16)
    scratch_va   = int(th["scratch"], 16)
    scratch_bytes = th["scratch_bytes"]
    entry_budget = th["entry_budget"]            # the entry must fit before the scratch (cave+0x400)
    handler      = r["ftm_common_get_thermistor_read"]
    disc_magic   = int(th["disc_magic64"], 16)
    map_va       = int(th["map_va"], 16)
    map_bytes    = int(th["map_bytes"], 16)
    map_pa_word  = int(th["map_pa_word"], 16)
    # IAT slot of qurt_mapping_create (the thread maps its region through it)
    map_slot = next(e["slot"] for e in m["iat"]["entries"] if e["symbol"] == "qurt_mapping_create")
    gp = m["constants"]["gp"]

    defsyms_common = {
        "qurt_mem_cache_cleaninvall": r["qurt_mem_cache_cleaninvall"]["va"],
        "qurt_timer_sleep": r["qurt_timer_sleep"]["va"],
        "_SDA_BASE_": gp,
    }

    # --- the worker thread, linked at the cave ---
    # libgcc contributes an `abort` object (ADDR(.text) alias) and the stkchk variants; they land
    # before .text.entry, so the thread entry is NOT at cave+0 - read its real VA from the linked ELF
    # and pass that to the stub. The entry stays below the scratch (cave+0x400) either way.
    entry_ld = out / "entry.ld"
    entry_ld.write_text("SECTIONS { .text 0x%x : { *(.text.entry) *(.text) *(.text.*) "
                        "*(.rodata*) *(.sdata*) } abort = ADDR(.text); }\n" % cave_va)
    run([hb / "hexagon-gcc", *CFLAGS,
         "-DSCRATCH=0x%x" % scratch_va, "-DSCRATCH_BYTES=0x%x" % scratch_bytes,
         "-DDISC_MAGIC64=0x%xull" % disc_magic,
         "-DMAP_VA=0x%x" % map_va, "-DMAP_BYTES=0x%x" % map_bytes,
         "-DMAP_PA_WORD=0x%x" % map_pa_word, "-DIAT_QURT_MAPPING_CREATE=%d" % map_slot,
         "-c", here / "entry.c", "-o", out / "ftm_thread_entry.o"])
    # the thread maps its region through the IAT (qurt_mapping_create): no modem_mem_alloc defsym
    link(a.tools, out / "ftm_thread_entry.o", entry_ld, defsyms_common, out / "ftm_thread_entry.elf", libgcc)
    entry_code = to_binary(hb, out / "ftm_thread_entry.elf", out / "ftm_thread_entry.bin")
    entry_size = len(entry_code)
    entry_point = symbol_va(hb, out / "ftm_thread_entry.elf", "hotpatch_entry")
    print("ftm_thread_entry.bin: %d B (budget %d); entry hotpatch_entry at %#x (cave+0x%x)"
          % (entry_size, entry_budget, entry_point, entry_point - cave_va))
    if entry_size > entry_budget:
        sys.exit("the entry (%d B) does not fit before the scratch at cave+0x%x" % (entry_size, entry_budget))
    if entry_point >= scratch_va:
        sys.exit("the entry point %#x is at or past the scratch %#x" % (entry_point, scratch_va))

    # --- the FTM launcher (stub), linked at the handler VA ---
    stub_ld = out / "stub.ld"
    stub_ld.write_text("SECTIONS { .text 0x%x : { *(.text.entry) *(.text) *(.text.*) } "
                       "abort = ADDR(.text);\n"
                       "/DISCARD/ : { *(.comment) *(.pdr) *(.gnu*) *(.debug*) } }\n"
                       % handler["va"])
    run([hb / "hexagon-gcc", *CFLAGS,
         "-DTHREAD_ENTRY_VA=0x%x" % entry_point,
         "-c", here / "stub.c", "-o", out / "ftm_thread_stub.o"])
    link(a.tools, out / "ftm_thread_stub.o", stub_ld,
         dict(qurt_mem_cache_cleaninvall=r["qurt_mem_cache_cleaninvall"]["va"],
              qurt_thread_create=r["qurt_thread_create"]["va"],
              modem_mem_alloc=r["modem_mem_alloc"]["va"],
              _SDA_BASE_=gp),
         out / "ftm_thread_stub.elf", libgcc)
    stub_size = len(to_binary(hb, out / "ftm_thread_stub.elf", out / "ftm_thread_stub.bin"))
    print("ftm_thread_stub.bin: %d B (budget %d)" % (stub_size, handler["size"]))
    if stub_size > handler["size"]:
        sys.exit("the stub does not fit into the handler slot")

    # --- the sandbox launcher (trampoline): position independent, checked by linking it twice ---
    run([hb / "hexagon-gcc", *CFLAGS, "-c", here / "trampoline.c", "-o", out / "ftm_trampoline.o"])
    built = []
    for base in (TRAMPOLINE_BASE, TRAMPOLINE_BASE + 0x10000000):
        ld = out / "trampoline.ld"
        ld.write_text("SECTIONS { .text 0x%08x : { *(.text.entry) *(.text) *(.text.*) *(.rodata*) *(.sdata*) } "
                      "abort = ADDR(.text); /DISCARD/ : { *(.comment) *(.pdr) *(.gnu*) *(.debug*) } }\n" % base)
        elf = out / "ftm_trampoline.elf"
        link(a.tools, out / "ftm_trampoline.o", ld, defsyms_common, elf, libgcc)
        built.append((symbol_va(hb, elf, "hotpatch_trampoline") - base, to_binary(hb, elf, out / "ftm_trampoline.bin")))
    if built[0] != built[1]:
        sys.exit("trampoline.c is not position independent (an absolute address in it?)")
    trampoline_entry, trampoline_code = built[0]
    if len(trampoline_code) > scratch_bytes:
        sys.exit("the trampoline (%d B) does not fit the %d-byte scratch area" % (len(trampoline_code), scratch_bytes))
    print("ftm_trampoline.bin: %d B, position independent (entry +0x%x)" % (len(trampoline_code), trampoline_entry))

    # { r0 = ##0x5A5A; jumpr r31 } - hotpatch-apply's CALL_FN round trip
    (out / "test_program.s").write_text(
        ".globl _start\n_start:\n  { r0 = ##0x5A5A }\n  { jumpr r31 }\n")
    run([hb / "hexagon-as", "-mv5", "-o", out / "test_program.o", out / "test_program.s"])
    to_binary(hb, out / "test_program.o", out / "test_program.bin")
    print("test_program.bin: %d B" % (out / "test_program.bin").stat().st_size)

    manifest_out = dict(m)
    manifest_out["built"] = {
        # va = where the bytes are written (cave start); entry_point = where the thread starts
        # (past libgcc's abort/stkchk objects), which the stub uses as THREAD_ENTRY_VA
        "entry": {"file": "ftm_thread_entry.bin", "va": cave_va, "entry_point": entry_point,
                  "size": entry_size},
        "stub": {"file": "ftm_thread_stub.bin", "va": handler["va"], "size": stub_size},
        # position independent: entry is an offset in the code, which hotpatch-apply puts at the sandbox's scratch
        "trampoline": {"file": "ftm_trampoline.bin", "entry": trampoline_entry, "size": len(trampoline_code)},
    }
    (out / "ftm_thread.json").write_text(json.dumps(manifest_out, indent=2))
    print("wrote %s (fingerprint %s)" % (out / "ftm_thread.json", m["fingerprint"]))


if __name__ == "__main__":
    main()
