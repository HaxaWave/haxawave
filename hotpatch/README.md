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
`rf_sandbox` task, not the writable IMEM of `firmware/patches/0006`, not the
88 MiB pool of `0003`. The `rf_sandbox` task stays what it was made for -
development freedom - and can start the same thread without a restart
(`hotpatch-apply --via-sandbox`).

The modem restores the original firmware on every restart (remoteproc loads
from flash), so the effect of one `hotpatch-apply` run lasts until the modem is
stopped. `sdrd` runs `hotpatch-apply` again when it finds no thread (the
service does it before `sdrd` starts, `sdr-sdrd.service` - with `--no-restart`:
at boot the modem has just come up, so the launch needs no restart of it).

**Status.** Everything here was developed and measured on the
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
| `cave/FindCaveAll.java`, `cave/verify_cave.py` | once per firmware, offline | Ghidra headless on the analyzed image; objdump on the raw image |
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
    --set ftm_common_get_aclr=0xC10BCBD8 --set slot2=0xc0f25c38 --set slot3=0xc12d9d08 \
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

The `--set` values for the stock image are the ones verified live
(section [Verification](#verification)); another stock build (another
phone, another version) has other addresses and needs its own analysis. For
our build, copied from the phone as a split (no ELF of it
survives), the same command with `--ref` on two other builds of ours
resolves nine slots by signature and anchors; the tenth is the twin routine
(`calc_pll_programming`, two byte-identical copies): `--set slot3=0xc1fa02d4`,
the copy of the class without v100, found through its three callers
(`tune_prx_pll`, `tune_tx_pll`, `tune_stg_pll`) and the cluster layout of the
reference build.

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
into **dead code** of the image: a function with no callers and no references
into its body, at least 3 KiB long. The entry goes to `cave+0` (its budget is
1 KiB), the scratch - 2 KiB that `CALL_FN` may run - to `cave+0x400`. There is
no byte signature for "unused", so the cave is never resolved:
`--set ftm_common_get_aclr=0xVA` carries it, and the resolver only checks that
the window lies inside an executable region. **A wrong cave (a live function)
crashes the modem** - restart it and pick another; nothing persistent changes.

Finding one is two steps, for every new image (`cave/`):

1. `cave/FindCaveAll.java` on the analyzed image (Ghidra headless with the
   Hexagon module, about an hour for 27 MB of code; recombine the split first -
   every `modem.bNN` at its program header's offset - and import with
   `-processor Hexagon:LE:32:default -cspec default`). It lists, per executable
   block, the functions without callers and without references into their body
   (`UNCALLED`) and the gaps no function covers (`GAP`); prefer an `UNCALLED`
   whole function in the main code segment.
2. `cave/verify_cave.py` on the raw image, the cross-check with objdump: no
   call or jump, no `##imm` constant, no pointer word may refer into the
   window. Take a `NOT SAFE` seriously even when the references come from
   addresses Ghidra left undefined: on the stock image the analysis covers the
   code poorly (giant bogus functions, large undefined areas), and the first
   cave, `0xC09912AC`, passed Ghidra ("uncalled, no references") but had four
   jumps into it from such an area - live code. The thread ran in it for two
   days of test-mode streams without harm, and the modem took an exception
   about 40 s after every boot and after every ModemManager restart (the code
   is reached in normal operation, not in the test mode; a GPS/WLS routine by
   its size and neighbours). The kernel's crash recovery then hit an oops in
   the audio/SMD unregister path and left the remoteproc's lock held: no
   restart of the modem was possible until the phone was rebooted.

Known caves (both run live):

| image | fingerprint | cave | what it is |
|---|---|---|---|
| stock, Wileyfox Swift | `ad752b85c6a83edc` | `0xC10BCBD8`, 5028 B | `rmnet_sm_init`, never called; scratch `0xC10BCFD8`; no reference by either method. (`0xC09912AC` before: live code - see above) |
| stock, LG Leon V10b (`MPSS.DPM.2.0.c11-00005`) | `7d031ee9852dd0e3` | see `manifests/stock_lg/` | the phone's own partition; no public source is left |
| stock, LG Leon V10z (`c11-00018`, 26.11.2015) | `2fe4b0ea97b06552` | `0xc0d2d96c`, 3708 B | checked by `verify_cave.py`; handler `0xc0dec760`; the addresses are in `manifests/stock_lg_v10z/ftm_thread.json` |
| our build (the phone's custom image) | `f4b7ad5d2f10cc5e` | `0xc0e85ae4`, 4156 B | `qmi_pbm_if_write_record`, never called; scratch `0xc0e85ee4`; no reference at all |

An image whose dead code comes in two pieces can take the scratch elsewhere
(`--set scratch=0xVA`, 2 KiB of dead code): the resolver checks both windows.

**The region.** Nothing the thread needs comes from the modem's heap and
nothing is written to IMEM (the stock DSP cannot). The window is the LAST 8 MiB
of the `mpss` reservation of the device tree (`nura`: 96 MiB, `no-map`; the
images use at most 88 MiB). It is board specific - `0x94000000` on the Wileyfox
Swift, `0x8c000000` on the LG-H340n - so it is **not in the manifest**:
`hotpatch-apply` derives it (`mpss base + size - 8 MiB`), refuses a window that
is not inside a `no-map` node (ordinary RAM would be overwritten by the DSP and
the DMA, and the kernel would overwrite the control block), and publishes its
physical base in an IMEM mailbox, `0x08600F7C`, which the DSP can read. No
address is compiled into the thread, so one build serves every board with that
firmware (`PORTING.md`). The thread maps the region
itself with ONE `qurt_mapping_create` call (identity: VA == PA, uncached-shared,
rwx; IAT slot 9) and keeps everything there:

```
region + 0x000  discovery header  { u64 magic "HWAVDIS1", u32 ctrl_va, u32 scratch_va, u32 version, pad }
        + 0x020  control block    (the rf_sandbox protocol, magic 'RDBX')
        + 0x050  alive counter    (moves every ~4 ms while commands flow, every ~50 ms when idle)
        + 0x10000 top of the thread's own stack (grows down towards +0; the stub's heap block only gets it here)
        + 0x100000 (ring_off)  the sample stream's DMA ring (sdrd places it there; 3 MiB, to the end of the mapping)
```

A second `qurt_mapping_create` call always fails (rc 2, whatever the VA
scheme; tested live) - this firmware has exactly one spare mapping slot - so
that one mapping (4 MiB) covers the ring as well, and `sdrd` never maps
anything. `QURT_MEM_CACHE_WRITEBACK` was tried and dropped: AP writes beyond the
first 32 bytes never became visible to the DSP; `QURT_MEM_CACHE_NONE_SHARED` is
the attribute meant for AP/DSP sharing.

**The trigger** (`stub.c`). The body of FTM command 165
(`FTM_GET_UNIFIED_ENH_THERM`) is replaced with a 168-byte stub. The FTM
dispatcher calls it with the standard sret convention; the stub flushes the
DSP caches (`qurt_mem_cache_cleaninvall`: the thread's code was written into
the image a moment before, and must not be served from a stale line), creates
the thread (stack from `modem_mem_alloc`, priority 254) and returns `NO_RSP` -
the dispatcher drops the packet, the AP sees no reply for this one command. The
thread then maps the region and writes the header; `hotpatch-apply` reads the
header at the region PA (it knows the PA: no scan), checks the control block
and runs a `CALL_FN` round trip with a 12-byte test program.

**The worker thread** (`entry.c`). Same protocol as the `rf_sandbox` task:
`seq`/`ack`, `cmd` 29 = `CALL_FN` of a function inside the scratch with three
arguments, result in `result`. The loop sleeps between looks at the control
block (`qurt_timer_sleep`, 4 ms while commands flow, 50 ms after a second
without one) instead of spinning, so the DSP can idle; when a command arrives
it runs `qurt_mem_cache_cleaninvall()` (the program the AP wrote into the
scratch must not be served from a stale instruction-cache line), executes
the program and acks. The thread runs on its own stack inside the region,
not on the block the stub asked the modem heap for. It holds no
build-dependent address: every firmware function is resolved with `--defsym`
at link time (`qurt_thread_create`, `modem_mem_alloc`, `qurt_timer_sleep`,
`qurt_mem_cache_cleaninvall`), every other address comes from the manifest
through `-D`.

**The Import Address Table.** The DSP programs of `sdr/dsp/` call firmware
functions through ten words of IMEM, `0x08600F54..0x08600F7C`, which
`hotpatch-apply` fills from the manifest (`IAT_DESIGN.md`). Slot 9 is the
thread's own (`qurt_mapping_create`). The table is not cleared by a modem
restart, so every slot is written on every apply.

**Finding the manifest.** Several firmwares can be installed at once, one
directory each under `/usr/lib/hotpatch/<name>/` (`stock`, `custom`); the
manifests of the stock firmware of each supported phone are in `manifests/`: `stock_wileyfox/` (the Wileyfox Swift's modem,
fingerprint `ad752b85c6a83edc`), `stock_lg/` (the LG Leon's factory V10b firmware, `7d031ee9852dd0e3`) and `stock_lg_v10z/` (its V10z, `2fe4b0ea97b06552`). The Nura card
(`../nura/card`) carries all of them. Without
`--dir`, `hotpatch-apply` looks at the firmware in memory: the manifest whose
addresses hold either its snapshot of the original code (`orig32` of the handler
and the cave) or its own modules is the right one. Two for one firmware is an
error unless the state file names the one that launched the running thread.
`sdrd` names the firmware it works with (`qcom-sdr-switch-fw use`, `sdr/README.md`) and
switches the modem to it when another one runs; right after such a switch it
calls `hotpatch-apply --no-restart` (the modem was restarted a moment before).
The service does the same at boot, after waiting for the modem to come up:
the launch costs no modem restart there. Every restart of the modem reshuffles
its devices on the AP side, and the kernel of this phone with the audio
drivers loaded has oopsed on that (a udev worker; PID 1 then hangs) - once,
on two restarts in a row - so the fewer the better (`nura/README.md`).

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
On a firmware that has the `rf_sandbox` task (`firmware/patches/0006`), the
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
write into memory the kernel uses: 96 MiB `mpss` (`nura/wileyfox-swift/kernel/patches/0202`).
`hotpatch-apply` reads the reservation's base, not its size; `nura/check_devmem.py`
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

Live on the stock image (Wileyfox Swift, before the unification):

- deploy (stub at `0xC0F94940`, live bytes matching), trigger, thread up,
  header at `0x94000000`, control block at `0x94000020`, `CALL_FN` round trip
  `0x5A5A`; the single identity mapping with cache attribute 6 (`7` was
  broken); a second mapping fails with rc 2;
- the stream on that thread (`sdrd`): 7.65 and 14.29 MS/s measured on a band 8
  channel, the ring inside the mapping; band widening, free tuning and the
  firmware's PLL routine through IAT slots 2, 3, 4 (the runs,
  before the unification). On a band 3 channel the stream then ran at 18 MS/s
  while 7.68 was programmed: the firmware leaves the sample-rate chain in
  another state, and `sdrd` now programs it from the table at every START
  (`sdr/tests/rate_test.py`).

Offline, on the stock split (`firmware_split`, fingerprint `ad752b85c6a83edc`):
`build-manifest.sh` reproduces the deployed modules byte for byte
(`ftm_thread_entry.bin` 860 B, sha256 `45fdf48c...`; `ftm_thread_stub.bin` 156 B,
`d435113a...`) and the live-tested manifest (same resolved addresses, same IAT).
`test_hotpatch_apply.py` runs `hotpatch-apply` against a simulated modem memory
and thread: manifest selection, the alive check (idle, inside a program, dead,
a stale state file), the FTM launch end to end, `--via-sandbox` (31 checks).

Live, both firmwares, with the unified code: the FTM
launch on stock by the new `hotpatch-apply` (restart, deploy, `CALL_FN`
0x5A5A, state file); the service's `ExecStartPre` finding it running; streams
at 7.68 MS/s (7.681 measured, 6002 records/s) on band 3 and band 8 channels
and at 14.4 MS/s (14.399 measured); `hotpatch-apply --check` during a stream
says running and no longer restarts the modem; after an out-of-band modem
restart the next START brings the thread up by itself; the manifest selection
with both manifests installed is unambiguous; `sdrd` switched the phone from
custom to stock and from stock to custom at START when its setting said so
(one restart each, `--no-restart` right after the switch), launching the
thread on the custom image through its cave; `--via-sandbox` on the custom
image started the thread without any restart (the `rf_sandbox` task ran the
trampoline), and the stream ran on that thread too (band 8, 14.4 MS/s).

The sample-rate fix (the chain programmed from the table at every START) is
confirmed by the "measured sample rate" lines above; the earlier 18 MS/s on a
band 3 channel has not reappeared, but the state that caused it was never
reproduced on purpose, so the proof is: every measurement lands on the
programmed rate.

Live, after the cave change (stock cave `0xC10BCBD8`) and with
the sleeping thread: two boots with the thread started by the service before
the session began - 0 modem exceptions where every boot before had one
(3 of 3 boots); ModemManager restarted twice with the thread alive - 0
exceptions (4 of 4 crashes before); streams on stock at 7.68 and 14.4 MS/s
with the 3 MiB ring; the switch stock -> custom and back through sdrd with
the thread launched on both; `--via-sandbox` on custom with the new entry
(14.400 MS/s measured on a band 8 channel).
