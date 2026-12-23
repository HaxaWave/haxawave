/*
 * entry.c - the hotpatch worker thread.
 *
 * Runs as a QuRT thread (priority 254) started by stub.c (or, for development, by
 * trampoline.c from the rf_sandbox task), on the stock firmware and on a custom
 * build alike. It is the executor of the DSP programs of sdr/dsp: sdrd talks to it
 * through a control block with the rf_sandbox task's protocol ('RDBX') and loads
 * the programs into a scratch window that CALL_FN may run.
 *
 * Nothing in the modem heap and nothing in IMEM is written by the DSP. On the stock
 * firmware the DSP cannot write IMEM at all, and memory from modem_mem_alloc proved
 * unstable there (the modem overwrites it; the pool caps near 1.5 MiB). So the
 * thread maps a physical region that the AP reserved in the device tree, with ONE
 * qurt_mapping_create call, and keeps everything of its own there:
 *   - the AP writes the region's physical base into an IMEM mailbox (MAP_PA_WORD),
 *     which the DSP can read;
 *   - the thread calls qurt_mapping_create(region_pa, region_pa, MAP_BYTES,
 *     uncached-shared, rwx) through IAT slot IAT_QURT_MAPPING_CREATE, giving itself
 *     a writable mapping of the region at VA == region_pa;
 *   - the discovery header, the ctrl block and the alive counter live at region_pa; the
 *     AP reads them at region_pa through /dev/mem (it knows the PA: no scan).
 * VA == region_pa (identity). Tested live: a SECOND qurt_mapping_create call
 * always fails (rc 2, whatever the VA scheme) - this firmware has exactly one spare
 * mapping slot. So this ONE call must cover everything sdrd needs too: MAP_BYTES is
 * big enough for the ctrl block AND the DMA ring (sdrd places the ring at
 * region_pa + ring_off, inside the same mapping, with no mapping call of its own -
 * see resolve_addrs.py). The scratch (the program window) is dead code at SCRATCH
 * (build.py). The IAT stays in IMEM (read-only for the DSP, filled by the AP). The
 * mapping is QURT_MEM_CACHE_NONE_SHARED (uncached, meant for AP/DSP sharing - see
 * QURT_CACHE_AP_SHARED below for why write-back was tried and dropped), so the
 * dccleaninva calls here are belt-and-suspenders, not load-bearing.
 *
 * There are no build-dependent addresses in this file: every firmware function is
 * resolved with --defsym at link time, every other address comes from the manifest
 * through -D (build.py).
 *
 * Build rules (see README.md - each was a real failure):
 *   - GCC only, never hand-written stack frames
 *   - every constant-address access through inline asm
 *   - the ctrl block is in the mapped region, never in .text (.text is R+E for the DSP)
 *   - __attribute__((section(".text.entry"))) on the entry function
 *
 * Region layout at region_pa (VA == PA):
 *   +0x000  discovery header {u64 magic, u32 ctrl_va, u32 scratch_va, u32 version, pad}
 *   +0x020  ctrl block (RDBX protocol)
 *   +0x050  alive counter
 *   +ring_off (resolve_addrs.py RING_OFF)  DMA ring (sdrd only; entry.c does not touch it)
 */
typedef unsigned int u32;
static inline void wr(u32 a, u32 v) { __asm__ volatile("memw(%0+#0) = %1" :: "r"(a), "r"(v) : "memory"); }
static inline u32 rd(u32 a) { u32 v; __asm__ volatile("%0 = memw(%1+#0)" : "=r"(v) : "r"(a) : "memory"); return v; }

/* ctrl-block constants (must match rf_sandbox_task.h and sdrd.cpp) */
#define CTRL_MAGIC      0x58424452u   /* 'RDBX' - SB_CTRL_MAGIC            */
#define CMD_CALL_FN     29u
#define BAD_ADDR        0xE0000001u   /* RF_SANDBOX_RESULT_BAD_ADDR         */

extern void qurt_mem_cache_cleaninvall(void);
extern int qurt_timer_sleep(unsigned long long us);
typedef u32 (*fn_t)(u32, u32, u32);

#define CTRL_OFF     0x20u /* ctrl block inside the region                        */
#define COUNTER_OFF  0x50u /* the alive counter (sdrd's thread_live polls it)    */
#define STACK_TOP    0x10000u /* the thread's own stack: the top of region+0x10000, growing down over
                               * 64 KiB of the region, below the DMA ring (ring_off) - not the block the stub
                               * took from the modem heap, which the stock modem reuses under it */

/* The poll loop sleeps between looks at the control block instead of spinning. A thread that never blocks keeps
 * the DSP awake (the rf_sandbox task slept on a timer), and the stock modem takes an exception within a minute when
 * the thread spins through ModemManager's start-up (reproduced; see README). Polls are 4 ms while commands
 * flow and 50 ms after IDLE_SLOW_POLLS polls without one: the first command after an idle second waits at most 50 ms. */
#define POLL_US_ACTIVE 4000ull
#define POLL_US_IDLE   50000ull
#define IDLE_SLOW_POLLS 250u

#ifndef SCRATCH
#error "build with -DSCRATCH=0x... (the dead-code scratch VA, cave+0x400) and -DSCRATCH_BYTES=0x..."
#endif
#ifndef SCRATCH_BYTES
#error "build with -DSCRATCH_BYTES=0x..."
#endif
#ifndef DISC_MAGIC64
#error "build with -DDISC_MAGIC64=0x...ull (the discovery magic, from the manifest)"
#endif
/* There is no MAP_VA: the region is mapped at VA == its physical base, which the AP derives from the device tree
 * (hotpatch-apply: the last 8 MiB of the mpss reservation) and publishes in the mailbox. Nothing board specific is
 * compiled into the thread: the same build runs on every phone that has that firmware. */
#ifndef MAP_BYTES
#error "build with -DMAP_BYTES=0x... (the mapping chunk size)"
#endif
#ifndef MAP_PA_WORD
#error "build with -DMAP_PA_WORD=0x... (IMEM mailbox holding the region PA)"
#endif
#ifndef IAT_QURT_MAPPING_CREATE
#error "build with -DIAT_QURT_MAPPING_CREATE=<slot> (IAT slot of qurt_mapping_create)"
#endif
#ifndef IAT_BASE
#define IAT_BASE 0x08600F54u
#endif
/* QURT_MEM_CACHE_WRITEBACK(7) was tested live and found broken for this use: AP writes beyond the
 * first 32 bytes of the mapped region never become visible to the DSP (and vice versa), even with
 * dccleaninva on the exact line or qurt_mem_cache_cleaninvall() - only words the DSP itself writes
 * on every loop iteration (the alive counter) stay coherent; a one-off write from either side is not
 * enough. QURT_MEM_CACHE_NONE_SHARED(6) - "normal uncached memory that can be shared with other
 * subsystems" per the QuRT SDK (qurt_types.h) - is the attribute meant for exactly this AP/DSP
 * shared-memory case; this ctrl block is small and polled, not hot enough to need caching anyway. */
#define QURT_CACHE_AP_SHARED 6
#define QURT_PERM_FULL       7

static inline void cleaninv(u32 a) { __asm__ volatile("dccleaninva(%0)" :: "r"(a) : "memory"); }
static inline void refresh(u32 a)  { cleaninv(a); cleaninv(a + 32); cleaninv(a + 64); }
static inline void publish(u32 a)  { refresh(a); }

static void worker_loop(u32 cb) __attribute__((noinline));
static void worker_loop(u32 cb)
{
    u32 last_seq = 0, loops = 0, idle = 0;

    refresh(cb);
    wr(cb,        CTRL_MAGIC);
    wr(cb + 4,    0);            /* seq  */
    wr(cb + 8,    0);            /* ack  */
    wr(cb + 0x18, 0);            /* status */
    wr(cb + 0x1C, 0);            /* result */
    publish(cb);

    for (;;) {
        /* The AP writes commands through /dev/mem (physical) and the program into the scratch: the control
         * block is uncached (the mapping), the program's lines may sit in the instruction cache from the
         * program before - so the cache is flushed when a command arrives, not on every poll: a cache-wide
         * flush every few milliseconds, for as long as the thread lives, is a cost the modem pays in its
         * normal operation for nothing. The alive counter is written after the command words are read: a
         * write between the invalidate and the reads would re-dirty the cache line that holds dw0/dw1, and
         * the reads would then see the stale cached line. */
        refresh(cb);
        if (rd(cb + 4) != last_seq) {
            idle = 0;
            last_seq = rd(cb + 4);
            qurt_mem_cache_cleaninvall();   /* the program the AP wrote must not be served from a stale line */
            wr(cb + 0x18, 0);    /* RF_SANDBOX_STATUS_IDLE  */
            wr(cb + 0x1C, 0);
            if (rd(cb + 0x0C) == CMD_CALL_FN) {
                u32 fn = rd(cb + 0x10);
                if (fn >= SCRATCH && fn < SCRATCH + SCRATCH_BYTES) {
                    u32 r = ((fn_t)fn)(rd(cb + 0x14), rd(cb + 0x28), rd(cb + 0x2C));
                    wr(cb + 0x1C, r);
                } else {
                    wr(cb + 0x1C, BAD_ADDR);
                }
            }
            wr(cb + 0x18, 1);    /* RF_SANDBOX_STATUS_DONE  */
            wr(cb + 8, last_seq);
            publish(cb);
        }
        /* the next iteration's refresh publishes it (one poll period late) */
        wr(cb + COUNTER_OFF - CTRL_OFF, ++loops);
        if (idle < IDLE_SLOW_POLLS)
            idle++;
        qurt_timer_sleep(idle < IDLE_SLOW_POLLS ? POLL_US_ACTIVE : POLL_US_IDLE);
    }
}

/* qurt_mapping_create(va, pa, size, cache, perm) through a function pointer. GCC 4.6 was seen to
 * drop the 5th argument (perm, r4) when calling through a plain typedef pointer, so the call is
 * written in asm with r0..r4 set explicitly (same as the map_iat.s test program, which works live). */
static inline int map_region(u32 fn, u32 va, u32 pa, u32 size)
{
    register u32 r0 __asm__("r0") = va;
    register u32 r1 __asm__("r1") = pa;
    register u32 r2 __asm__("r2") = size;
    register u32 r3 __asm__("r3") = QURT_CACHE_AP_SHARED;
    register u32 r4 __asm__("r4") = QURT_PERM_FULL;
    register u32 rf __asm__("r5") = fn;
    __asm__ volatile("callr r5"
                     : "+r"(r0)
                     : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(rf)
                     : "r6", "r7", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15",
                       "r28", "r31", "p0", "p1", "p2", "p3", "memory");
    return (int)r0;
}

__attribute__((section(".text.entry")))
void hotpatch_entry(void *arg)
{
    /* Map the DT-reserved region ourselves and keep the ctrl block there. The region PA comes from
     * the IMEM mailbox (the AP wrote it); qurt_mapping_create comes from its IAT slot. Both are read
     * through inline asm (constant IMEM addresses - build rule 2). The region VA (== region_pa) is
     * the mailbox's value, a run-time one, and the header stores below go through memw too (wr()). */
    u32 region_pa, mapfn;
    (void)arg;
    region_pa = rd(MAP_PA_WORD);
    if (region_pa == 0)
        return;                      /* the AP did not publish a region PA */
    mapfn = rd(IAT_BASE + 4 * IAT_QURT_MAPPING_CREATE);
    if (mapfn == 0)
        return;                      /* qurt_mapping_create not in the IAT */
    if (map_region(mapfn, region_pa, region_pa, MAP_BYTES) != 0)
        return;                      /* mapping failed: no header, AP reports not-running */

    /* discovery header at region_pa (VA == PA; the AP reads it through /dev/mem) */
    wr(region_pa + 0x00, (u32)((DISC_MAGIC64) & 0xffffffffu)); /* magic lo */
    wr(region_pa + 0x04, (u32)((DISC_MAGIC64) >> 32));         /* magic hi */
    wr(region_pa + 0x08, region_pa + CTRL_OFF);                /* &ctrl    */
    wr(region_pa + 0x0C, SCRATCH);                             /* &scratch */
    wr(region_pa + 0x10, 1);                                   /* version  */
    wr(region_pa + 0x14, 0);                                   /* pad      */
    cleaninv(region_pa);

    /* Continue on the thread's own stack in the region (the loop below never returns, so this frame is never
     * popped): the stack the stub asked the modem heap for served only to get here. Same pattern as sdr/dsp/mcdma.c. */
    {
        register u32 r0v __asm__("r0") = region_pa + CTRL_OFF;
        register u32 r3v __asm__("r3") = region_pa + STACK_TOP;
        __asm__ volatile("{ r29 = r3 }\n\t{ call %2 }"
                         : "+r"(r0v)
                         : "r"(r3v), "s"(worker_loop)
                         : "r16", "r17", "r18", "r19", "r20", "r21", "r22", "r23", "r24", "r25", "r26", "r27",
                           "r28", "r31", "p0", "p1", "p2", "p3", "memory");
    }
}
