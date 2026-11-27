# IAT (Import Address Table): firmware-portable DSP programs

Status: implemented (2026-11-28/29); live on the stock image. The slot list is
`IAT` in `hotpatch/resolve_addrs.py` - the single place that defines it.

## Problem

The DSP programs (`sdr/dsp/*.s`, `sdr/dsp/*.c`) call firmware functions and use
firmware data. Linked with the addresses of one firmware build, a program is
right only for that build: every firmware change meant rebuilding
`dsp_blobs.bin`, reinstalling it, and keeping a fingerprint check so that a
program was never run on the image it was not made for. And the stock image has
no symbol table to build against at all.

## The table

Ten words of the modem's IMEM, `0x08600F54..0x08600F7C`, hold firmware
addresses: slot *i* is the address (function or data, plus an addend) the
programs reach as `IAT_BASE + 4*i`. The AP fills the table for the firmware in
memory before any program runs (`hotpatch-apply`, from the manifest that
`resolve_addrs.py` made for that firmware). IMEM is not cleared by a modem
restart, so every slot is written on every apply, including the empty ones.

```
slot  macro                             symbol                              used by
 0    IAT_MODEM_MEM_ALLOC               modem_mem_alloc                     mem_alloc.s, stub.c (by --defsym)
 1    IAT_MODEM_MEM_FREE                modem_mem_free                      (none yet)
 2    IAT_RFLTE_NV_SET_CARD_DEFAULTS    rflte_nv_set_card_defaults          nv_bands.c
 3    IAT_WTR4905_CALC_PLL_PROGRAMMING  wtr4905_common_instance_class::     pll_calc.c
                                        calc_pll_programming
 4    IAT_RFLM_CCS_SEND_COMMON_RF_EVENT rflm_ccs_send_common_rf_event       ccs_replay.s
 5    IAT_QURT_SYSCLOCK_GET_HW_TICKS    qurt_sysclock_get_hw_ticks          mcdma.c
 6    IAT_RF_CCS_TRANSACTION_DONE       rf_ccs_transaction_done (a byte)    ccs_replay.s
 7    IAT_MC_QTAIL                      the DMA driver's queue tail (+4)    mcdma.c
 8    IAT_MC_ENQ                        the DMA driver's enqueue function   mcdma.c
 9    IAT_QURT_MAPPING_CREATE           qurt_mapping_create                 the worker thread (entry.c), no program
```

Right after it, `0x08600F7C`, is the mailbox with the region's physical base
that the thread reads at start; the thread's own control block is in that
region, no longer in IMEM (`0x08600F80` is unused now, as is the old `HTCH`
table at `0x08600F40`). The `rf_sandbox` task's table at `0x08600F00` is
untouched.

A slot is **0** when the firmware has no such symbol or its address is not
known for that image. sdrd does not run a program whose slots are empty
(`iat_ready()`): the stream still works, with that feature missing - no band
widening without slot 2, no free tuning without 4, the driver's own PLL formula
without 3.

## How a program uses it

In C (`nv_bands.c`, `pll_calc.c`):

```c
static inline u32 iat_call_rflte_nv_set_card_defaults(void* mask)
{
    typedef u32 (*fn_t)(void*);
    u32 slot_addr = IAT_BASE + 4 * IAT_RFLTE_NV_SET_CARD_DEFAULTS;
    u32 fn_va;
    __asm__ volatile("%0 = memw(%1+#0)" : "=r"(fn_va) : "r"(slot_addr) : "memory");
    return ((fn_t)fn_va)(mask);
}
```

In assembly (`mem_alloc.s`, `ccs_replay.s`):

```
{ r28 = ##(IAT_BASE + 4*IAT_MODEM_MEM_ALLOC) }
{ r28 = memw(r28 + #0) }
{ callr r28 }
```

`build_blobs.py` defines `IAT_BASE` and the slot numbers (`-D` / `--defsym`)
from the list in `resolve_addrs.py`, so the two cannot drift apart; the
`#ifndef` fallbacks in the sources are for standalone compilation only.
The constant IMEM address is read through inline asm (build rule 2 of
`hotpatch/README.md`).

## What the programs became

- **Position independent**: each is linked at two addresses and the results
  compared; a program that still references a firmware symbol does not link
  (`build_blobs.py` passes no `--defsym` for firmware functions any more), one
  with an absolute address fails the comparison. `mcdma.c` calls its own `work()`
  with a direct `call` for that reason, and takes the block size as an
  argument instead of knowing the allocation's size.
- **One file for every firmware**: `dsp_blobs.bin` ("SDR3": count, a legacy
  fingerprint field that is always 0, then per program name, entry *offset*,
  size, offset). Building needs no firmware image; `sdrd` runs a program from
  wherever the worker thread's scratch area is (`scratch_va + entry`).

## Adding a slot

1. Add an `IatSlot(...)` at the end of `IAT` in `resolve_addrs.py` (the slot
   number is the position; the mailbox follows the table, so nothing else may
   come after it). Say whether the symbol is `optional` (a firmware without it
   still streams) and, when its own bytes carry no signal, which functions
   `anchors` hold its address as an operand.
2. Name the `IAT_...` macro in the program; `build_blobs.py` refuses a macro
   that is not in the list.
3. If the program must not run with the slot empty, add it to `NEEDS[]` in
   sdrd's `iat_ready()`, and to `IAT_SLOT_*` there.
4. Build the manifest for every firmware again (`hotpatch/build-manifest.sh`):
   the resolver finds the symbol by its bytes, by its anchors, or it must be
   given with `--set slotN=0xVA` from Ghidra - or left empty with
   `--allow-missing`.

## Resolution on the stock image

`modem_mem_alloc`, the DMA driver's function and `qurt_mapping_create` resolve
by signature; the queue tail and `rf_ccs_transaction_done` through their
anchors. Four symbols were not resolved by signature there (two of them have a
second copy in the image) and are given with `--set` from Ghidra (stock,
fingerprint `ad752b85c6a83edc`): slot 2 `0xc0f25c38`, slot 3 `0xc12d9d08`
(copy B of the routine; copy A at `0xc06c24d0` has two callers), slot 4
`0xc0f5e390`, slot 5 `0xc14698c0` (the tick counter the `qurt_sysclock` stub
jumps to). A build with a symbol table resolves everything by itself.

## The thread's own calls

`entry.c` and `stub.c` are built per firmware and still call `qurt_thread_create`,
`modem_mem_alloc` and `qurt_mem_cache_cleaninvall` through `--defsym`
addresses: they must be linked at their addresses anyway (the entry at the
cave, the stub at the handler), so the IAT buys nothing there - except for the
one call the thread makes before anything else, `qurt_mapping_create` through
slot 9, because the mapping is what everything else depends on. The register
save/restore helpers come from the compiler's `libgcc.a`, not from the
firmware's TCM copies: the compiler's work on every image.
