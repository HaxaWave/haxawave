# One Nura card for every phone

**The way to run this project is this card**: one universal card that boots in **every** supported phone (the Wileyfox Swift and
the LG Leon), and nothing is written to the phone's own memory. lk2nd of the phone reads the boot menu of the card (`extlinux.conf`),
the kernel, its modules and the initramfs are the same, and what differs between the phones is chosen at boot from the device tree
(`nura-board-setup`); each phone copies its own modem data (EFS) to the card the first time (`nura-efs`).

How the phone gets to the card's boot menu: **(1)** to try, lk2nd is started from the computer's RAM, nothing is installed on the
phone (`boot_from_ram.sh`, below; tested on a Wileyfox Swift); **(2)** lasting, lk2nd is installed in one partition of the phone
(the steps, and how to undo them, are in the [main README](../../README.md#install)); **(3)** the LG Leon: `../lg-leon/README.md`.

```
bash nura/kernel/build_kernel.sh KBUILD                                  # the kernel: nura/kernel/README.md
bash firmware/build.sh SDRW && bash sdr/build.sh SDRW                    # the sample stream (SDRW/sdr): sdr/README.md
bash nura/card/fetch_base.sh nura_base.img                               # the official Nura Phosh image, checked, unpacked
bash nura/card/build_card.sh nura_base.img KBUILD/out card.img --sdr SDRW/sdr    # [--ssh]
bash nura/card/write_sd.sh card.img /dev/<card> <sectors>                # the owner's consent; checks and reads back
```

The sample stream is on the card from the first boot (below): `--sdr DIR` names the output of `sdr/build.sh` (default `${TMPDIR:-/tmp}/modem-fw-build/sdr`),
`--no-sdr` leaves it out. `--lg-sim-unlock` takes the SIM lock of the LG Leon off at the first boot (`../lg-leon/README.md`, "The SIM lock").
`--extra-tree DIR` puts a directory of the owner's own files on the root partition as they are (owner root, modes kept; for programs that do not belong to this repository). `--ssh` starts `sshd` at boot: the image has it off until the phone's settings switch it on (System, Secure Shell), and its password
is public.
The session of the owner, for a phone that is only a radio on a bench (each is read from the base image and changed in the card, nothing on the phone):
`--ssh-key FILE` (repeat for more keys) puts the public key in `/etc/ssh/authorized_keys.d/USER` (root owns it), starts `sshd` and turns the password login off;
`--autologin` makes greetd start `phosh-session` for the user at boot; `--no-lock` turns the lock screen off (dconf set `no-lock`, Phosh `--unlocked`);
`--user NAME` is the user for these (default `user`). `--extra-tree` also gives a sudoers file mode 440, removes the stale icon cache when the tree brings icons,
and warns about a desktop entry without `X-Purism-FormFactor=Workstation;Mobile;`, without which Phosh does not show the application in its app grid.
`--no-fetch-fw` / `--fw-cache DIR` / `--fw-keys "KEY ..."` concern the modem firmware ([below](#the-modem-firmware)).

Nothing here needs root: the images are made and checked with `mke2fs -d` and `debugfs`.

## Try the card in a few minutes, writing nothing to the phone

A phone does not need lk2nd installed to boot this card once: its own bootloader can start lk2nd from the computer's memory, and
lk2nd then boots the card as it always does.

```
# the card in the phone, the phone switched off; start it in fastboot mode (usually power + volume down), connect it, then:
bash nura/card/boot_from_ram.sh        # downloads lk2nd 23.1 (sha256 checked) and runs `fastboot boot` - nothing is flashed
```

If the phone comes up in its own system, the card was not found: check that it is inserted and seated (`ls /sys/block` shows
`mmcblk1` when it is) and try again. Switch the phone off and it is back to its own system. It works on a phone whose bootloader is unlocked and accepts
`fastboot boot` (try: it says so when the bootloader refuses). The **LG Leon cannot be tried this way**: its `aboot` has no usable
fastboot, and `nura/lg-leon/` writes a patched `aboot` and lk2nd to it instead.

Tested: on a Wileyfox Swift with its stock (Cyanogen) fastboot, the card inserted: the bootloader accepted `fastboot boot`, lk2nd
started and booted the card (host name `wileyfox-swift`, the first-boot services ran by themselves). With the card missing the same
command starts the phone's own system. `tests/test_boot_from_ram.sh` tests the script's checks with a stand-in for `fastboot`.

| input | what |
|---|---|
| `nura_base.img` | a Nura image with an interface (MBR, p1 `pmOS_boot` ext2, p2 `pmOS_root` ext4): `fetch_base.sh`, see below |
| `KBUILD/out` | the output of `nura/kernel/build_kernel.sh` |
| `SDRW/sdr` | the output of `sdr/build.sh`: `sdrd`, `sample_server`, `dsp_blobs.bin`, `wtr_luts.bin` |

## What the card holds

* **Boot partition** (`make_boot_dir.sh`, `build_boot_partition.sh`): `vmlinuz-<release>` and `initramfs-<release>`
  (the initramfs of the image with our modules, and with the modules of every board: `make_initramfs.py`,
  `initramfs.modules`: the image's own holds those of its phone only), the device tree of every board in `/haxawave`, and
  the kernel and initramfs of the image as the label `stock`, the way back. The UUIDs of the partitions are those of the image and are
  written to the kernel command line (`pmos_boot_uuid`, `pmos_root_uuid`): a phone that has its own Nura in the internal
  memory (the same labels) never mounts that one.
* **Root partition** (`bake_rootfs.py`): the image's, plus `/usr/lib/modules/<release>`, `nura/rootfs/` (the project's
  scripts and services), `overlay/` (the board selection, below), `nura/<board>/overlay/` (what only one board needs: the
  touch panel daemon of the LG Leon, whose unit runs on that phone only) and the command-line file. **No EFS and nothing private: the card is universal.**
* **The sample stream** (`--sdr`; what `sdr/install.sh` does on a phone): `/usr/lib/sdr`, `hotpatch-apply`, `sdr-sdrd.service`
  enabled, and the hotpatch manifest of **every** supported phone, `hotpatch/manifests/*` in `/usr/lib/hotpatch/`
  (`hotpatch-apply` takes the one that matches the modem firmware in memory: without the manifest of a phone its stream cannot
  start). At boot the thread is started without a modem restart, so the stream works from the first boot. The card carries no
  modem firmware of ours or of anybody's: what it holds, if anything, is what the owner fetched when making it ([below](#the-modem-firmware)).
* **The whole card is used** from the first boot: `nura-grow-root.service` grows the root partition (the last one) up to the end
  of the card, online, once. It works only on an SD card (never on the phone's eMMC), keeps the start of the partition, and saves
  the old table to `/var/lib/nura/partition-table-before-grow.sfdisk`.

**An update of a package cannot spoil the card.** The image carries the device package of the Wileyfox, and an update of
the kernel or of `mkinitfs` makes `boot-deploy` write the boot menu and the device tree of that phone. The card has
`/etc/deviceinfo` (no menu, no `boot.img` generated) and keeps its device trees in `/haxawave`, where nothing else writes; an
update writes only `vmlinuz` and `initramfs` (the label `stock`).

## The modem firmware

The sample stream needs one of the modem firmware images the hotpatch manifests were made for (`hotpatch/manifests/`); the
images and where each can be had are in [`firmware_table.json`](firmware_table.json). **Nothing of the sort is distributed**:
the owner takes it, from the owner's own phone or from the public source named there, and an image is accepted only when sha256 of its
`modem.mdt` (it holds the hash of every segment) equals the table's value.

**On the PC, when the card is made** - `build_card.sh` runs `fetch_firmware.py` first (`--no-fetch-fw` skips it):

```
python3 nura/card/fetch_firmware.py list                        # the images, the phone of each, where from
python3 nura/card/fetch_firmware.py fetch wileyfox-cyanogen-12.1.1 lg-h340n-v10z     # or: fetch --phone lg,c50
python3 nura/card/fetch_firmware.py fetch lg-h340n-v10z --kdz H340n10f_00.kdz        # a KDZ the owner already has
```

It reads only the **modem partition** (about 30 MB) out of a 0.7-1.1 GB ZIP or KDZ, with HTTP range requests; the file is never
downloaded whole. The Wileyfox's comes from the factory ZIP that the Internet Archive keeps (the maker's server is gone). The
LG's comes from lgrom.com, whose download page has an *invisible* reCAPTCHA v3: nothing is typed or clicked; the script opens the page
in the owner's Chrome/Chromium with a throw-away profile, the page gets its token by itself after a few seconds, and the link the page
gives is used for the range requests (the link is not kept). If the site ever wants a person (a captcha that is not invisible, or one that
refuses the browser), the script does not give up and solves nothing itself: the browser window stays open, a notification says so, the
owner solves the captcha and presses the page's download button, and the script takes the link from the page's own answer (`--wait SECONDS`,
default 600, `0` = do not wait; the browser is forbidden to download the file itself). Needs `mtools`, `git` (for `kdztools`, pinned) and a Chromium-family
browser for the LG. The result goes to the cache (`~/.cache/nura/fw/KEY/`, `NURA_FW_CACHE`) and from there onto the card, in
`/var/lib/qcom-sdr/fw/KEY/`. A failure (no network, a daily limit of the host - Cloudflare error 1027, no browser) does not stop the
build: the card is made without that image and says so.

**On the phone** - `qcom-sdr-fw-fetch status|fetch|use` (no network, no browser: the phone does not have the memory for one - an
empty Epiphany takes 420-620 MB of 867): it recognises the model from the device tree and the image in the phone's **own** modem
partition (read only), and `fetch` keeps a copy of a known one in the same store. `use KEY` makes the modem start from a stored image
at the next boot, `use stock` goes back to the partition. A phone whose partition holds an image the table does not know is told which
images its model has, and that one is made on the PC. The SIM lock of the LG Leon is a separate step (`../lg-leon/README.md`): it
unlocks a copy of the phone's own firmware (V10b, V10z), or - when the phone holds another version - an image of this store.

## What the boot log says

Fixed here: the user unit `pipewire-pulse.socket` (no service behind it, the image runs PulseAudio) is masked. The kernel has sleep states
(`SUSPEND`; the Nura kernel has none, and its `sleep-inhibitor.service` failed at every boot with "no sleep states"). The board profile can name sets of desktop settings
(`NURA_DCONF`, `/usr/share/nura/dconf/`): the LG Leon's `screen-on` keeps the screen from blanking and dimming (its greeter blanked the panel
and the touch panel did not wake it).

Left, with the reason (the phones work):

* `bpf-restrict-fs`, `nsresourced`: "Failed to load BPF object": the kernel is built without BTF, systemd's filesystem restrictions are off.
* `q6asm-dai ... not expecting rsp` (hundreds of lines when the sound is opened), `pulseaudio` "ALSA woke us up" and "hctl device": the mainline
  audio driver of this SoC (the reason of `nura-audio`).
* `mdp5_irq_error_handler errors: 04000000` is the underrun of the DSI interface (INTF_1), seen at a screen wake-up with "No interconnect
  support may cause display underflows!": the display had no bus bandwidth vote (the Nura kernel has no Qualcomm interconnect driver, the
  device tree no `interconnects`). The kernel of this card has both (nura/kernel, patch 0005).
* `l13: voltage operation not allowed`, `qcom_scm ... download mode`, `failed to parse smd edge`, `wcnss ... sysmon`, the audio codec's
  "MBHC btn detection disabled" (no headset button description), `bluetoothd` "default system config": not investigated further.
* `gkr-pam` (login keyring) with every SSH login.

## The modem's EFS

The EFS (`modem_fs1 modem_fs2 modem_fsc modem_fsg`: copies of the partitions `modemst1`, `modemst2`, `fsc`, `fsg` of the phone's eMMC) is
**unique to every phone** (IMEI, calibration), so the card keeps one per phone, not one per model:
`/var/lib/nura/efs/<compatible>/<unit>/`, where `<unit>` is 12 hex digits of `sha256(CID of the internal eMMC : SoC serial number)`.
Two phones of the same model have two units, and a phone never finds the directory of another.

* **The first time the card runs in a phone it has not seen**, `nura-efs ensure` (called by `nura-board-setup` before rmtfs starts) copies the
  four partitions to the card: read only, each read twice and the copies must agree, to a temporary directory that is renamed when it is
  complete (files 0600, directories 0700), with an `owner` file naming the model and the unit. It refuses when the partitions are not on
  the phone's internal eMMC (type MMC) or one of them changes while it is read.
* **Every later boot** finds the directory and copies nothing. A directory that is incomplete, or whose `owner` file names another unit, is
  refused, never overwritten: rmtfs does not start.
* **`nura-efs status | list | refresh | forget UNIT`**: which phone this is and where its EFS is; every EFS on the card (this phone's
  marked); copy the partitions again at the next boot (the old copy is kept as `<unit>.old-DATE`); delete the EFS of another unit.
* The partitions of the phone are only ever **read**. The card with EFS on it is private: never publish an image taken from a used card.

## The board is chosen at boot

`nura-board.service` runs `nura-board-setup`, which reads the first `compatible` of the device tree
(`lg,c50`, `longcheer,l8150`) and its profile `/usr/share/qcom-sdr/boards/<compatible>.conf` (the one file per board; `sdrd` reads the other keys of it): the host name, the modules to load
besides the ones the device tree asks for (`NURA_MODULES`; `NURA_AUDIO_MODULES` for the sound, loaded unless the audio blacklist is on:
`nura-audio on|off|status`), the sets of desktop settings, and the phone's own address on the USB network (`NURA_USB_IP`, written to
`/etc/unudhcpd.conf` in both formats (`UNUDHCPD_SERVER`/`UNUDHCPD_CLIENT` for `unudhcpd@usb0.service` of the generic image, `unudhcpd_host_ip`/`unudhcpd_client_ip` for the older one) and put on `usb0`, whose address the initramfs set to the default `172.16.42.1`, with a restart of `unudhcpd@usb0`: the Wileyfox `172.16.42.1`, the LG Leon `172.16.43.1`; the host gets `.2`). The modem's EFS is the phone's own (calibration, IMEI) and the EFS of another phone
makes the test mode refuse, so the script asks `nura-efs` for the directory of THIS phone and makes `/var/lib/rmtfs` a link to it; rmtfs
works on those files (never on the eMMC partitions), and **when the EFS of this phone cannot be found or copied the script fails and
rmtfs, which requires it, does not start**. `reboot-to-android` refuses on any
other phone than the LG Leon.

A new board: its device tree patch (`nura/<board>/kernel/patches/`), and its profile in
`rootfs/usr/share/qcom-sdr/boards/` (the `NURA_*` settings of the card and the keys of the sample stream, `PORTING.md`). Its EFS needs nothing: it is copied from the phone.

## The way back

* On the phone: `boot-label` shows the labels, `boot-label stock` makes the image's kernel the default.
* A kernel that does not start: lk2nd's fastboot (Volume Down while the phone starts), `fastboot boot` of a working
  image; or the card in a reader and `default stock` in `extlinux/extlinux.conf`.
* The phone's own memory is not touched, so without the card the phone starts as it did.

## The base image

The card is made from a Nura image that holds a complete system (Phosh, ModemManager, `rmtfs`, `python3`, NetworkManager) with
nobody's data in it; the same root file system serves every phone of the family, the card brings the kernel, the modules, the
initramfs and the device trees. The login is user `user`, password `147147`. The root partition is 2.4 GiB in the image; the first
boot grows it to the whole card (`nura-grow-root`). Two ways to get the image:

* **`make_base.sh OUT.img` (the one to use)**: builds it from Nura's **generic port of the msm8916 family** (`device-qcom-msm8916`
  of the release, v26.12 by default), with `pmbootstrap`. The generic port is one device package for every phone of the family, and
  its kernel package carries the 56 device trees of them. Nothing is compiled: the packages are prebuilt, but their install scripts
  (busybox links, the schemas of glib, the font cache) run on the target, so `pmbootstrap` needs aarch64 code to run in a chroot:
  `qemu-user` registered in `binfmt_misc` (`apt install qemu-user-static binfmt-support`, or
  `docker run --privileged --rm tonistiigi/binfmt --install arm64`), and `sudo` without a password. The first run downloads
  ~1.5 GB and takes ~10 minutes. It adds `soc-qcom-msm8916-rproc` (the modem's `rmtfs` and `q6voiced`), which the generic device
  package does not install and the device package of a single phone does. `pmbootstrap`'s own image step needs the partitions of a
  loop device, which a container does not give; `make_base_image.sh` makes the two-partition image from the tree instead
  (`mke2fs -d`, an MBR written by a script, nothing mounted). `pmbootstrap` 3.13.0 does not read the package index of Alpine 3.25
  (a long `provides` line is split in two); `patches/pmbootstrap-3.13.0-provides.patch` joins them.
* `fetch_base.sh` downloads the newest official image of one phone (default: Phosh of the Wileyfox, release v26.06), checks its
  sha256 and unpacks the Android sparse image. Nura builds the images of single phones less and less (v26.12 has none for the
  Wileyfox), so this works only while the old release is on the server.

To have the device trees of the whole family on the card: `DTBS=all bash nura/kernel/build_kernel.sh WORK` (default: the two
boards of this repository). A phone that has no profile in `nura/rootfs/usr/share/qcom-sdr/boards/` boots the card, but
`nura-board` refuses to start the modem there (nothing is written to that phone): the sample stream needs its profile, its
hotpatch manifest and the 96 MiB `mpss` reservation (`PORTING.md`).

## Tests

`tests/test_board_setup.sh` (the board selection on a copy of the tree: a good board, a phone without EFS, an unknown board,
`/var/lib/rmtfs` as a real directory, the audio and desktop settings, a second run), `tests/test_efs.sh` (`nura-efs` on fake phones), `tests/test_fetch_firmware.sh` (`fetch_firmware.py` against a local server with
range requests: the image is taken and checked, the ZIP is not downloaded whole, a wrong hash writes nothing), `tests/test_fetch_captcha.sh` (the link of an lgrom-like page in a headless Chrome: invisible captcha,
a captcha a person solves, nobody solves it; skipped without Chrome), `tests/test_fw_fetch.sh`
(`qcom-sdr-fw-fetch` on a copy of the tree) and `tests/test_make_base_image.sh` (the base image made from a tree: MBR, labels, UUIDs, fstab), `tests/test_bake_rootfs.sh` (files, trees, links, removal, modes,
read-back and `e2fsck` on a small image).
