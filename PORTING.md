# Porting HaxaWave to another phone

The aim: **one code base, one configuration format, for every MSM8916 phone.** Whatever can be derived from the device is derived
at run time; whatever cannot is declared in ONE known place, with the way to obtain it. This file is that register. If you port to a
new phone and find a difference that is not listed here, add it here.

Tested phones: **Wileyfox Swift** (Longcheer L8150, DT `longcheer,l8150`) and **LG Leon LTE** (LG-H340n, c50, DT `lg,c50`).

## 0. Start here: `hotpatch-apply --probe`

On the phone, as root, with the modem running:

```
sudo hotpatch-apply --probe
```

Read-only. It prints what it derived by itself (the modem's remoteproc, the thread's window), what is installed (firmware manifests,
board profile), and ends with `verdict: READY` or a list of `TODO:` lines, each with the way to fix it.

## 1. Three layers

| layer | what | where it lives | same on every phone? |
|---|---|---|---|
| **common** | kernel patches 0001 (`/dev/mem`) and 0002 (DIAG port), `hotpatch-apply`, the worker thread (`hotpatch/entry.c`), the DSP programs (`sdr/dsp`), `sdrd`, the SoapySDR driver, Phosphor, the start scripts | this repository | **yes, bit for bit** |
| **per firmware image** | where the functions the thread needs sit in the modem image, the dead-code cave, the IAT | a manifest directory `/usr/lib/hotpatch/<name>/`, one per image, chosen automatically by looking at the firmware in memory (fingerprint) | same for every phone that runs the same image |
| **per board** | the memory map (device tree), the RF front end wiring, the RF card / EFS data | a kernel patch (DT), a board profile `/usr/share/qcom-sdr/boards/<DT compatible>.conf`, the phone's own EFS | no - declared per board |

## 2. The register: everything that differs, and how to get it

| item | layer | how it is obtained | automated? | Wileyfox Swift | LG-H340n |
|---|---|---|---|---|---|
| modem remoteproc | derived | `hotpatch-apply` finds `4080000.remoteproc` by name (the index of `remoteprocN` changes between boots; on the LG the Wi-Fi processor was `remoteproc0` in some boots) | yes | remoteproc0/1 | remoteproc0/1 |
| **thread window** (stack, control block, DMA ring) | derived | the last 8 MiB of the `mpss` reservation of the device tree: `mpss base + size - 8 MiB`; handed to the thread through an IMEM mailbox, mapped at VA == PA. **Not in the manifest.** `hotpatch-apply` refuses a window that is not inside a `no-map` reserved-memory node | yes | `0x94000000` | `0x8c000000` |
| `mpss` reservation in the DT (>= 96 MiB, `no-map`) | board | kernel patch of the board's DTS: `nura/wileyfox-swift/kernel/patches/0202` (Wileyfox), `nura/lg-leon/kernel/patches/0101` (LG). Default of mainline is `mpss@86800000`; the Wileyfox is an exception (its signed WCNSS firmware is not relocatable and sits at `0x8b600000`, so the DTS moves `mpss` to `0x8e800000`) | per board, small patch | base `0x8e800000` | base `0x86800000` |
| firmware image fingerprint | firmware | printed by `build-manifest.sh` / shown by `--probe` | yes | `ad752b85c6a83edc` | `7d031ee9852dd0e3` (V10b) |
| function addresses (`qurt_thread_create`, `modem_mem_alloc`, `qurt_mapping_create`, DMA queue, ...) | firmware | `hotpatch/resolve_addrs.py`: byte signatures of a reference build with symbols; a few by hand (`--set NAME=0x...`, found in Ghidra) | mostly | all by signature | `modem_mem_alloc/free`, the FTM 165 handler by hand; IAT slot 3 (`calc_pll_programming`) unresolved - `sdrd` falls back to its own formula |
| the cave (dead code that holds the thread) | firmware | static analysis of the image, then `hotpatch/cave/verify_cave.py` (no references into it from outside). **Never a TCM address**: the DSP fetches code from TCM, a write by `/dev/mem` lands in DDR | semi (candidates + verifier, a human decides) | `0xC10BCBD8` (`rmnet_sm_init`) | `0xc11c73a0` (factory self-test FFT handlers) |
| manifest | firmware | `hotpatch/build-manifest.sh --split <PIL dir of the image> --ref <elf with symbols> --set ftm_common_get_aclr=<cave> --out <dir>` | yes, given the cave | `stock_wileyfox` | `stock_lg` |
| **`PATH_PINS`** (GPIO 79/84/85 high for band 8) | board | profile key. Measured on the Wileyfox (the card's `RF_PATH_SEL_*`); unknown elsewhere, so the default is **off**. To find out on a new board: stream a known carrier (e.g. a GSM-900 one at ~935.6 MHz) with the key on and off | no (a measurement) | `1` | `0` (band 8 works without) |
| **`FREE_ROUTES`** (the receiver's own tuning scripts, `ccs_replay`; the free rows of `ROUTES` in `sdrd.cpp`) | board | profile key. Calibrated on the Wileyfox's RF card; default **off** (hardware band grid only). To find out: `TUNE` a frequency inside a band and one outside every band, with the key on | no (a test) | `1` | `0` until tried (see below) |
| **`BANDS_OFF`** (LTE bands this board's RF card cannot tune) | board | profile key, comma separated (`BANDS_OFF=27`). A channel of an untunable band is accepted by the test mode, which then never answers (`ns501: no response`) and refuses everything after (`ns500/501/504 status=2`) **until the phone is rebooted**. Such a band is dropped from the routes and from the `BANDS` reply. To find out on a new board: `TUNE` + one `START` per band (check STATUS before; reboot after a failure) - the SDK data of the card (`*_lte_config_ag.cpp`) is a hint, not proof (the card 153 data lacks B3 and B20, yet B3 works) | no (a test per band) | none | `27` (868 MHz; served by band 26: works, 7.681 MS/s) |
| **`BANDS_ON`** (LTE bands this board uses) | board | profile key, comma separated. Taken from the RF card in the phone's **own** firmware (the card id is NV 1878; the phone's README lists its bands). A band the card lacks must never be tuned (see `BANDS_OFF`). Bands marked `ext` in `sdrd.cpp` (10, 12, 25, 30: the card has them, nobody had tried them) are offered only when listed here. The `nv_bands` mask is built from the allowed bands only. **Find out per band with one `TUNE` + one `START`**; on a new board a band whose mask bit resets the phone has to be found by adding bands one per boot | no (a test per band; the card gives the candidates) | none (all non-ext bands) | `1,2,3,4,5,7,8,12,17,20,25,26,28,30` (10: a mask with band 10 reset the whole phone) |
| **`PATH_B<n>`** (receive path pins of band n) | board | profile key `PATH_B26=74:1,75:1`: GRFC lines (`RF_PATH_SEL_xx`, only GPIO 74-80, 83-86, 88-94) that the card does not set for band n. The card's own states are in the firmware's card table; sdrd's `PINS` command reads the live levels (read-only), `PATH <gpio>:<0\|1>,...` forces them for every band, `PATH OFF` undoes. Measured on the LG: the card's states appear on the pins for B1 B2 B4 B5 B7 B8 B17 B20 B28; the pins change the level by up to 15 dB (B5 at 883 MHz: code `10` = -15 dB) | no (a card reading + a measurement) | none (`PATH_PINS` does band 8 there) | none needed |
| RF card + EFS (NV) data | board / hardware | lives in the phone's **own** modem EFS (`/var/lib/rmtfs`) and in the firmware's card tables. **Never mix EFS or firmware between phones**: the Wileyfox's firmware with the Wileyfox's EFS on the LG could not enter the test mode (`ns500` refused) and `rfm_init` failed | not portable | RF card 151 (`wtr4905 china_v2`) | RF card 153 (`wtr4905 na2_v2`) |
| which firmware runs | policy | `FIRMWARE=stock` in `/etc/qcom-sdr/sdrd.conf`: the phone's own factory image + hotpatch (RF works natively). A custom image needs the RF card data of the board (the SDK's card 153 does not describe the LG board: 3 PAs missing) | - | stock | stock |
| audio modules blacklist | board / kernel | `/etc/modprobe.d/blacklist-audio-unstable.conf`, installed disabled; `nura-audio off` enables it: a faster start while developing, and no oops in the audio/SMD teardown of a modem restart (seen once on the Wileyfox) | file shipped | optional | optional |
| `IDLE_ONLINE`, `FIRMWARE` | policy | `/etc/qcom-sdr/sdrd.conf` | - | any | `0`, `stock` |

How the board profile works: `sdrd` reads the DT `compatible` (`/proc/device-tree/compatible`), takes the first entry that has a file in
`/usr/share/qcom-sdr/boards/` (`lg,c50.conf`, `longcheer,l8150.conf`), and `sdrd.conf` overrides it key by key. Without a profile the
**safe** defaults apply (no GPIO, no free tuning). `sdrd` logs the profile it used at start.

## 3. Open items (so that the two phones need no difference at all)

* `FREE_ROUTES` on the LG: free tuning was never tried after the thread-window fix (until then the thread lived in ordinary RAM, which
  explains the firmware assertions seen with it). Try a free-tuning `TUNE` on the LG; if it works, set `FREE_ROUTES=1` in `lg,c50.conf`
  and the last functional difference between the phones is gone.
* `BANDS_ON` on the LG: B12, B25, B30 work (B12: a carrier at 729.6 MHz, SNR 25 dB). B10 is not usable (its mask bit reset the phone). B40 and B41 (TDD) were not tried: no gain/filter tables for TDD and the test mode may not take them. Band 26 hears ~30 dB less than band 5 on the LG (same gain table, pins make no difference), so 866-872 MHz is routed through band 5.
* `BANDS_OFF` on the LG: only band 27 is known to wedge; bands 1, 2, 4, 5, 7, 17, 20, 26 (works at 868 MHz), 28 were not each tried with a `START`. A phone-by-phone probe
  costs one reboot per failing band. The Wileyfox has band 27 working, so its profile has no `BANDS_OFF`.
* `PATH_PINS` on the LG: off, and band 8 works. If it keeps working with the pins on as well, the profiles can be merged; otherwise the
  pins belong to the Wileyfox's board only.
* IAT slot 3 (`calc_pll_programming`) on the LG: two indistinguishable copies in the image; `sdrd` has a fallback.
* The window is derived from the DT, but the **DT patch** (96 MiB `mpss`) is still one small patch per board.

## 4. Checklist for a new phone

1. Kernel: the common patches 0001, 0002 + a DTS patch that enables the modem and reserves `mpss` >= 96 MiB `no-map`
   (copy `0101` as a template; a board whose device tree needs more, like the LG Leon, adds a second patch, `0102`). Check on the phone: `grep -i reserved /proc/iomem`.
2. Keep the phone's **own** EFS and use its **own** factory firmware (`FIRMWARE=stock`).
3. `sudo hotpatch-apply --probe` -> fix each `TODO`.
4. No manifest for the firmware yet: `hotpatch/build-manifest.sh` (needs the Hexagon tools and a reference build with symbols; see
   `hotpatch/README.md`); find a cave and verify it with `hotpatch/cave/verify_cave.py`.
5. `sudo hotpatch-apply` (restarts the modem), then `systemctl start sdr-sdrd`, one `TUNE` and one `START` (`sdr/README.md`).
6. Good signs: `CALL_FN round trip OK`, no `no acknowledgement` in the `sdrd` log, `measured sample rate` within 0.1% of the
   programmed one, no process of the phone crashing while it streams.
7. Add `/usr/share/qcom-sdr/boards/<compatible>.conf` (copy one, decide `PATH_PINS` / `FREE_ROUTES` by the tests above) and a row in the
   register in section 2.

## 5. Lessons (each was a real failure)

* A physical address in a manifest is board data. A Wileyfox constant (`0x94000000`) used on the LG pointed into ordinary RAM: the kernel
  and the DMA overwrote each other (random crashes, lost acknowledgements, corrupted pages, hangs). Hence: derived from the DT and checked.
* Indices are not identifiers: `remoteproc0` was the modem on one boot and the Wi-Fi processor on the next. Find things by name.
* Measured-on-one-board settings (GPIO, tuning scripts) default to **off** on every other board.

## 6. Tests

* `python3 hotpatch/test_hotpatch_apply.py <manifest dir>` - `hotpatch-apply` against a simulated modem and device tree (window derivation for both boards, refusal of a window outside a reservation, old and new manifests, `--probe`).
* `g++ -std=c++11 -w -fno-exceptions -fno-rtti sdr/tests/test_board_profile.cpp -o /tmp/t && /tmp/t` - board profiles and their effect on the routes.
* `g++ -std=c++11 -w -pthread -fno-exceptions -fno-rtti sdr/tests/routing_test.cpp -o /tmp/t && /tmp/t` - the routes of a board with free tuning (the Wileyfox).
