/* SPDX-FileCopyrightText: 2026 Piotr Krysik */
/* SPDX-License-Identifier: GPL-3.0-only */
/* DSP program: r0 = modem_mem_alloc(r0 bytes, 0); returns the DSP virtual address or 0 */
/* Firmware call goes through the Import Address Table, not a linked address (hotpatch/IAT_DESIGN.md): the AP stores
   the modem_mem_alloc VA of the firmware it is running in IAT slot IAT_MODEM_MEM_ALLOC. build_blobs.py defines
   IAT_BASE and the slot numbers (hexagon-as --defsym). */
.globl fn
fn:
  { allocframe(#0) }
  { r1 = #0 }
  { r28 = ##(IAT_BASE + 4*IAT_MODEM_MEM_ALLOC) }
  { r28 = memw(r28 + #0) }
  { callr r28 }
  { dealloc_return }
