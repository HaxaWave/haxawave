# The kernel for every phone

One kernel build gives everything the phones of this repository need: the kernel, **all** its modules, the
modules of this project and the device tree of every board. A kernel and its modules must come from the same build:
the image of the day carries a clang kernel with CFI and BTF, and its modules fail on any other kernel (a trap at the
first call through a function pointer, or "BTF mismatch"). So the modules of the image are not used with this kernel.

```
bash nura/kernel/build_kernel.sh WORKDIR        # docker (debian:trixie), curl, python3; a few minutes
```

It downloads the kernel sources (`msm8916-mainline/linux`, tag `v6.12.1-msm8916`) and the kernel package of the Nura
mirror, whose configuration (`IKCONFIG` of its `vmlinuz`) is the base of ours. `KERNEL_TARBALL=` and `BASE_VMLINUZ=`
use files you already have. Output in `WORKDIR/out/`:

| file | what |
|---|---|
| `vmlinuz` | `Image.gz` (lk2nd decompresses it) |
| `msm8916-lg-c50.dtb`, `msm8916-longcheer-l8150.dtb` | the device trees of the boards (`DTBS=` changes the list) |
| `modules-<release>.tar.gz` | `<release>/kernel/...` (the whole tree of modules) and `<release>/extra/` (out of tree) |
| `kernelrelease`, `config.final`, `config.diff`, `SHA256SUMS` | release `6.12.1-msm8916-haxawave`, the configuration and its difference from the base |

## What is changed

| change | why |
|---|---|
| gcc (Debian trixie cross toolchain) instead of clang; no CFI, no LTO | one toolchain to install; the configuration is regenerated for gcc by `olddefconfig` |
| `DEBUG_INFO_BTF` off | nothing here uses eBPF; BTF of a module has to match the kernel's |
| `STRICT_DEVMEM` off, `DEVMEM` on + patch `0001` | `/dev/mem` must read **and write** the modem's `no-map` memory (the DSP thread, the sample ring) |
| patch `0002` | the modem DIAG channel as `/dev/wwan0qcdm0` (the factory test mode is driven through it) |
| patch `0003` | `drm/msm/mdp5` programs the VBIF QoS when the device tree has a `vbif_phys` region; without it the GPU starves the display (vertical stripes). Inert on a board whose device tree has no such region |
| patch `0004` | `iio: accel: bmc150` without an interrupt (the Wileyfox's accelerometer) oopsed when `iio-sensor-proxy` enabled the buffer: the upstream fix of CVE-2025-68330 (stable 6.12.61) |
| `INTERCONNECT_QCOM`, `INTERCONNECT_QCOM_MSM8916` on + patch `0005` | the display controller votes for DDR bandwidth (`interconnects` in `msm8916.dtsi`). Without it `mdp5` warns "No interconnect support may cause display underflows!" and the DSI interface underran at every wake-up of the screen (`mdp5_irq_error_handler errors: 04000000`, a flicker) |
| `SUSPEND` on | the Nura kernel has no sleep states; the LG Leon sleeps and wakes with them. Both phones run this kernel, so the board profile of a phone that has not been tried keeps automatic suspend off (`NURA_DCONF`, `nura/card`) |
| `LOCALVERSION=-msm8916-haxawave` | its own release, so its `/lib/modules/<release>` lives next to the image's |
| `modules/lm3632_bl` | the backlight driver of the LG Leon (TI LM3632 on I2C), loaded where the device tree has the node |
| device patches `01xx` (LG Leon), `02xx` (Wileyfox) in `nura/<board>/kernel/patches/` | the device trees. HaxaWave's part is the `mpss` reservation only (96 MiB: the DSP thread's window above the firmware); the rest of the LG's (`0102`: battery, charger, backlight, touch panel supply, GPU region) is the phone's hardware, unrelated to HaxaWave |

Patches: `nura/kernel/patches/` are applied for every board; the device patches (numbered 0100 and up) change device
trees only, so every board's tree is built from the same source.

## Checks that were made

* A device tree built from the device patches (`01xx`, `02xx`) and the patches before `0005` was compared node by node (phandle numbers aside) with the one of the card that ran
  the board: the LG Leon's has no difference; the Wileyfox's differs from the one on its internal Nura only by the camera.
* The modules that this project patches have the same `srcversion` (a hash of their sources) as the ones that worked on the
  phones; the two netfilter modules differ because BTF off drops their BPF part.
