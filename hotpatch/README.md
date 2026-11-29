# hotpatch: run your own code on the modem DSP without modifying the firmware

A mechanism for starting a worker thread on the Hexagon DSP of an MSM8916 modem
at runtime, by writing code into the modem's RAM and triggering it through an
existing FTM diagnostic command. No firmware rebuild, no reflash, no permanent
change to the phone. It works on the **stock image** (no symbol table, no
`rf_sandbox` task, a DSP that cannot write IMEM) and on a **custom build**
alike: the code is the same, a firmware differs only in the addresses of its
manifest.

The thread is the executor of the DSP programs of `sdr/dsp/` (`sdrd` loads a
program into the thread's scratch area and runs it with `CALL_FN`), so the
sample stream no longer needs anything from a custom firmware build: not the
`rf_sandbox` task, not the writable IMEM of `firmware/patches/0007`, not the
88 MiB pool of `0003`. The `rf_sandbox` task stays what it was made for -
development freedom - and can start the same thread without a restart
(`hotpatch-apply --via-sandbox`).

The modem restores the original firmware on every restart (remoteproc loads
from flash), so the effect of one `hotpatch-apply` run lasts until the modem is
stopped. `sdrd` runs `hotpatch-apply` again when it finds no thread (the
service does it before `sdrd` starts, `sdr-sdrd.service`).

**Status (2026-11-29).** Everything here was developed and measured on the
stock image of one Wileyfox Swift; see [Verification](#verification) for what
was run live and what was not. The custom-build route is built and host-tested
but has not been run on a phone: it needs a dead-code window of that image
([the cave](#the-cave)), which is not known yet.

## Files

| file | when | where it runs |
|---|---|---|
| `resolve_addrs.py` | once per firmware, offline | PC; needs the firmware as the phone loads it and a reference ELF with symbols |
| `build.py` | once per firmware, offline | PC; compiles `entry.c`, `stub.c`, `trampoline.c` for the Hexagon (tools 6.4.06.a) |
| `build-manifest.sh` | once per firmware, offline | PC; the two steps above in one go |
| `hotpatch-apply` | on demand (the service does it) | phone, as root: start the thread, verify it, record where it is |
| `test_hotpatch_apply.py` | after changes | PC; `hotpatch-apply` against a simulated modem |
| `entry.c` | source | DSP: the worker thread, linked at the cave |
| `stub.c` | source | DSP: the FTM handler body that starts the thread |
| `trampoline.c` | source | DSP: the same, run by the `rf_sandbox` task (development) |
| `IAT_DESIGN.md` | reference | the Import Address Table the DSP programs use |

## Full procedure

```
# PC: one directory per firmware - it is what gets installed under /usr/lib/hotpatch/<name>/
# stock image: SPLIT = the copy of the phone's modem.mdt + modem.bNN (taken from the phone),
#              REF = any build of the same SDK that has a symbol table
hotpatch/build-manifest.sh --split SPLIT --ref REF.elf \
    --set ftm_common_get_aclr=0xC09912AC --set slot2=0xc0f25c38 --set slot3=0xc12d9d08 \
    --set slot4=0xc0f5e390 --set slot5=0xc14698c0 --out build/stock
# a build of our own: sdr/build.sh does this step when HOTPATCH_CAVE is set

# phone: install it next to hotpatch-apply (sdr/install.sh does both)
sudo mkdir -p /usr/lib/hotpatch/stock && sudo cp build/stock/* /usr/lib/hotpatch/stock/
sudo install -m 755 hotpatch/hotpatch-apply /usr/local/bin/hotpatch-apply

# phone: start the thread (restarts the modem, ~20 s; nothing happens when it already runs)
sudo hotpatch-apply
sudo hotpatch-apply --check && echo running
sudo hotpatch-apply --dry-run      # says what it would do, writes nothing
```

The `--set` values for the stock image are the ones verified on 2026-11-28/29
(section [Verification](#verification)); another stock build (another
phone, another version) has other addresses and needs its own analysis.

## How it works

**Address resolution.** `resolve_addrs.py` locates the firmware functions by
byte-signature matching: rare 32-bit words of each function (from a reference
build of the same SDK) vote for the constant VA shift at which they reappear in
the target image. Words that are too common to carry signal are skipped;
consecutive word pairs are used for small functions. The handler is additionally
verified by disassembling the target's own FTM dispatcher and checking that it
contains a `call` to the resolved address. A symbol whose own bytes carry no
signal (a data object, a 4-byte jump stub) is read from the instruction of a
function that uses it. No symbol table is needed; the method works on stock
images. What it does not resolve is given with `--set` (below, and
`rflte_nv_set_card_defaults`, `calc_pll_programming`, `rflm_ccs_send_common_rf_event`,
`qurt_sysclock_get_hw_ticks` on the stock image: found in Ghidra).

**The cave.** The thread's entry and the programs' scratch area are written
into **dead code** of the image: a function with no callers, no references to
its entry and no references into its body (checked in Ghidra: every xref, and
that no 32-bit word in the image points into the window), at least 3 KiB long.
The entry goes to `cave+0` (its budget is 1 KiB), the scratch - 2 KiB that
`CALL_FN` may run - to `cave+0x400`. There is no byte signature for "unused",
so the cave is never resolved: `--set ftm_common_get_aclr=0xVA` carries it,
and the resolver only checks that the window lies inside an executable region.
On the stock image: `0xC09912AC`, 8288 B of unreachable code, scratch at
`0xC09916AC`. **A wrong cave (a live function) crashes the modem** - restart
it and pick another; nothing persistent changes.

**The region.** Nothing the thread needs comes from the modem's heap and
nothing is written to IMEM (the stock DSP cannot). The AP reserves 8 MiB above
the modem images in the device tree (`pmos`, `0x94000000..0x94800000`, a window
neither image uses) and publishes the region's physical base in an IMEM
mailbox, `0x08600F7C`, which the DSP can read. The thread maps the region
itself with ONE `qurt_mapping_create` call (identity: VA == PA, uncached-shared,
rwx; IAT slot 9) and keeps everything there:

```
region + 0x000  discovery header  { u64 magic "HWAVDIS1", u32 ctrl_va, u32 scratch_va, u32 version, pad }
        + 0x020  control block    (the rf_sandbox protocol, magic 'RDBX')
        + 0x050  alive counter    (moves every ~4 ms while the thread is idle)
        + 0x100000 (ring_off)  the sample stream's DMA ring (sdrd places it there; 1 MiB)
```

A second `qurt_mapping_create` call always fails (rc 2, whatever the VA
scheme; tested live) - this firmware has exactly one spare mapping slot - so
that one mapping (4 MiB) covers the ring as well, and `sdrd` never maps
anything. `QURT_MEM_CACHE_WRITEBACK` was tried and dropped: AP writes beyond the
first 32 bytes never became visible to the DSP; `QURT_MEM_CACHE_NONE_SHARED` is
the attribute meant for AP/DSP sharing.

**The trigger** (`stub.c`). The body of FTM command 165
(`FTM_GET_UNIFIED_ENH_THERM`) is replaced with a 156-byte stub. The FTM
dispatcher calls it with the standard sret convention; the stub creates the
thread (stack from `modem_mem_alloc`, priority 254) and returns `NO_RSP` - the
dispatcher drops the packet, the AP sees no reply for this one command. The
thread then maps the region and writes the header; `hotpatch-apply` reads the
header at the region PA (it knows the PA: no scan), checks the control block
and runs a `CALL_FN` round trip with a 12-byte test program.

**The worker thread** (`entry.c`). Same protocol as the `rf_sandbox` task:
`seq`/`ack`, `cmd` 29 = `CALL_FN` of a function inside the scratch with three
arguments, result in `result`. The loop runs `qurt_mem_cache_cleaninvall()`
before each command, executes the program and acks. It holds no
build-dependent address: every firmware function is resolved with `--defsym`
at link time, every other address comes from the manifest through `-D`.

**The Import Address Table.** The DSP programs of `sdr/dsp/` call firmware
functions through ten words of IMEM, `0x08600F54..0x08600F7C`, which
`hotpatch-apply` fills from the manifest (`IAT_DESIGN.md`). Slot 9 is the
thread's own (`qurt_mapping_create`). The table is not cleared by a modem
restart, so every slot is written on every apply.

**Finding the manifest.** Several firmwares can be installed at once, one
directory each under `/usr/lib/hotpatch/<name>/` (`stock`, `custom`). Without
`--dir`, `hotpatch-apply` looks at the firmware in memory: the manifest whose
addresses hold either its snapshot of the original code (`orig32` of the handler
and the cave) or its own modules is the right one. Two for one firmware is an
error unless the state file names the one that launched the running thread.
`sdrd` names the firmware it works with (`qcom-sdr-sdrd-fw`, `sdr/README.md`) and
switches the modem to it when another one runs; right after such a switch it
calls `hotpatch-apply --no-restart` (the modem was restarted a moment before).

**The state file** (`/run/sdr/hotpatch_thread`, `thread.state_file` in the
manifest): `ctrl_pa`, `counter_pa`, `scratch_va`, `region_pa`, `ring_off`, the
modem generation and the manifest's directory - what `sdrd` reads (`--thread-state`).
Its `gen` (the diag device's change time) ties it to one modem boot.

**The alive check.** The modem is up, the header at the region PA has the magic,
the control block has the magic, and the thread is active: its counter moves,
or it sits inside a DSP program (status idle with a `seq` that is not acked -
during a stream the counter only moves between commands). The program case
counts only with a state file of this modem boot: a block left behind by a
modem that died mid-program would otherwise look alive.

**The second launcher: `--via-sandbox`** (`trampoline.c`, development only).
On a firmware that has the `rf_sandbox` task (`firmware/patches/0007`), the
thread can be started **without the FTM hook and without a modem restart**:
the trampoline is loaded into the sandbox's scratch area and run with the
sandbox's `CALL_FN`; it creates the thread from three addresses passed in
registers (entry point, `qurt_thread_create`, `modem_mem_alloc`), so it holds
no address and is position independent. Only the cave is written to. The
sandbox task flushes the instruction cache right before it calls the
trampoline, after the entry was written, so the thread starts with a clean
cache as well. `hotpatch-apply` stops `sdr-sdrd` first (the sandbox's control
block must not be in use). Once the thread runs, nothing differs between the
two launchers.

## Safety

`hotpatch-apply` checks the live bytes at both patched addresses before writing
(the manifest records the original 32 bytes of each). A mismatch means a wrong
firmware or an already-patched modem - the apply refuses and exits. The modem
restart is required because those regions must not have been executed in the
current boot: a region that has already been fetched can have stale lines in
the instruction cache. `modem_restart()` stops `q6voiced` for the restart (it
keeps the Q6 busy and makes a remoteproc stop a no-op) and insists on evidence
that the restart happened (the state left `running`, the diag device was
recreated) before deploying. A verify failure says what to check and does not
retry. Nothing is written to flash; `reboot` is the undo button.

The region must be reserved in the device tree, or the AP and the DSP would
write into memory the kernel uses: 96 MiB `mpss` (`pmos/kernel/patches/0004`).
`hotpatch-apply` reads the reservation's base, not its size; `pmos/check_devmem.py`
checks the size on the phone.

## Build rules (each was a real failure)

1. Compile with the vendor GCC (Hexagon 6.4.06.a), never hand-write stack frames.
2. Every constant-address access through inline asm (`memw(%0+#0) = %1`): a
   plain C pointer dereference at a constant address becomes GP-relative and
   lands at a wrong address (the GP register differs from its link-time value
   at runtime).
3. The control block is in the mapped region, never in code memory (`.text` is
   R+E for the DSP).
4. `__attribute__((section(".text.entry")))` on the entry function.
5. Firmware addresses only from `resolve_addrs.py` output or from Ghidra
   (`--set`), never estimated.
6. Never call `ftm_common_malloc_rsp_pkt` from the stub (crashes the modem with
   a CCS fatal error; `NO_RSP` is safe and sufficient).
7. IMEM is not cleared by a modem restart - write every IAT slot on every apply.
8. The modem is restarted before writing into code regions (stale I-cache).
9. `/dev/mem` writes bypass the Q6 caches - the DSP side does
   `dccleaninva` around AP-shared data it reads or writes (see `sdr/dsp/mcdma.c`).
10. Calls through function pointers with more than four arguments are written in
    asm with the argument registers set explicitly: GCC 4.6 was seen to drop the
    fifth (`entry.c`, `map_region`).

## Verification

Live on the stock image (Wileyfox Swift, 2026-11-27 .. 29):

- deploy (entry at `0xC09912AC`, stub at `0xC0F94940`, live bytes matching),
  trigger, thread up, header at `0x94000000`, control block at `0x94000020`,
  `CALL_FN` round trip `0x5A5A`; the single identity mapping with cache
  attribute 6 (`7` was broken); a second mapping fails with rc 2;
- the stream on that thread (`sdrd`): 7.65 and 14.29 MS/s measured on a band 8
  channel, 1 MiB ring inside the mapping; band widening, free tuning and the
  firmware's PLL routine through IAT slots 2, 3, 4 (the runs of 2026-11-29). On a
  band 3 channel the stream ran at 18 MS/s while 7.68 was programmed: the
  firmware leaves the sample-rate chain in another state there, and `sdrd` now
  programs it from the table at every START (`sdr/tests/rate_test.py`) - that
  fix has not been run on the phone yet.

Offline, on the stock split (`firmware_split`, fingerprint `ad752b85c6a83edc`):
`build-manifest.sh` reproduces the deployed modules byte for byte
(`ftm_thread_entry.bin` 860 B, sha256 `45fdf48c...`; `ftm_thread_stub.bin` 156 B,
`d435113a...`) and the live-tested manifest (same resolved addresses, same IAT).
`test_hotpatch_apply.py` runs `hotpatch-apply` against a simulated modem memory
and thread: manifest selection, the alive check (idle, inside a program, dead,
a stale state file), the FTM launch end to end, `--via-sandbox` (31 checks).

Not tested on a phone: the unified `hotpatch-apply` itself (its predecessor
with the OEM code paths ran there; the stock-firmware path is the same logic),
`--via-sandbox`, and the whole custom-build route. For a custom build the
dead-code window has to be found first ([the cave](#the-cave)); the spare
mapping slot was free on the one custom build that was tried (2026-11-28).
