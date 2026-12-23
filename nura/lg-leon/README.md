# HaxaWave on the LG Leon LTE (LG‑H340n, `c50`, MSM8916) — from the stock Android to a working SDR

This directory is everything needed to take an **LG‑H340n with its stock Android 5.0.1 (V10b)** to the state in which its modem is
a receive‑only SDR that any SoapySDR program can use: a patched `aboot`, `lk2nd` on the phone, postmarketOS ("Nura") on an
SD card with a kernel and a device tree that HaxaWave needs, then HaxaWave itself. The Android on the phone's flash stays; the
phone boots Nura from the card only while a flag is set in `misc`.

**Status.** The whole path was done once, end to end. Other units, other firmware builds and other
variants (H340/H342/H343/H345, Android 6 `H340n20c`) are **untested** — see "Gates".

## Rules (do not skip)

1. **No write to the phone's memory (eMMC) without the owner's explicit consent for that write.** Reads are free. The SD card is the only place to experiment.
2. Write **only** with `partitions.py <name> --restore <file>` (LGLAF), which reads the GPT from the phone and finds the partition **by name**.
   No home‑made offsets: such a script destroyed a phone. After every write: `android/verify_partitions.py`, then reboot.
3. Take the modem EFS off the phone first (`android/dump_modem_efs.sh`). The modem calibration (`modemst1/2`, `fsg`, `fsc`) is **unique to the unit**: keep it, never publish it.
4. This model has **no EDL (9008)**: a bad `aboot` is a dead phone. `recovery`, `misc` and `boot` can be restored from Download Mode.
5. Do not commit or publish: dumps of the phone, the EFS, serial numbers, IMEI, passwords (they were removed from the documents here).

## What gets written to the phone

| step | writes | how often |
|---|---|---|
| `aboot` ← patched | `aboot` (2 MiB) | once |
| `recovery` ← lk2nd 23.1, `misc` ← "boot‑recovery" flag (first 2048 B) | `recovery` (24 MiB), `misc` (2048 B) | once; each boot of Android restores its own `recovery`, so step 7 (`android/back_to_nura.sh`) is repeated before Nura |
| everything else (kernel, device tree, modem EFS, HaxaWave) | **the SD card only** | — |

## Gates: does this apply to your phone?

| condition | how to check | if not |
|---|---|---|
| LG‑H340n (`ro.product.device=c50n`) | `android/readonly_props.sh` | another model → the aboot recipe must be analysed again |
| **Android 5.0.1, `H34010b` / V10b** | `ro.lge.swversion`, kernel `3.10.49-g9dda315` | **Android 6 (`H340n20c`) has a different aboot** (4 ELF segments, `lge_boot_verifier`): this recipe does not work |
| `qfusing=0 qfusing_verification=0 sec_read=0 hwstatus=1d` | `android/readonly_props.sh` | anything else → stop |
| 40 partitions as in the KDZ's GPT | `partitions.py --list` | a difference → stop |
| RF card 153 in the modem's NV 1878 | `readonly_props.sh` / the modem's EFS | a different card: its bands and pins differ, see "The RF card" below |

Needs: a Linux computer with `adb`, `fastboot`, `python3`, `e2fsprogs`, `docker`; the LGLAF project (`partitions.py`, a venv with its
requirements; https://github.com/Lekensteyn/lglaf) in `$LG_DIR/lglaf` and `$LG_DIR/lgvenv`; USB debugging on in Android, USB mode PTP;
an SD card (32 GB used) with a reader. Many scripts read `LG_DIR` (the work directory), `LG_SERIAL` (the adb serial of the phone:
`ANDROID_SERIAL` often points at another device), `SUDO_PW` (the sudo password on the phone).

## The path

| # | step | tool (here) | writes |
|---|---|---|---|
| 1 | recognise the phone (adb, reads only); gates above | `android/readonly_props.sh` | — |
| 2 | Download Mode: power off, **Volume Up** + USB (`1004:633e`); LGLAF `partitions.py --list` | LGLAF | — |
| 3 | **dump the modem EFS** (`modemst1`, `modemst2`, `fsc`, `fsg`) + md5 | `android/dump_modem_efs.sh` | — |
| 4 | patched aboot, offline; refuses an ambiguous pattern; known factory md5 → known result md5 | `android/make_patched_aboot.py FACTORY.img OUT.bin`; `FACTORY.img` = `partitions.py aboot --dump` | — |
| 5 | **write `aboot`** (consent), check, reboot: the factory Android must start as before | `partitions.py aboot --restore OUT.bin`; `android/verify_partitions.py` | `aboot` |
| 6 | build the SD card (below) | `../card/` | — |
| 7 | build the lk2nd images; **write `recovery` + the flag in `misc`** (consent, each), with the card still out | `android/make_lk2nd_images.py`; then `partitions.py recovery --restore lk2nd_recovery.img` and `partitions.py misc --restore misc_boot_recovery.img` (each with consent), then `android/verify_partitions.py` | `recovery`, `misc` |
| 8 | insert the card, power on with the **power button only**; lk2nd → Nura (USB `18d1:d001`, SSH `user@172.16.43.1`: the address of this phone on the USB network; the initramfs answers on `172.16.42.1` for the first seconds). The first boot takes minutes | — | — |
| 9 | HaxaWave (below) | `sdr/` (the configuration is on the card already) | SD card only |
| 10 | back to Android (optional): `sudo reboot-to-android` on Nura clears the flag in `misc` (first 2048 B) and reboots | on the card (`../rootfs/usr/local/sbin/reboot-to-android`; it refuses on any other phone) | `misc` |

Buttons: Android = power only; Download Mode = Volume Up + USB cable; lk2nd fastboot = from a running Nura `sudo systemctl reboot --reboot-argument=bootloader`
(no buttons); **never** Volume Down + power at power‑on (factory reset screen).
After Android has booted, step 7 is repeated (`android/back_to_nura.sh`): the factory Android restores its `recovery` at its own boot; A fixed layout (lk2nd at the start of `boot`) would avoid this; it is not done here.

## Step 6 — the SD card, "ready for HaxaWave"

The card is the one of `../card/`: the same card starts in this phone and in the Wileyfox, from one kernel build. For this phone:

```
bash ../kernel/build_kernel.sh KBUILD                                          # the kernel, its modules, the device trees
bash ../card/build_card.sh nura_base.img KBUILD/out card.img                      # the sample stream (sdr/build.sh) is on the card by default,
                                                                                # --no-sdr leaves it out; the card holds no EFS
bash ../card/write_sd.sh card.img /dev/<card> <sectors>                        # owner's consent; refuses anything that is not that SD card
```

* The card holds no EFS. The first time it runs in this phone, `nura-efs` copies the phone's own `modemst1`, `modemst2`, `fsc`, `fsg` to it (read
  only; one directory per phone, so another phone's EFS is never used: it makes the test mode refuse), and the card's rmtfs works on those
  files; the eMMC is never written (`../card/README.md`, "The modem's EFS"). The dump of step 3 stays as the backup before the aboot patch.
* The device tree is built with the kernel. HaxaWave needs only the enlarged `mpss` reservation (`kernel/patches/0101`, with the modem enabled). `0102` is
  this phone's hardware (battery, charger, backlight, touch panel supply, GPU QoS region), nothing of HaxaWave's: the same device tree as the one of the card
  that ran this phone, and without it the phone still runs HaxaWave, only without a backlight control, a charger or a battery gauge.
  `0103` adds the accelerometer (below); HaxaWave does not need it either.
* Test a new kernel from RAM first (lk2nd: `fastboot boot`), never put it on the card untested.
* The base image (`nura_base.img`) and the way to make it: `../card/README.md`. The root partition is grown to the whole card by the first boot
  (`nura-grow-root.service`).

## Step 9 — HaxaWave on the running Nura

Nura has **no internet** (only `usb0`): packages come offline from the host (`scp` + `apk add --allow-untrusted --no-network --no-scripts`).
The card's boot menu starts its own kernel; `apk` writes the image's files (`/boot/vmlinuz`, the device trees), which are not the ones of that kernel.

1. **Modem and GUI packages** are on the card (the image is the official Phosh one). The modem's EFS is copied to the card at the first boot and
   `nura-board.service` links it as `/var/lib/rmtfs`; the override of `rmtfs` is on the card. Firmware: `msm-firmware-loader` links the phone's
   `modem` partition (read only).
2. The configuration is on the card (`../rootfs`: the board profiles, the services; `nura-audio` switches the audio blacklist). The patched DIAG module is part of the kernel's modules.
   The touch panel of this phone has no driver in the kernel: `overlay/usr/local/sbin/mit200d` reads it over I2C and gives Phosh an input device
   (`overlay/etc/systemd/system/mit200d.service`, started on this phone only). The chip stops signalling touches after the screen was off
   (a suspend or only blanking with the power button), so the daemon resets it whenever the panel goes back on.
3. The programs: `../../sdr/build.sh` (sdrd, sample_server, aarch64, static) and `../../hotpatch/` (`hotpatch-apply`); the hotpatch manifest of the V10b firmware is
   in `../../hotpatch/manifests/stock_lg/` (fingerprint `7d031ee9852dd0e3`); a card made with `../card/build_card.sh` carries it (and the manifest of every other phone), as it carries the programs below. On a Nura that is not
   from such a card, copy that directory to `/usr/lib/hotpatch/stock_lg/` on the phone.
   The firmware stays the phone's **own factory firmware**; the hotpatch only changes RAM (the modem restores itself on every restart).
4. The programs and the stream: the common `../../sdr/install.sh` (installs `sdrd`, `sample_server` and `hotpatch-apply`), then `hotpatch-apply --probe` must say `READY` and `../../sdr/start.sh` brings the stream up (on a card with the stream, `sdr-sdrd` starts by itself at boot). On the PC use
   any SoapySDR application, device arguments `driver=qcom,host=172.16.43.1` (for example 935 MHz, 7.68 MS/s).

## Accelerometer (screen rotation) and sound

Neither is needed by HaxaWave.

**Accelerometer.** The mainline device tree of `c50` does not describe it, so there is no rotation. The device tree of the stock Android
(`tools/stock_dt.py stock_boot.img bma2x2`) has a Bosch BMA2x2 on I2C2 (`i2c@78b6000`), address `0x11`, interrupt on GPIO115, supplied
by `l17` (board rev_a; rev_b names `l11`) and `l6`. `kernel/patches/0103` adds it; the driver (`bmc150-accel-i2c`, module) recognises it
as `bma255`. Mount matrix `1,0,0; 0,-1,0; 0,0,-1` (with the identity matrix both sides were right and portrait was upside down);
set at run time by udev. `0103` applies after `0101` and `0102`;
it was not built as part of a kernel yet (it was tried by adding the node to a built `.dtb` with `fdtput`).
`iio-sensor-proxy` reads this sensor through its buffer by default and then stops following the orientation:
`overlay/etc/udev/rules.d/90-bma255-poll.rules` makes it poll instead.

To try a matrix without a reboot (gone after the next one):

    echo 'SUBSYSTEM=="iio", ATTR{name}=="bma255", ENV{ACCEL_MOUNT_MATRIX}="1, 0, 0; 0, -1, 0; 0, 0, -1"' | sudo tee /run/udev/rules.d/61-accel.rules
    sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=iio && sudo systemctl restart iio-sensor-proxy
    sudo monitor-sensor

**Sound** (the speaker, driven by the PM8916 codec; no device tree change). The audio modules must not be blacklisted
(`nura-audio status` → `on`, the default). The phone reports no headphone jack detection, so PulseAudio picks *Headphones* and the
speaker stays silent. Choose the speaker once (in the sound settings, or):

    pactl set-card-profile alsa_card.platform-7702000.sound "HiFi (Mic1, Speaker)"

PulseAudio keeps the choice over reboots; with headphones plugged in, switch back by hand. If the speaker stays silent right
after the switch, reboot. `tools/mixer.py` shows the mixer controls when the path has to be checked (`MultiMedia|SPK|RX3`).

**No password after start** (a choice for a development phone, not needed by anything): Phosh starts with the screen locked even
with the lock switched off; a drop-in `~/.config/systemd/user/mobi.phosh.Shell.service.d/unlocked.conf` with `ExecStart=` and
`ExecStart=/usr/libexec/phosh --unlocked` starts it unlocked (autologin itself is greetd's `initial_session`), and
`gsettings set org.gnome.desktop.screensaver lock-enabled false` keeps it so. Phosh's lock screen and the greeter do not fit on
this screen in landscape and cannot be turned, so `default_session` in `/etc/phrog/greetd-config.toml` also runs `phosh-session` as
`user` (the original is next to it, `.before-nologin`): a logout goes straight back to the desktop.

## The SIM lock (`sim-unlock/`)

The phone's network (SIM) lock is taken off by patching a copy of the phone's own modem firmware (12 bytes in segment 17 and its hash:
`security_multi_simlock_check_status` reports "unlocked", and LG's personalization finishes). Nothing is written to the eMMC; the copy lives
on the card. The card carries the tool (`/usr/lib/lg-sim-unlock`), and **on the phone**:

    sudo qcom-sdr-lg-sim-unlock status
    sudo qcom-sdr-lg-sim-unlock unlock     # makes the unlocked image from the modem partition (read only); the modem starts from it at the next boot
    sudo qcom-sdr-lg-sim-unlock lock       # back to the phone's own firmware

`unlock` asks before it acts (a script: `-y`). A card made with `../card/build_card.sh ... --lg-sim-unlock` does it by itself at the first
boot. The tool knows one firmware (V10b, `MPSS.DPM.2.0.c11-00005`) and refuses another (add its signature to `lg_simlock_unlock.py`).
Development use: whether you may take the lock off your phone is yours to decide.

What the LG board needs besides the generic code is in `../../nura/rootfs/usr/share/qcom-sdr/boards/lg,c50.conf` and explained in `../PORTING.md`:
`BANDS_ON=1,2,3,4,5,7,8,12,17,20,25,26,28,30` (from the phone's own RF card), `BANDS_OFF=27`, `FREE_ROUTES=0`, `PATH_PINS=0`.

## The RF card

The modem's NV item 1878 selects the card: **153, `na2_v2`** (transceiver WTR4905). What the card's table in the stock V10b
firmware lists:

| technology | bands |
|---|---|
| LTE FDD | 1 2 3 4 5 7 8 10 12 17 20 25 26 28 30 (no band 27) |
| LTE TDD | 40 41 |
| WCDMA | 1 2 4 5 8 |
| GSM | 850 900 1800 1900 |

Front-end parts named by the card: QFE2320, QFE2340, a QFE2520 antenna tuner and generic switches.

## What the phone can do (measured on the LG Leon)

* 7.68 MS/s, 0 lost records; a SoapySDR spectrum analyzer shows the GSM‑900 carriers at 935 MHz. Bands 1 2 3 4 5 7 8 12 17 20 25 26 28 30 start;
  **band 27 (868 MHz) wedges the test mode** (the card has no band 27: the reason for `BANDS_OFF`); **band 10 in the band mask resets the phone**.
* Band 26 hears ~30 dB less than band 5, so 866–872 MHz is tuned through band 5. TDD bands 40, 41 and free tuning (`FREE_ROUTES`) are not tried.
* Gain: 6 states, ~35 dB of range on the low bands; B3 and B2 do not react to `GAIN`.

## Layout

| directory | contents |
|---|---|
| `android/` | the gates check, the modem EFS dump, the aboot patch, the lk2nd/misc images, verification, and `back_to_nura.sh` (back from Android) |
| `overlay/` | what only this board needs on the card: the touch panel daemon and its unit, the udev rule of the accelerometer |
| `tools/` | `stock_dt.py` (wiring from the stock Android's device trees), `mixer.py` (ALSA mixer controls without alsa-utils) |
| `kernel/patches/` | the device tree patches of this board (`0101`, `0102`, `0103`); the build is `../kernel/` |

## Not in this repository, on purpose

The phone's partition dumps and EFS (per‑unit calibration, IMEI); the LG factory `aboot`/KDZ and every image made from them; the patched aboot (derived from LG's
code: build it from **your** phone's `aboot`); lk2nd (download release 23.1; `make_lk2nd_images.py` checks its sha256); the base image
(640 MB; `../card/README.md`).
