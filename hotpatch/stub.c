/*
 * ftm_thread_stub.c - the FTM command handler body that starts the worker thread.
 *
 * It replaces the body of a rarely used FTM command handler (FTM command 165,
 * FTM_GET_UNIFIED_ENH_THERM, dispatched from ftm_common_dispatch). The calling
 * convention (verified against the dispatcher's own call site): the 16-byte
 * result struct is returned through memory - r0 points at the caller's result
 * slot, r1 is the request packet. The stub starts the thread and returns
 * NO_RSP ({cmd=1, 0, 0, 0} - proven safe: the dispatcher drops the packet and
 * the AP client sees no reply for this one command).
 *
 * NEVER call ftm_common_malloc_rsp_pkt from here: building a real response
 * packet this way crashes the modem with a CCS fatal error (verified live,
 * see the README). Confirm the spawn through the thread's discovery header,
 * which hotpatch-apply reads at the region PA (entry.c writes it).
 *
 * THREAD_ENTRY_VA (the address the thread starts executing at) is passed with
 * -D by build.py from the linked entry's address; every firmware function
 * (qurt_thread_create, modem_mem_alloc, qurt_mem_cache_cleaninvall) is
 * resolved with --defsym at link time. The stub only starts the thread: the
 * thread maps its own region and writes the discovery header (entry.c). The
 * save/restore helpers come from libgcc, not from the firmware (they do not
 * resolve by signature on the stock image).
 *
 * This is the launcher that needs the modem restart (the handler body must not
 * have been executed in the current boot: stale I-cache). trampoline.c is the
 * other launcher, for firmware with the rf_sandbox task; the thread attributes
 * below must stay the same in both.
 */
typedef unsigned int u32;
typedef unsigned short u16;
typedef unsigned char u8;

typedef struct { u32 cmd; u32 pkt_len; void *pkt_payload; u32 delete_payload; } ftm_rsp_pkt_type;
typedef struct { char name[16]; u8 tcb_partition, affinity;
                  u16 priority, asid, timetest_id;
                  u32 stack_size; void *stack_addr; } qta_t;

extern void *modem_mem_alloc(u32 size, u32 align);
extern int qurt_thread_create(unsigned *thread_id, qta_t *attr,
                              void (*entry)(void *), void *arg);
extern void qurt_mem_cache_cleaninvall(void);

#ifndef THREAD_ENTRY_VA
#error "build with -DTHREAD_ENTRY_VA=0x... (the linked entry point's address)"
#endif
#define STACK_SIZE 0x1000u

__attribute__((section(".text.entry")))
ftm_rsp_pkt_type ftm_thread_stub(void *ftm_req_data)
{
    ftm_rsp_pkt_type rsp;
    qta_t a;
    u32 tid = 0, i;
    (void)ftm_req_data;

    /* thread attributes: lowest priority, so nothing in the modem is starved */
    for (i = 0; i < 16; i++) a.name[i] = (char)0;
    a.name[0] = 'f'; a.name[1] = 't'; a.name[2] = 'm'; a.name[3] = '_';
    a.name[4] = 't'; a.name[5] = 'h'; a.name[6] = 'r';
    a.tcb_partition = 0;     /* RAM                                   */
    a.affinity = 0xFF;       /* any hardware thread                   */
    a.priority = 254;        /* just above the idle thread            */
    a.asid = 0;
    a.timetest_id = (u16)0xFFFEu;
    a.stack_size = STACK_SIZE;
    a.stack_addr = modem_mem_alloc(STACK_SIZE, 0);
    if (a.stack_addr != 0) {
        /* The AP wrote the thread's code into the image (entry.c at the cave) before this ran, through /dev/mem:
         * a line of it that the DSP fetched before must not be served from the instruction cache when the
         * thread starts. The flush is what makes a launch without a modem restart possible (hotpatch-apply
         * --no-restart); with a restart it is redundant. */
        qurt_mem_cache_cleaninvall();
        /* the thread takes no argument: it maps its own region (entry.c) */
        qurt_thread_create(&tid, &a, (void (*)(void *))THREAD_ENTRY_VA, (void *)0);
    }
    /* FTM_RSP_NO_RSP: no reply for this command; the AP confirms the spawn by finding the
     * discovery header the thread writes and talking to the ctrl block instead            */
    rsp.cmd = 1;
    rsp.pkt_len = 0;
    rsp.pkt_payload = 0;
    rsp.delete_payload = 0;
    return rsp;
}
