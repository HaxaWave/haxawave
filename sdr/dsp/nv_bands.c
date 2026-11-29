/* SPDX-FileCopyrightText: 2026 Piotr Krysik */
/* SPDX-License-Identifier: GPL-3.0-only */
/* DSP program: calls the firmware's per-band table builder with a band mask.
 * fn(addr) -- addr is the DSP virtual address of {u64 band mask (bit n-1 = band n); u64 extension}.
 * Returns the builder's result.
 *
 * Calls the firmware through the IAT (hotpatch/IAT_DESIGN.md) instead of a build-time
 * --defsym address, so this program is firmware-build-agnostic: IAT_BASE and
 * IAT_RFLTE_NV_SET_CARD_DEFAULTS are normally supplied by build_blobs.py via -D; the
 * #ifndef fallbacks below are only for standalone compilation. */
typedef unsigned u32;

#ifndef IAT_BASE
#define IAT_BASE 0x08600F54u
#endif
#ifndef IAT_RFLTE_NV_SET_CARD_DEFAULTS
#define IAT_RFLTE_NV_SET_CARD_DEFAULTS 2u /* IAT slot 2 */
#endif

static inline u32 iat_call_rflte_nv_set_card_defaults(void* mask)
{
    typedef u32 (*fn_t)(void*);
    u32 slot_addr = IAT_BASE + 4 * IAT_RFLTE_NV_SET_CARD_DEFAULTS;
    u32 fn_va;
    __asm__ volatile("%0 = memw(%1+#0)" : "=r"(fn_va) : "r"(slot_addr) : "memory");
    return ((fn_t)fn_va)(mask);
}

__attribute__((section(".text.entry"))) u32 fn(u32 a, u32 b, u32 c)
{
    (void)b;
    (void)c;
    return iat_call_rflte_nv_set_card_defaults((void*)a);
}
