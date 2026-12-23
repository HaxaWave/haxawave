# Nura for the Wileyfox Swift (Longcheer L8150) - SDR setup

The Wileyfox runs the same Nura card as every other phone of this repository (`../card/`): the card boots through the
lk2nd that is already in the phone's `boot` partition, and **nothing is written to the phone's own memory**. Its own Nura in
the internal memory stays as it is; without the card the phone starts it as before.

What this board needs:

- **modem (`mpss`) region 80 -> 88 -> 96 MiB (`0x8e800000`, size `0x6000000`)**
  - Where: `kernel/patches/0201-*.patch` and `0202-*.patch` (DTS), applied by `../kernel/build_kernel.sh`
  - Purpose: room for custom modem firmware images (88 MiB), and the 8 MiB above them
    (`0x94000000`..`0x94800000`) for the SDR's DSP worker thread (haxawave `hotpatch/`): its control block and DMA ring live
    there, mapped by the DSP itself, so the kernel must not use them. Neither the stock image (ends at `0x93800000`) nor a custom
    one reaches that window.
- **the rest is common**: `/dev/mem` (patch `0001`), the DIAG port (`0002`), the board profile
  `../rootfs/usr/share/qcom-sdr/boards/longcheer,l8150.conf` (it holds the board's host name and the settings of the card too).
- **the modem's EFS**: the first time the card runs in this phone, `nura-efs` copies the phone's own partitions `modemst1`, `modemst2`,
  `fsc`, `fsg` to the card (read only, twice, the copies must agree), into a directory of this phone (`../card/README.md`, "The modem's EFS").
  The card's rmtfs works on those copies as files, so it never writes to the eMMC. Note that the Nura in the internal memory works on the
  partitions themselves: changes made by one are not seen by the other.
- **not in the device tree of the card**: the camera of the Wileyfox (its sensor, regulators and `camss` ports), which was
  added to the device tree of the internal Nura for other work. HaxaWave does not need it.

## The RF card

**`china_v2`** (card 151, transceiver WTR4905), a variant of the `china` card family.

* The firmware's card lists a QFE3320 front-end module that this board does not carry; QFE2101 and QFE2340 are on it.
  `firmware/patches/` matches the card of a custom firmware to the real hardware.
* Band 8 (925-960 MHz) needs GPIO 79, 84 and 85 high (`PATH_PINS=1` in the board profile).
* The receiver's own tuning scripts work from 740 to 2700 MHz (`FREE_ROUTES=1`).

## Requirements

To try the card without installing anything, see `../card/README.md` ("Try the card in a few minutes": lk2nd is started from RAM; tested on this phone with its stock fastboot).

A phone with lk2nd (`https://github.com/msm8916-mainline/lk2nd`, release 23.1 or newer) in `boot`: it scans the partitions of
both the card and the internal memory for an `extlinux.conf` and starts the first one it finds, **the card first** (the order
follows from its source; check on the phone: put the card in, start, and look at the host name). A computer with `docker`,
`curl`, `python3`, `e2fsprogs` and a card reader. Abbreviations are explained in the [glossary](../../README.md#glossary).

## Installation

```
bash ../kernel/build_kernel.sh KBUILD
bash ../card/fetch_base.sh nura_base.img
bash ../../firmware/build.sh SDRW && bash ../../sdr/build.sh SDRW
bash ../card/build_card.sh nura_base.img KBUILD/out card.img --sdr SDRW/sdr
bash ../card/write_sd.sh card.img /dev/<card> <sectors>          # the owner's consent
```

Put the card in the phone and switch it on. The first boot takes several minutes. The login is user `user`, password `147147`
(also used by `sudo`); the USB network is `172.16.42.1` (the default of every tool here; each phone has its own address, the LG Leon's is `172.16.43.1`). The sample stream is on the card and starts by itself (`sdr-sdrd`, with the hotpatch of
this phone's modem); on the PC `../../sdr/start.sh` waits for it and checks that the SoapySDR driver sees the phone. The root partition
grows to the whole card at the first boot.
On the phone: `scp check_devmem.py user@172.16.42.1:/tmp/; ssh -t user@172.16.42.1 'sudo python3 /tmp/check_devmem.py'`
verifies `/dev/mem` and the device tree.

## Notes

- Updating the kernel package with `apk` writes `/boot/vmlinuz` and the device trees of the image, not those of the card's
  own kernel (`vmlinuz-<release>`); the boot menu still starts ours.
