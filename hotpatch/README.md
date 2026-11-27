# hotpatch: run your own code on the modem DSP without modifying the firmware

A mechanism for starting a worker thread on the Hexagon DSP of an MSM8916 modem
at runtime, by writing code into the modem's RAM and triggering it through an
existing FTM diagnostic command. No firmware rebuild, no reflash, no permanent
change to the phone.

The thread is a full replacement for the `rf_sandbox` task (firmware/patches/0007):
it implements the same control-block protocol, takes over the IMEM discovery table
so any application that uses the task finds the thread instead, and uses the same
scratch area for DSP programs. The rf_sandbox task keeps running (its heartbeat
counter keeps ticking) but its control block is never used again.

The modem restores the original firmware on every restart (remoteproc loads from
flash), so the effect of one `hotpatch-apply` run lasts until the modem is stopped.
`hotpatch-apply` detects this and re-applies automatically.

## Files

| file | when | where it runs |
|---|---|---|
| `resolve_addrs.py` | once, offline | PC; needs two reference ELFs |
| `build.py` | once, offline | PC; compiles entry.c and stub.c for the Hexagon; needs the 6.4.06.a toolchain |
| `hotpatch-apply` | on demand | phone, as root |
| `entry.c` | (source for build.py) | DSP (linked at the cave VA) |
| `stub.c` | (source for build.py) | DSP (linked at the FTM handler VA) |

## Full procedure

```
# PC: resolve addresses from the firmware image the phone actually runs
python3 resolve_addrs.py --tools $HEXAGON --target /path/to/split \
    --ref REF_A.elf --ref REF_B.elf --out ftm_thread.json

# PC: build the two DSP modules
python3 build.py --tools $HEXAGON --manifest ftm_thread.json --out build/

# phone: install
scp build/ftm_thread.json build/ftm_thread_entry.bin build/ftm_thread_stub.bin \
    build/test_program.bin hotpatch-apply  phone:/usr/lib/hotpatch/

# phone (as root): start the thread
hotpatch-apply

# confirm
hotpatch-apply --check && echo running
```

The first `hotpatch-apply` run restarts the modem (~15 s). Subsequent runs on the
same boot are instant (the check returns 0 immediately).

## How it works

**Address resolution.** `resolve_addrs.py` locates all required firmware functions
by byte-signature matching: rare 32-bit words of each function (from a reference
build of the same SDK) vote for the constant VA shift at which they reappear in the
target image. Words that are too common to carry signal are skipped; consecutive
word pairs are used for small functions. The handler is additionally verified by
disassembling the target's own FTM dispatcher and checking that it contains a
`call` to the resolved address. No symbol table is needed; the method works on OEM
firmware images.

**The trigger.** The body of FTM command 165 (`FTM_GET_UNIFIED_ENH_THERM`) is
replaced with a 164-byte stub (`stub.c`). The FTM dispatcher calls it with the
standard sret convention; the stub creates the thread and returns `NO_RSP` - the
dispatcher drops the packet, the AP side sees no reply for this one command, and
the spawn is confirmed through the thread's control block in IMEM.

**The worker thread.** Its control block lives in IMEM (0x08600F80), next to the
rf_sandbox task's IMEM table. At startup it writes its own address into the table's
ctrl word (word 2), so any code that discovers the sandbox through the table finds
the thread instead. The scratch area VA is also read from the table (word 3), not
compiled in. The loop runs `qurt_mem_cache_cleaninvall()` before each command (the
AP writes programs through /dev/mem, bypassing the CPU cache), then executes the
program and acks, exactly as the rf_sandbox task does.

**Safety.** `hotpatch-apply` checks the live bytes at both patched addresses before
writing (the manifest records the original 32 bytes of each). A mismatch means a
wrong firmware or an already-patched modem - the apply refuses and exits. The modem
restart is required because those regions must not have been executed in the current
boot: a region that has already been fetched can have stale lines in the
instruction cache, and without the rf_sandbox task (which does `cleaninvall` every
second) there is no flush available.

## Build rules (each was a real failure)

1. Compile with the vendor GCC (Hexagon 6.4.06.a), never hand-write stack frames.
2. Every constant-address access through inline asm (`memw(%0+#0) = %1`).
3. The control block must be in IMEM, not in code memory (`.text` is R+E for the DSP).
4. `__attribute__((section(".text.entry")))` on the entry function.
5. Firmware function addresses only from `resolve_addrs.py` output, never estimated.
6. Never call `ftm_common_malloc_rsp_pkt` from the stub (crashes the modem with a
   CCS fatal error; NO_RSP is safe and sufficient).

## Porting to OEM firmware

Point `--target` at the OEM split (modem.mdt + modem.bNN) and use SDK-build
references for `--ref`. The FTM subsystem and the QuRT kernel come from the same
SDK drop, so the signatures transfer. What is different on OEM: the rf_sandbox task
and its scratch and IMEM table do not exist (that is our patch). A port needs a
control block in a DSP-writable region at a fixed address (OEM IMEM is read-only
for the DSP), a payload area in unused executable code, and a discovery mechanism
for both. The entry already discovers its bounds at startup; only the source of
those bounds changes.
