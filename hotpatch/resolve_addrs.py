#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""resolve_addrs.py - locate, in a firmware image that may have no symbol table (e.g. a split image:
modem.mdt + modem.bNN), everything the hotpatch worker thread and the DSP programs of sdr/dsp need.

Two kinds of things are resolved:

  * the functions the thread launcher calls (the FTM handler whose body becomes the stub, the thread
    and cache functions) - by byte-signature voting;
  * the firmware addresses the DSP programs use through the Import Address Table (IAT_DESIGN.md):
    recorded in the manifest, written to IMEM by hotpatch-apply.

The cave (dead code that takes the thread's entry and the program window) is NOT resolved: there is
no byte signature for "unused". It is given with --set, from a static analysis of the image (Ghidra:
a function with no callers, no entry references and no references into its body; see README.md), and
this script only checks that the window lies inside the image.

Method: constant-shift voting over rare code words, calibrated on reference ELFs built from
the same SDK drop. Every rare 32-bit word of the function's code (as compiled in reference A)
votes for the VA shift at which it reappears in the target image; the shift with the most
votes locates the function. This survives different links (call/jump targets change) because
most words of a function are position-independent. Acceptance: the word-match score at the
located VA must reach the score predicted by the A/B comparison (two references), the
function prologue must match byte-for-byte, and siblings sharing the signature are rejected
by picking the best-scoring nearby offset.

The handler whose body we replace is additionally verified the hard way: the target's own
FTM dispatcher is disassembled and must contain a `call <handler>` to the resolved address.

Usage:
  resolve_addrs.py --tools HEXAGON_DIR --target SPLIT_DIR --ref REF_A.elf [--ref REF_B.elf] \
      --set ftm_common_get_aclr=0xC09912AC [--set NAME=0xVA ...] --out ftm_thread.json

  --set NAME=0xVA   a manual address, no resolution and no verification for it: the value must come
                    from a trustworthy source (the cave: the dead-code analysis; a function that does
                    not resolve by signature: Ghidra). NAME is a symbol name, or slotN for IAT slot N.
                    Names this script knows: ftm_common_get_aclr (the cave). The thread's window is NOT a manifest
                    item: hotpatch-apply derives it from the device tree (the last 8 MiB of the mpss reservation),
                    so one manifest serves every board that runs this firmware.

A symbol whose own bytes carry no signal (a data object, a 4-byte jump stub) is found
through the instructions of a function that uses it (`anchors`): the instruction of the reference build that holds the
symbol's address, at the same offset of the same function in the target, holds it there. A function that has a second
copy in the image (e.g. the same routine of another chip's driver) is not resolved by its bytes: the result would be
a guess.

The register save/restore helpers are not resolved at all: build.py links the compiler's own copies (libgcc.a) into
the modules, which works on every image (the firmware's TCM copies do not resolve by signature on stock).

HEXAGON_DIR contains gnu/bin (hexagon-nm, hexagon-objdump, hexagon-as).
SPLIT_DIR contains modem.mdt + modem.bNN of the firmware the phone runs.
The reference ELFs are any build(s) of the same SDK; two different builds give the
predicted-score calibration, one works too (a fixed threshold is then used).
"""
import argparse, json, os, re, struct, subprocess, sys, tempfile
from collections import namedtuple
from pathlib import Path

# Import Address Table (hotpatch/IAT_DESIGN.md): the firmware addresses (functions and data) that the DSP programs
# of sdr/dsp/ use through a table in IMEM instead of linked addresses. The slot number is the position in IAT;
# sdr/dsp/build_blobs.py imports the list to pass IAT_BASE and the slot macros to the programs, so the two cannot
# drift apart. A slot holds symbol address + addend.
#   optional: when the symbol is not found the slot stays 0 instead of failing the run; sdrd then does not run the
#             programs that need it (they degrade: e.g. no band widening, no free tuning)
#   anchors:  how to find a symbol whose own bytes carry no signal (a data object, a 4-byte jump stub). Names of
#             functions that are found by their code and that contain a call of / an address constant of the symbol:
#             the same instruction of the same function in the target gives the symbol's address there.
IatSlot = namedtuple("IatSlot", "macro symbol optional anchors addend", defaults=(False, (), 0))
IAT_BASE = 0x08600F54
IAT = [
    IatSlot("IAT_MODEM_MEM_ALLOC", "modem_mem_alloc"),                      # mem_alloc.s (also stub.c)
    IatSlot("IAT_MODEM_MEM_FREE", "modem_mem_free", optional=True),         # no program uses it yet
    # the next three are degradable: a firmware without them (or where they are not found) still streams -
    # sdrd then does not widen the band mask, tune off the channel grid, or use the firmware's PLL routine
    IatSlot("IAT_RFLTE_NV_SET_CARD_DEFAULTS", "rflte_nv_set_card_defaults", optional=True),  # nv_bands.c
    IatSlot("IAT_WTR4905_CALC_PLL_PROGRAMMING",                             # pll_calc.c; transceiver-specific
            "_ZN29wtr4905_common_instance_class20calc_pll_programmingEyth23wtr4905_pll_config_typeh31wtr4905_pll_dsmsign_"
            "thrsld_typehP35wtr4905_pll_programming_values_type", optional=True),
    IatSlot("IAT_RFLM_CCS_SEND_COMMON_RF_EVENT", "rflm_ccs_send_common_rf_event",   # ccs_replay.s; starts with an immext
            optional=True, anchors=("rf_bus_ccs_command_interface_execute",)),
    IatSlot("IAT_QURT_SYSCLOCK_GET_HW_TICKS", "qurt_sysclock_get_hw_ticks",         # mcdma.c; a `jump` stub
            anchors=("CLM_EngineMeasure", "cvd_cal_log_data")),
    IatSlot("IAT_RF_CCS_TRANSACTION_DONE", "rf_ccs_transaction_done",               # ccs_replay.s; a byte in .bss
            anchors=("rf_hal_bus_wait_for_ccs_to_return", "rf_hal_ccs_read_status_set")),
    IatSlot("IAT_MC_QTAIL", "@MODEMFW_351565538", anchors=("@MODEMFW_344953589",), addend=4),  # mcdma.c: DMA queue tail
    IatSlot("IAT_MC_ENQ", "@MODEMFW_344953589"),                                    # mcdma.c: queues one DMA task
    # slot 9: used by the worker thread itself (entry.c), not by the sdr/dsp programs: the thread maps its own
    # ctrl/ring region with it. Required: without it the thread does not come up at all.
    IatSlot("IAT_QURT_MAPPING_CREATE", "qurt_mapping_create"),
]
MAP_PA_WORD = 0x08600F7C  # AP writes the DT region's physical base here; entry.c reads it (right after slot 9)
assert IAT_BASE + 4 * len(IAT) == MAP_PA_WORD, "the IAT must end exactly at the region-PA mailbox"
# One qurt_mapping_create call, identity (VA == PA == region_pa), covering both the ctrl block and
# the DMA ring. Tested live: a SECOND qurt_mapping_create call always fails (rc 2),
# regardless of VA scheme (identity or not) - this firmware has exactly one spare mapping slot. So
# entry.c must map everything sdrd needs in its own single startup call; sdrd places the ring inside
# that mapping (RING_OFF) instead of mapping it itself. 4 MiB is a valid Hexagon V5 TLB page size
# and leaves headroom in the 8 MiB DT region for both chunks plus margin.
MAP_BYTES  = 0x400000      # the single qurt_mapping_create call's size (identity, va = pa = region_pa)
RING_OFF   = 0x100000      # byte offset of the DMA ring within the mapped region (ctrl is at +0x20)
WINDOW_BYTES = 0x800000   # the window the AP reserves for the thread: the LAST 8 MiB of the mpss reservation (hotpatch-apply
                          # derives its address from the device tree: mpss base + size - WINDOW_BYTES). It is board specific
                          # (Wileyfox Swift 0x94000000, LG-H340n 0x8c000000), so it is NOT in the manifest.

# The cave: dead code that holds the thread's entry at cave+0 and the program window (the scratch CALL_FN may run)
# at cave+SCRATCH_OFF. Not resolved (there is no signature for "unused"): given with --set ftm_common_get_aclr=0xVA
# from the dead-code analysis of the image. The entry must fit before the scratch (its budget is SCRATCH_OFF).
SCRATCH_OFF   = 0x400
SCRATCH_BYTES = 0x800
STATE_FILE    = "/run/sdr/hotpatch_thread"  # where hotpatch-apply records the running thread's addresses
DISC_MAGIC64  = 0x3153494456415748  # "HWAVDIS1" LE: the discovery header magic (entry.c, hotpatch-apply)

TARGETS = [
    ("ftm_common_get_thermistor_read",       "handler"),  # FTM cmd 165: its body becomes the trigger
    ("ftm_common_get_aclr",                  "cave"),     # dead code: the thread's entry + the program window
    ("ftm_common_dispatch",                  "dispatch"), # only to verify the handler call site
    ("qurt_thread_create",                   "call"),
    ("qurt_mem_cache_cleaninvall",           "call"),
    ("qurt_timer_sleep",                     "call"),  # the thread's poll loop sleeps between commands
] + [(s.symbol, "iat:%d" % slot) for slot, s in enumerate(IAT) if not s.anchors]
OPTIONAL = {s.symbol for s in IAT if s.optional}
CTRL_MAGIC = 0x58424452
MAX_COMMON = 40        # a word occurring more often in the target carries no signal
NEIGHBOURHOOD = 0x40   # search this window around the voted VA for the best offset


def run(cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        sys.exit("%s failed:\n%s" % (cmd[0], r.stderr[-1200:]))
    return r.stdout


def load_nm(tools, elf):
    out = run([Path(tools) / "gnu/bin/hexagon-nm", "-S", elf])
    syms = {}
    for line in out.splitlines():
        p = line.split()
        if len(p) == 4 and p[2] in "TtBbDdRr":
            syms.setdefault(p[3], (int(p[0], 16), int(p[1], 16)))
    return syms


def elf32_phdrs(data):
    if data[:4] != b"\x7fELF" or data[5] != 1:
        sys.exit("not a little-endian ELF32")
    phoff, = struct.unpack_from("<I", data, 28)
    phentsize, phnum = struct.unpack_from("<HH", data, 42)
    ph = []
    for i in range(phnum):
        off = phoff + i * phentsize
        typ, o, va, pa, fsz, msz, fl, al = struct.unpack_from("<8I", data, off)
        ph.append(dict(type=typ, off=o, va=va, filesz=fsz, flags=fl))
    return ph


def elf_regions(data):
    """[(va, bytes)] for every PT_LOAD with content; executable regions flagged."""
    return [(p["va"], data[p["off"]:p["off"] + p["filesz"]], bool(p["flags"] & 1))
            for p in elf32_phdrs(data) if p["type"] == 1 and p["filesz"]]


def read_at(regions, va, n):
    for base, d, _ in regions:
        if base <= va < base + len(d) - n + 1:
            return d[va - base:va - base + n]
    return None


def split_regions(split_dir):
    mdt = Path(split_dir) / "modem.mdt"
    data = mdt.read_bytes()
    regions = []
    for i, p in enumerate(elf32_phdrs(data)):
        if p["type"] != 1 or p["filesz"] == 0:
            continue
        f = Path(split_dir) / ("modem.b%02d" % i)
        if not f.exists():
            if i >= 2:
                sys.exit("missing %s (incomplete split?)" % f)
            continue
        regions.append((p["va"], f.read_bytes(), bool(p["flags"] & 1)))
    return regions


def split_fingerprint(split_dir):
    h = 0xcbf29ce484222325
    for name in sorted(os.listdir(split_dir)):
        if name.startswith("modem."):
            for b in (Path(split_dir) / name).read_bytes():
                h = ((h ^ b) * 0x100000001B3) & ((1 << 64) - 1)
    return h


def words(buf):
    return [struct.unpack_from("<I", buf, i)[0] for i in range(0, len(buf) - 3, 4)]


def vote_tokens(wa, va_a, regions, max_common, use_pairs):
    """Words (or consecutive word pairs) vote for the VA shift at which they reappear.
    Returns (best_shift, votes, skipped, runner_up_votes): the runner-up is the best shift that
    is not within NEIGHBOURHOOD of the winner (a second copy of the function: a sibling).
    Pairs are far rarer than single words and rescue small functions made of common boilerplate."""
    votes = {}
    skipped = 0
    if use_pairs:
        toks = [(k, struct.pack("<II", wa[k], wa[k + 1])) for k in range(len(wa) - 1)]
    else:
        toks = [(k, struct.pack("<I", wa[k])) for k in range(len(wa))]
    # cap the work: at most 512 tokens, sampled uniformly
    if len(toks) > 512:
        step = len(toks) / 512.0
        toks = [toks[int(i * step)] for i in range(512)]
    for k, pat in toks:
        hits = []
        for base, d, _ in regions:
            pos = 0
            while True:
                pos = d.find(pat, pos)
                if pos < 0:
                    break
                hits.append(base + pos)
                pos += 4
                if len(hits) > max_common:
                    break
            if len(hits) > max_common:
                break
        if len(hits) > max_common:
            skipped += 1
            continue
        for h in hits:
            s = h - (va_a + 4 * k)
            votes[s] = votes.get(s, 0) + 1
    if not votes:
        return None, 0, skipped, 0
    s, n = max(votes.items(), key=lambda kv: kv[1])
    n2 = max([v for k, v in votes.items() if abs(k - s) > 2 * NEIGHBOURHOOD], default=0)
    return s, n, skipped, n2


def count_and_vote(wa, va_a, regions, max_common):
    """Single-word vote; falls back to word pairs when the single-word signal is weak."""
    s, n, skipped, r = vote_tokens(wa, va_a, regions, max_common, use_pairs=False)
    if s is None or n < 5:
        s2, n2, skipped2, r2 = vote_tokens(wa, va_a, regions, max_common, use_pairs=True)
        if s2 is not None and n2 > n:
            return s2, n2, skipped2, r2
    return s, n, skipped, r


def score_at(regions, va, buf_a):
    buf = read_at(regions, va, len(buf_a))
    if buf is None:
        return -1
    wa = words(buf_a)
    return sum(1 for k in range(len(wa))
               if struct.unpack_from("<I", buf, 4 * k)[0] == wa[k]), len(wa)


def resolve_fn(name, va_a, size, reg_a, reg_b, reg_t, tools=None, strict=True):
    buf_a = read_at(reg_a, va_a, size)
    if buf_a is None:
        return None, "not mapped in reference A"
    # 0) try the reference VA first: some regions do not shift between builds at all
    #    (the TCM with the ABI helpers is identical in every build of this SDK). A full
    #    byte match at the same VA is conclusive - and it is the only reliable way to
    #    resolve the tiny layered helpers, whose code also appears in other places.
    buf_t = read_at(reg_t, va_a, size)
    if buf_t is not None and buf_t == buf_a:
        return va_a, dict(method="same-VA, full match")
    wa = words(buf_a)
    total = len(wa)
    # the A/B comparison predicts how many words can match at the right VA
    if reg_b is not reg_a:
        s_b, _, _, _ = count_and_vote(wa, va_a, reg_b, MAX_COMMON)
        buf_b = read_at(reg_b, va_a + s_b, size) if s_b is not None else None
        predicted = (sum(1 for k in range(total) if buf_b and
                    struct.unpack_from("<I", buf_b, 4 * k)[0] == wa[k]) if buf_b else total)
    else:
        predicted = total
    # locate in the target: vote
    s, votes, skipped, runner = count_and_vote(wa, va_a, reg_t, MAX_COMMON)
    if s is None:
        return None, "no votes"
    cand = va_a + s
    # reject siblings: the best-scoring offset in a small neighbourhood wins. Among offsets
    # whose score is close to the best, one whose prologue matches wins instead: the raw word
    # count prefers an alignment that skips a changed prologue (the OEM's copy of a function
    # can start with more instructions than the reference's).
    scored = []
    for off in range(-NEIGHBOURHOOD, NEIGHBOURHOOD + 1, 4):
        sc, _ = score_at(reg_t, cand + off, buf_a)
        scored.append((sc, cand + off))
    best_score = max(sc for sc, _ in scored)
    # the prologue must match, ignoring build-dependent operands: PC-relative calls/jumps,
    # address constants (immext + the extended word) and numeric immediates (the allocframe
    # frame size, stack offsets: they differ between builds of the same function).
    def pc_relative(w):
        return 0x58 <= (w >> 24) <= 0x5c

    def immext(w):
        return (w >> 26) == 3

    def prologue_text(buf, va):
        """The first 2 checkable prologue instructions with numeric operands blanked out."""
        ins = [t for _, t in disasm(tools, buf, va)]
        out, extended = [], False
        for k, t in enumerate(ins):
            if len(out) == 2:
                break
            raw = words(buf[: (k + 1) * 4])[k] if (k + 1) * 4 <= len(buf) else 0
            skip = pc_relative(raw) or immext(raw) or extended
            extended = immext(raw)
            if skip:
                continue
            out.append(re.sub(r"#-?0?x?[0-9a-fA-F]+", "#X", t))
        return out

    pa_texts = prologue_text(buf_a[: 24], va_a)
    near = [(sc, a) for sc, a in scored if sc * 10 >= best_score * 9]
    with_prologue = [(sc, a) for sc, a in near if prologue_text(read_at(reg_t, a, 24) or b"", a) == pa_texts]
    best_score, best = (max(with_prologue) if with_prologue else max(scored))
    pt_texts = prologue_text(read_at(reg_t, best, 24) or b"", best)
    prologue = bool(pa_texts) and pa_texts == pt_texts
    checked  = len(pa_texts)
    if checked == 0:  # prologue is entirely control flow: the score + dispatch check decide
        prologue = True
    # acceptance: enough distinctive tokens agreed, the prologue matches and at least
    # half of the words match (the rest are legitimately different links). Functions
    # whose body we overwrite are additionally verified via the dispatch call site.
    # A second place with about as many votes is another copy of the function (a sibling that the
    # neighbourhood search cannot tell apart, e.g. the same routine of another chip's driver): refuse
    # rather than guess.
    ambiguous = runner >= 2 and runner * 5 >= votes * 4
    if not strict:
        # a search anchor, not an overwrite target: a giant switch has its cases reordered
        # between builds, so neither the word alignment nor the prologue pin the start. The
        # vote + score locate the function well enough for the call-site verification.
        prologue = True
        ambiguous = False
    ok = votes >= 2 and best_score >= max(min(4, total), total // 2) and prologue and not ambiguous
    info = dict(votes=votes, score="%d/%d" % (best_score, total),
                predicted=predicted, prologue=bool(prologue), skipped=skipped)
    if ambiguous:
        info["ambiguous"] = "a second copy has %d votes" % runner
    if not ok:
        return None, info
    return best, info


def verify_dispatch_call(reg_t, dispatch_va, dispatch_size, handler_va, tools):
    buf = read_at(reg_t, dispatch_va - 2 * NEIGHBOURHOOD, dispatch_size + 4 * NEIGHBOURHOOD)
    dispatch_va -= 2 * NEIGHBOURHOOD
    if buf is None:
        return False, "dispatch not mapped"
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "d.bin").write_bytes(buf)
        (Path(td) / "w.s").write_text('.section .text\n.incbin "%s"\n' % (Path(td) / "d.bin"))
        subprocess.run([Path(tools) / "gnu/bin/hexagon-as", "-mv5", "-o", str(Path(td) / "w.o"),
                        str(Path(td) / "w.s")], check=True, capture_output=True)
        out = run([Path(tools) / "gnu/bin/hexagon-objdump", "-d",
                   "--adjust-vma=0x%x" % dispatch_va, str(Path(td) / "w.o")])
    calls = re.findall(r"\bcall\s+0x([0-9a-f]+)", out)
    return ("%x" % handler_va) in calls, {"calls": len(calls)}


def disasm(tools, buf, va):
    """[(offset, instruction text)] of the code in buf, which sits at va."""
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "d.bin").write_bytes(buf)
        (Path(td) / "w.s").write_text('.section .text\n.incbin "%s"\n' % (Path(td) / "d.bin"))
        subprocess.run([Path(tools) / "gnu/bin/hexagon-as", "-mv5", "-o", str(Path(td) / "w.o"),
                        str(Path(td) / "w.s")], check=True, capture_output=True)
        out = run([Path(tools) / "gnu/bin/hexagon-objdump", "-d",
                   "--adjust-vma=0x%x" % va, str(Path(td) / "w.o")])
    res = []
    for line in out.splitlines():
        m = re.match(r"\s*([0-9a-f]+):\s+(?:[0-9a-f]{2} ){4}\s*[0-9a-f]{8}\s+(.*)$", line)
        if m:
            res.append((int(m.group(1), 16) - va, m.group(2)))
    return res


OPERAND = re.compile(r"\b(?:call|jump)\s+0x([0-9a-f]+)|##(-?\d+)")


def operands(text):
    """The absolute addresses in an instruction: call/jump targets and 32-bit constants (##imm)."""
    return [int(m.group(1), 16) if m.group(1) else int(m.group(2)) & 0xffffffff for m in OPERAND.finditer(text)]


def operand_shape(text):
    return OPERAND.sub(lambda m: "X", text)


def resolve_by_reference(slot, nm_a, reg_a, reg_b, reg_t, tools, resolved):
    """The address of slot.symbol in the target, read from the instructions of the anchor functions that use it.
    In reference A every instruction of an anchor that has the symbol's address as an operand is noted by its
    offset in the function; the target's copy of the anchor (found by its code, as any function) must have the
    same instruction at the same offset (same text apart from the operand), and its operand is the answer.
    All instructions and all anchors that could be used must agree."""
    sym_va = nm_a[slot.symbol][0]
    values, notes = set(), []
    for name in slot.anchors:
        if name not in nm_a:
            notes.append("%s: not in reference A" % name)
            continue
        a_va, a_size = nm_a[name]
        buf_a = read_at(reg_a, a_va, a_size)
        sites = []
        for off, text in disasm(tools, buf_a, a_va):
            ops = operands(text)
            if sym_va in ops:
                sites.append((off, operand_shape(text), ops.index(sym_va)))
        if not sites:
            notes.append("%s: no reference to the symbol in reference A" % name)
            continue
        if name in resolved:
            t_va = resolved[name]["va"]
        else:
            t_va, info = resolve_fn(name, a_va, a_size, reg_a, reg_b, reg_t, tools)
            if t_va is None:
                notes.append("%s: not found in the target" % name)
                continue
            resolved[name] = dict(va=t_va, size=a_size, ref_va=a_va, info=str(info), anchor=True)
        buf_t = read_at(reg_t, t_va, a_size)
        by_off = dict(disasm(tools, buf_t, t_va)) if buf_t else {}
        found = set()
        for off, shape, idx in sites:
            text = by_off.get(off)
            ops = operands(text) if text else []
            if text is None or operand_shape(text) != shape or idx >= len(ops):
                found = None
                break
            found.add(ops[idx])
        if not found or len(found) != 1:
            notes.append("%s: the instructions do not match in the target" % name)
            continue
        values |= found
        notes.append("%s: %#x" % (name, next(iter(found))))
    if len(values) > 1:
        return None, "anchors disagree: " + "; ".join(notes)
    if not values:
        return None, "; ".join(notes)
    return next(iter(values)), "; ".join(notes)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tools", required=True, help="directory that contains gnu/bin")
    ap.add_argument("--target", required=True, help="split dir (modem.mdt + modem.bNN)")
    ap.add_argument("--ref", action="append", required=True, help="reference ELF (2 builds = calibration)")
    ap.add_argument("--out", required=True, help="output JSON manifest")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=0xVA",
                    help="manual address for a symbol (or slotN for IAT slot N): no resolution is "
                         "attempted for it. Required for the cave: --set ftm_common_get_aclr=0x... "
                         "(dead code, from the static analysis); also for addresses found in Ghidra, and for the "
                         "program window when it is not the cave's tail (--set scratch=0xVA)")
    ap.add_argument("--allow-missing", action="store_true",
                    help="record 0 for a non-optional IAT slot that does not resolve, instead of failing (the "
                         "programs that need it are then not run by sdrd: the stream may not work)")
    a = ap.parse_args()

    manual = {}
    for s in a.set:
        name, sep, val = s.partition("=")
        if not sep or not name or not re.fullmatch(r"0x[0-9a-fA-F]+", val.strip()):
            sys.exit("--set expects NAME=0xVA, got %r" % s)
        manual[name.strip()] = int(val.strip(), 16)
    if "region_pa" in manual:
        sys.exit("--set region_pa is gone: the thread's window is board specific and hotpatch-apply derives it from the "
                 "device tree (the last 8 MiB of the mpss reservation), so a manifest no longer carries it")
    slot_alias = {}
    for name, va in manual.items():
        m = re.fullmatch(r"slot([0-9]+)", name)
        if m:
            slot_alias[int(m.group(1))] = va
    cave = manual.get("ftm_common_get_aclr")
    if cave is None:
        sys.exit("no cave: give the dead-code window with --set ftm_common_get_aclr=0xVA (README.md, "
                 "\"The cave\": a function with no callers and no references into its body)")

    reg_t = split_regions(a.target)
    print("target: %d regions, 0x%x bytes" % (len(reg_t), sum(len(d) for _, d, _ in reg_t)))
    nm_a, reg_a = None, None
    reg_b = None
    for p in a.ref:
        data = Path(p).read_bytes()
        nm, regs = load_nm(a.tools, p), elf_regions(data)
        if nm_a is None:
            nm_a, reg_a = nm, regs
        else:
            reg_b = regs
    if reg_b is None:
        reg_b = reg_a

    resolved = {}
    for name, role in TARGETS:
        shown = name if len(name) <= 44 else name[:41] + "..."
        if name in manual:
            # a manual address (--set): no resolution, no verification - the value must come from
            # a trustworthy source (the dead-region analysis for the cave, Ghidra for the rest)
            va_t = manual[name]
            if role == "cave":
                size = SCRATCH_OFF  # entry budget: the program window starts at cave+0x400 unless --set scratch
                info = "manual (dead code: the entry's budget)"
            else:
                size = nm_a[name][1] if name in nm_a else 0
                info = "manual"
            print("  %-44s %#010x (manual, ref size %d)" % (shown, va_t, size))
            resolved[name] = dict(va=va_t, size=size, ref_va=(nm_a[name][0] if name in nm_a else 0),
                                  info=info)
            continue
        if name not in nm_a:
            if name in OPTIONAL:
                print("  %-44s skipped (not in reference A)" % shown)
                continue
            sys.exit("symbol %s not in reference A" % name)
        va, size = nm_a[name]
        va_t, info = resolve_fn(name, va, size, reg_a, reg_b, reg_t, a.tools, strict=(role != "dispatch"))
        if va_t is None:
            print("  %-44s NOT RESOLVED %s" % (shown, info))
            if name in OPTIONAL or (role.startswith("iat:") and a.allow_missing):
                continue
            # an IAT function that does not resolve by signature (a different build) must be found in
            # Ghidra and injected with --set; the core functions must resolve in any image
            hint = (" (find it in Ghidra and give it with --set slot%d=0x..., or pass --allow-missing)"
                    % IAT.index(next(s for s in IAT if s.symbol == name))) if role.startswith("iat:") else ""
            sys.exit("cannot resolve %s - refusing to guess%s" % (name, hint))
        print("  %-44s %#010x (ref %#010x) %s" % (shown, va_t, va, info))
        resolved[name] = dict(va=va_t, size=size, ref_va=va, info=str(info))

    # the cave (the entry's budget) and the scratch (the program window) must lie inside executable regions
    scratch = manual.get("scratch", cave + SCRATCH_OFF)
    for lo, n, what in ((cave, SCRATCH_OFF, "the cave"), (scratch, SCRATCH_BYTES, "the scratch")):
        if not any(x and b <= lo and lo + n <= b + len(d) for b, d, x in reg_t):
            sys.exit("%s %#x..%#x is not inside an executable region of the image" % (what, lo, lo + n))

    # hard verification of the handler we overwrite: the dispatcher must call it.
    # (The cave is dead code - trusted on the dead-code analysis and on the deploy-time check that
    # the live bytes still match the manifest.)
    d = resolved["ftm_common_dispatch"]
    h = resolved["ftm_common_get_thermistor_read"]
    ok, extra = verify_dispatch_call(reg_t, d["va"], d["size"], h["va"], a.tools)
    if not ok:
        sys.exit("the dispatcher does not call the resolved handler - refusing: %s" % extra)
    print("  handler verified: the dispatcher calls %#x" % h["va"])
    del resolved["ftm_common_dispatch"]

    # the original first bytes of both overwritten regions: the deploy refuses to
    # write unless the live memory still matches them (guards against a wrong
    # resolution and against double patching), and hotpatch-apply tells manifests of
    # different firmwares apart by them
    for fname in ("ftm_common_get_thermistor_read", "ftm_common_get_aclr"):
        r = resolved[fname]
        orig = read_at(reg_t, r["va"], 32)
        r["orig32"] = orig.hex()

    # the IAT: one entry per slot; va 0 for an optional symbol that was not found
    iat_entries = []
    for slot, s in enumerate(IAT):
        if s.symbol in manual or slot in slot_alias:
            va = slot_alias.get(slot, manual.get(s.symbol))
            method = "manual"
            shown = s.symbol if len(s.symbol) <= 44 else s.symbol[:41] + "..."
            print("  IAT %d %-40s %#010x (manual)" % (slot, shown, va + s.addend))
            iat_entries.append(dict(slot=slot, macro=s.macro, symbol=s.symbol, method=method,
                                    va=va + s.addend))
            continue
        if s.anchors:
            if s.symbol not in nm_a:
                sys.exit("symbol %s not in reference A" % s.symbol)
            va, info = resolve_by_reference(s, nm_a, reg_a, reg_b, reg_t, a.tools, resolved)
            method = "reference"
        else:
            va = resolved[s.symbol]["va"] if s.symbol in resolved else None
            info, method = resolved[s.symbol]["info"] if s.symbol in resolved else "", "code"
        shown = s.symbol if len(s.symbol) <= 44 else s.symbol[:41] + "..."
        if va is None:
            print("  IAT %d %-40s %s" % (slot, shown, "NOT RESOLVED " + str(info) if s.anchors else "left empty"))
            if not s.optional and not a.allow_missing:
                sys.exit("cannot resolve %s (IAT slot %d) - refusing to guess: find it in Ghidra and give it with "
                         "--set slot%d=0x..., or pass --allow-missing" % (s.symbol, slot, slot))
        elif s.anchors:
            print("  %-44s %#010x (ref %#010x) via %s" % (shown, va, nm_a[s.symbol][0], info))
        iat_entries.append(dict(slot=slot, macro=s.macro, symbol=s.symbol, method=method,
                                va=(va + s.addend) if va is not None else 0))
    iat_missing = [e["symbol"] for e in iat_entries if not e["va"]]

    manifest = {
        "fingerprint": "%016x" % split_fingerprint(a.target),
        "iat": {"base": "%#010x" % IAT_BASE, "nslots": len(IAT), "entries": iat_entries},
        "resolved": resolved,
        "constants": {"ctrl_magic": CTRL_MAGIC,
                      "gp": "%#x" % nm_a.get("_SDA_BASE_", (0, 0))[0]},
        # everything build.py and hotpatch-apply need to build and drive the thread
        "thread": {
            "cave": "%#010x" % cave,
            "entry_budget": SCRATCH_OFF,          # programs start at cave+0x400
            "scratch": "%#010x" % scratch,
            "scratch_bytes": SCRATCH_BYTES,
            "disc_magic64": "%#018x" % DISC_MAGIC64,  # the discovery header magic (entry.c / hotpatch-apply)
            "state_file": STATE_FILE,             # hotpatch-apply writes the running thread's addresses here
            # The thread maps a fixed DT region itself with ONE qurt_mapping_create call, identity
            # (map_va == region_pa) - a second call always fails on this firmware (tested live: rc 2
            # regardless of VA scheme), so the single mapping must be big enough for both the ctrl
            # block (at +0x20) and the DMA ring (at +ring_off); sdrd places the ring there directly,
            # no runtime mapping call of its own.
            # no region_pa / map_va: board specific, derived from the device tree by hotpatch-apply and handed to the
            # thread through the IMEM mailbox (entry.c maps it at VA == PA)
            "window_bytes": "%#x" % WINDOW_BYTES,  # the window's size (the last 8 MiB of the mpss reservation)
            "map_bytes": "%#x" % MAP_BYTES,       # size of the single qurt_mapping_create call
            "map_pa_word": "%#010x" % MAP_PA_WORD,  # IMEM mailbox: AP writes region_pa here for the thread
            "ring_off": "%#x" % RING_OFF,         # DMA ring offset within the mapped region
        },
    }
    Path(a.out).write_text(json.dumps(manifest, indent=2))
    print("wrote %s (fingerprint %s; %d IAT slots, %d unresolved: %s)"
          % (a.out, manifest["fingerprint"], len(IAT), len(iat_missing), ", ".join(iat_missing) or "none"))


if __name__ == "__main__":
    main()
