# The receiver's tuning scripts

The command sequences that tune the receiver chip (WTR4905) of the phone, through CCS, the command sequencer of the modem DSP:
an *event* is a list of register writes to the RF chips (here over the chip's serial bus, RFFE) plus the delay before it is
sent. There are two: one for **band 3** (family `b3`, the oscillator at the receive frequency) and one for **band 20** (`b20`,
at three times the frequency).

They are **compiled into `sdrd`** as the tables of [`ccs_tune_tables.h`](ccs_tune_tables.h). `sdrd` composes the CCS events
from them (`build_replay()` in `sdrd.cpp`): the event header (id, one task, `COMMITTED`), the task (type `RFFE_WRITE_EXT`,
channel 4, trigger, number of transactions, priority, payload pointer) and the transaction words (address, mode, length, slave,
type), then writes the PLL words of the wanted frequency into the script.

Used for **free tuning**, the tuning to a frequency that is not the centre of an LTE channel (`README.md`, "Two kinds of
tuning"): the DSP program [`dsp/ccs_replay.s`](dsp/ccs_replay.s) sends the events one after another through the firmware's own
function `rflm_ccs_send_common_rf_event`. Which phone uses the scripts is a board setting (`FREE_ROUTES`, `PORTING.md`).

The numbers are the sequences that the stock firmware itself sends to the chip when it tunes to these bands, kept as they
are. They belong to their owners and are not covered by the license of this project (`README.md`, "License").

## Where they come from

They are a capture of one tuning of each band by the stock firmware, turned into tables. The field names below are those of the
modem's own headers, which are not part of this repository: `rflm/api/ccs/rflm_ccs_rf_event_intf.h` (the event header) and
`fw/api/rf/ccs_rf_intf.h` (a task, its types, and the transaction words of an extended RFFE write). A capture held, for each
family, seven events: the header and the payload of each, with the delay before it is sent.

## The event header (36 B): one event header and one task

A CCS event is `rflm_ccs_rf_event_header_task_type`: an event header and the tasks of the event. Here every event has exactly
one task (`num_tasks` = 1), so the header of 36 B is 20 B of event header and 16 B of one `ccs_rf_task_buf_item_t` (three
words of task parameters and a status word).

| offset | length | field | value |
|---|---|---|---|
| +0 | 4 | `event_id` | `0x06000006` (`RFLM_CCS_RF_EVENT_ID_BASE_IRAT` + 6) for `ev0`/`ev1`; 14 for `ev2`/`ev3`, 12 for `ev5`/`ev6`, 3 for `ev4` |
| +4 | 4 | `response_required`, `make_atomic`, `priority_if_atomic`, `num_tasks` (1 B each) | 0, 0, 0 or 8 or 116, 1 |
| +8 | 4 | `event_status` (`rflm_ccs_rf_event_status_type`) | 2, `COMMITTED`: the event is final and waits for the CCS to run it |
| +12 | 8 | `scratch_mem[2]` | 0, 0 |
| +20 | 12 | the task: `word0`, `word1`, `word2` | below |
| +32 | 4 | the task's status word | 0; the CCS writes the end time, the error and the state here |

The task's `word0` (`ccs_rf_task_t`): `trig_time` (22 b), `trig_type` (2 b), `channel` (4 b), `type` (4 b). Here `type` = 6,
`RFFE_WRITE_EXT`, and `channel` = 4. `ev0` and `ev1` have `trig_type` = 0 (`IMMEDIATE`) with `trig_time` = 0x200000; the
other five have 2 (`DYNAMIC`) and `trig_time` = 0.

The task's `word1`: `num_transactions` (8 b), `done_signal` (8 b), `int_enable` (1 b), `preempt_error` (1 b), 9 b unused,
`atomic` (1 b), `priority` (4 b). `num_transactions` is the `count` of the record (122, 46 or 1) and the four bytes read as
one word are `0x9000_007a` on `ev0`, for example: no done signal, no interrupt, not atomic, priority 9 (`ev4` also 9, the
other small events 0).

The task's `word2` is `transaction_ptr`: the address of the payload in the memory the CCS reads. `sdrd` sets it to the address it puts the payload at.

## The transactions

The payload is `count` **control words** of 4 B, then the data bytes the control words ask for, one after another. A control
word is `ccs_rf_transaction_rffe_ext_rw_t`:

| bits | field | in the capture |
|---|---|---|
| 0-15 | `addr`: RFFE address | the chip's register or script memory |
| 16-17 | `mode`: 2 = write, 3 = read | 2 everywhere: this script only writes |
| 18-19 | `num_data`: number of data bytes minus one | 0, 1 or 3: one, two or four bytes |
| 20-23 | `slave_id` | 2 (the chip's script memory), 1 (`ev0`, `ev1` once each, and `ev4`) |
| 24 | `half_rate` | 0 |
| 25 | `rd_delay` | 0 |
| 26-27 | `type`: 0 `REG0`, 1 `REG`, 2 `EXT`, 3 `EXT_LONG` | mostly 3 |
| 28-31 | must be 0 | 0 |

So `ev0` is 122 writes: 121 to slave 2 and one to slave 1; by type 116 `EXT_LONG` (four bytes), 4 `EXT` and 2 `REG`
(fewer bytes). Most of them fill the chip's script memory from `0x0400` up; a few write low registers (`0x0005` = `0x29`,
`0x0008` = `0x77`, `0x0056`, `0x005a`, `0x0066`), and the last one writes `0xb0` to `0x0400` of slave 1. The two families have
the same addresses and types, and differ only in some of the data bytes.

## The seven events of a family

| event | in the capture | transactions | data | delay before it | what it is |
|---|---|---|---|---|---|
| `ev0` | 988 B (36 + 952) | 122 (488 B) | 464 B | 0 | the main block: mostly four-byte writes into the chip's script memory from `0x0400` up, a few to low registers, one to slave 1; **holds the PLL packet** (below) |
| `ev1` | 396 B (36 + 360) | 46 (184 B) | 176 B | 14574 (`b3`), 19907 (`b20`) | the second block of writes, addresses `0x0062`-`0x0712` |
| `ev2` | 41 B (36 + 5) | 1 | 1 B | 94848 (`b3`), 91377 (`b20`) | slave 2, `REG`, address `0x0005`, value `0x02` |
| `ev3` | 41 B | 1 | 1 B | 0 | slave 2, `REG`, address `0x0008`, value `0x02` |
| `ev4` | 41 B | 1 | 1 B | 0 | slave 1, `EXT_LONG`, address `0x0400`, value `0x01` |
| `ev5` | 41 B | 1 | 1 B | 29312 (`b3`), 28671 (`b20`) | slave 2, `REG`, address `0x0005`, value `0x00` |
| `ev6` | 41 B | 1 | 1 B | 0 | slave 2, `REG`, address `0x0008`, value `0x00` |

Per family 1589 B, so 2 x 1589 B = 3178 B of event data. The five small events write one register each: `0x02` then `0x00`
to `0x0005` and to `0x0008`, and `0x01` to `0x0400` of slave 1. What those registers do is the chip driver's business, not
part of the headers (the same holds for every address in the two big blocks: they are the chip's registers and script
memory).

## The PLL packet

The frequency enters the script in one place: the 11-byte packet `01 32 03 <frac> 01 30 02 <int>` (write three bytes to
register `0x0132`, the fractional part, then two bytes to `0x0130`, the integer part). It sits in `ev0` at payload offset
812, that is at script address `0x0544`, and `sdrd` writes the words of the wanted frequency there (`pll_words()`: the
firmware's own routine when the image has it, a formula otherwise, compared once).

The values in the capture belonged to the channel the script was taken from: `b3` had `f2 aa ab` / `00 60`, which is a
receiver frequency near 1880 MHz, and `b20` `f8 00 00` / `00 7a`, near 806 MHz with the oscillator at three times the
frequency.

## What differs between the bands, and what the code does

* `b3` and `b20` have the same layout, the same ids and priorities, and the same `ev2`-`ev6`. They differ in 99 bytes of the
  payload of `ev0`, in 87 bytes of `ev1`, in the PLL words, and in the delays above.
* `build_replay()` composes every event from the tables: the header (with the id, one task, `COMMITTED`), the task (with the
  number of transactions, the priority, the pointer) and the payload (the control words, then the data). The three words
  `sdrd` overwrites - the event status, the task's `transaction_ptr` and the task's status - are written by the code from the
  start.
* For the frequencies above 2230 MHz `sdrd` also patches the input-stage values of the band 1 table into the script's packets
  in the chip's script memory (it finds the packet `[reg_hi reg_lo n ...]` of each register, `BLOCK_B1` in `sdrd.cpp`).
* In the memory that `sdrd` hands to the DSP, the events are laid out in a 4096-byte image at `0x2F0000` of the stream block: a
  table of 16 B per event `{event address, 0x7f8, delay, 0}` first, then every header and payload, each starting on 16 bytes.

## Not established

The ids 14, 12 and 3 of the small events are below the technology bases of the CCS API (`0x01000000` and up) and below the RF
command range (`0x80000000` and up), so the header alone does not say who makes them. The registers of the chip have no names
in these sources either.
