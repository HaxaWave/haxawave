# Nura: what every phone needs

HaxaWave runs on Nura (postmarketOS) with a few changes to the kernel and one configuration package. The parts that are
the same for every board are here; what differs lives in the per-board directories (`nura/<board>/`), and `PORTING.md`
says which is which.

**One card for every phone:** `card/` makes an SD card that starts in every phone of this repository, from one kernel build
(`kernel/`) and one root file system; the board is recognised at boot from the device tree. The phone's own memory is not
written.

## 1. The kernel (`kernel/`)

One build of the kernel, all its modules and the device tree of every board (gcc, no CFI, no BTF); see `kernel/README.md`.

| change | why | where |
|---|---|---|
| `CONFIG_STRICT_DEVMEM=n` + patch `0001` | `/dev/mem` must read **and write** any physical range: the modem's `no-map` memory (the DSP worker thread, the sample ring) | `kernel/patches/0001-*.patch` |
| patch `0002` | the modem DIAG channel as `/dev/wwan0qcdm0`; the factory test mode is driven through it | `kernel/patches/0002-*.patch` |
| patch `0003` | the display's VBIF QoS (inert without a `vbif_phys` region in the device tree) | `kernel/patches/0003-*.patch` |
| `mpss` reservation >= 96 MiB, `no-map` | 88 MiB for a custom modem image + the 8 MiB window of the DSP worker thread above it | the board's own DTS patch, in `nura/<board>/kernel/patches/` |

Check on the phone, as root: `check_devmem.py` (the kernel settings, the size of the `mpss` reservation from the device tree,
and a read through both `mmap` and `pread`). `hotpatch-apply --probe` derives the thread's window from the same reservation
and refuses a window outside it.

## 2. The configuration (`rootfs/`, applied by `install_config.sh` or baked into the card)

- `qcom-sdr-switch-fw`: which firmware the modem starts from, the stock one of the modem partition or a custom image in
  `/var/lib/qcom-sdr/modem` (see `firmware/`): `custom` / `stock` restart the running modem with it, `boot` puts the image in place
  before the modem starts, `use stock|custom` names the firmware the sample service works with (`/etc/qcom-sdr/sdrd.conf`).
  The phone stays on the stock firmware until asked.
- **Board profiles** `/usr/share/qcom-sdr/boards/<DT compatible>.conf`: what differs per board and cannot be derived
  (`PATH_PINS`, `FREE_ROUTES`, `BANDS_ON/OFF`, `PATH_B<n>`). `sdrd.conf` overrides a profile key by key; without a profile the
  safe defaults apply. `PORTING.md` lists every key.
- The blacklist of the unstable mainline audio modules: installed **disabled** (sound works), by `install_config.sh` and on a card.
  `nura-audio off` blacklists them (a faster start while developing), `nura-audio on` undoes it, `nura-audio status` shows which.
- `qcom-sdr-modem-fw.service` (installed, not enabled): the custom image at every boot (`qcom-sdr-switch-fw boot`).

```sh
bash nura/install_config.sh user@172.16.42.1   # a Nura installed in the phone's memory (not started from a card); idempotent
```

## 3. The card (`card/`)

`card/README.md`: building it, what it holds, how the board is chosen, the way back.

## 4. Per board

- **Wileyfox Swift**: `nura/wileyfox-swift/` - the device tree patches and what the board needs.
- **LG Leon (c50)**: `nura/lg-leon/` - the whole path from the stock Android to the card in the phone, the device tree patches.
