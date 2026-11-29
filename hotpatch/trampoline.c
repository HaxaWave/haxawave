/*
 * trampoline.c - the second launcher of the worker thread: from the rf_sandbox task.
 *
 * Development only, for a firmware that has the rf_sandbox task (firmware/patches/0007).
 * `hotpatch-apply --via-sandbox` loads this code into the sandbox's scratch area and runs it with
 * the sandbox's CALL_FN command, so the worker thread starts WITHOUT the FTM hook and WITHOUT a
 * modem restart. The thread it starts is the one stub.c starts on the FTM path (entry.c): once it
 * runs, nothing differs between the two launchers.
 *
 *   hotpatch_trampoline(entry_va, qurt_thread_create, modem_mem_alloc)
 *
 * The three addresses arrive in r0..r2 from the command, so this code holds no address at all and
 * is position independent (build.py links it at two addresses and compares): it runs from wherever
 * the sandbox's scratch area is. Returns qurt_thread_create's result (0 = the thread was created),
 * or -1 when the stack allocation failed.
 *
 * The thread attributes are those of stub.c; keep the two in step. The firmware calls go through
 * registers in asm, like entry.c's map_region: GCC 4.6 was seen to mishandle calls through plain
 * function pointers.
 *
 * Instruction cache: the rf_sandbox task flushes it (qurt_mem_cache_cleaninvall) right before it
 * calls this code, which is after the AP wrote the entry into the dead-code cave - so the thread
 * starts with a clean cache for its own code as well.
 */
typedef unsigned int u32;
typedef unsigned short u16;
typedef unsigned char u8;

typedef struct { char name[16]; u8 tcb_partition, affinity;
                  u16 priority, asid, timetest_id;
                  u32 stack_size; void *stack_addr; } qta_t;

#define STACK_SIZE 0x1000u

/* modem_mem_alloc(size, align) */
static inline u32 call_alloc(u32 fn, u32 size, u32 align)
{
    register u32 r0 __asm__("r0") = size;
    register u32 r1 __asm__("r1") = align;
    register u32 rf __asm__("r5") = fn;
    __asm__ volatile("callr r5"
                     : "+r"(r0)
                     : "r"(r1), "r"(rf)
                     : "r2", "r3", "r4", "r6", "r7", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15",
                       "r28", "r31", "p0", "p1", "p2", "p3", "memory");
    return r0;
}

/* qurt_thread_create(&thread_id, &attr, entry, 0) */
static inline int call_create(u32 fn, u32 tid, u32 attr, u32 entry)
{
    register u32 r0 __asm__("r0") = tid;
    register u32 r1 __asm__("r1") = attr;
    register u32 r2 __asm__("r2") = entry;
    register u32 r3 __asm__("r3") = 0;
    register u32 rf __asm__("r5") = fn;
    __asm__ volatile("callr r5"
                     : "+r"(r0)
                     : "r"(r1), "r"(r2), "r"(r3), "r"(rf)
                     : "r6", "r7", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15",
                       "r28", "r31", "p0", "p1", "p2", "p3", "memory");
    return (int)r0;
}

__attribute__((section(".text.entry")))
int hotpatch_trampoline(u32 entry_va, u32 create_fn, u32 alloc_fn)
{
    qta_t a;
    u32  tid = 0, i;

    /* thread attributes: lowest priority, so nothing in the modem is starved (as stub.c) */
    for (i = 0; i < 16; i++) a.name[i] = (char)0;
    a.name[0] = 'f'; a.name[1] = 't'; a.name[2] = 'm'; a.name[3] = '_';
    a.name[4] = 't'; a.name[5] = 'h'; a.name[6] = 'r';
    a.tcb_partition = 0;     /* RAM                                   */
    a.affinity = 0xFF;       /* any hardware thread                   */
    a.priority = 254;        /* just above the idle thread            */
    a.asid = 0;
    a.timetest_id = (u16)0xFFFEu;
    a.stack_size = STACK_SIZE;
    a.stack_addr = (void *)call_alloc(alloc_fn, STACK_SIZE, 0);
    if (a.stack_addr == 0)
        return -1;
    return call_create(create_fn, (u32)&tid, (u32)&a, entry_va);
}
