#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# kbuild_inner.sh - runs INSIDE the build container (debian:trixie); /work holds src/, patches/, modules/ and
# base_vmlinuz. See build_kernel.sh.
set -euo pipefail
# hand the files back to the host user on exit (the container runs as root)
trap '[ -n "${HOST_UID:-}" ] && chown -R "$HOST_UID:${HOST_GID:-$HOST_UID}" /work 2>/dev/null || true' EXIT
export DEBIAN_FRONTEND=noninteractive
if [ -n "${APT_MIRROR:-}" ]; then   # a closer mirror (the default one can be slow)
    sed -i "s|^\(URIs: \)http[s]*://deb.debian.org/debian\$|\1$APT_MIRROR|" /etc/apt/sources.list.d/*.sources 2>/dev/null || true   # not debian-security
fi
apt-get update -qq
apt-get install -y -qq patch gcc-aarch64-linux-gnu make bc flex bison libssl-dev libelf-dev python3 \
    xz-utils zstd perl cpio kmod device-tree-compiler llvm >/dev/null
cd /work/src
# the boards whose device trees are built and shipped (the names of the files in arch/arm64/boot/dts/qcom).
# DTBS=all: every device tree of the msm8916 family, the ones that Nura's generic port (device-qcom-msm8916) lists
DTBS=${DTBS:-msm8916-lg-c50 msm8916-longcheer-l8150}
if [ "$DTBS" = all ]; then
    DTBS=$(cd arch/arm64/boot/dts/qcom && ls msm8*16-*.dts msm8*39-*.dts apq8016-*.dts apq8039-*.dts | sed 's/\.dts$//' | tr '\n' ' ')
fi
RELEASE_SUFFIX=${RELEASE_SUFFIX:--msm8916-haxawave}

echo "== patches"
for p in /work/patches/*.patch; do echo "patch $(basename "$p")"; patch -p1 --forward < "$p"; done

echo "== configuration: the base kernel's (IKCONFIG)"
python3 - <<'PY'
import zlib
d = open('/work/base_vmlinuz', 'rb').read()
open('/work/Image.base', 'wb').write(zlib.decompressobj(31).decompress(d))
PY
bash scripts/extract-ikconfig /work/Image.base > /work/config.base
cp /work/config.base .config
# the changes: /dev/mem readable and writable (patch 0001), our release name, suspend to RAM (the Nura kernel has none; the LG Leon
# sleeps and wakes with it), the MSM8916 interconnect driver (the display's bandwidth vote, patch 0005), and no BTF: nothing here
# uses eBPF, and BTF of a module has to match the kernel's. CFI (clang only) and LTO leave with the compiler: the configuration is
# regenerated for gcc by olddefconfig.
scripts/config --file .config -d STRICT_DEVMEM -d IO_STRICT_DEVMEM -e DEVMEM
scripts/config --file .config -e SUSPEND -e INTERCONNECT_QCOM -e INTERCONNECT_QCOM_MSM8916
scripts/config --file .config -d DEBUG_INFO_BTF -d DEBUG_INFO_BTF_MODULES
scripts/config --file .config --set-str LOCALVERSION "$RELEASE_SUFFIX"
# GNU binutils < 2.43 (e.g. Ubuntu 24.04) ignores -z pack-relative-relocs on aarch64, which silently turns RELR off and
# changes the configuration; Debian trixie ships binutils 2.44. llvm-nm/llvm-objcopy understand RELR sections.
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- NM=llvm-nm OBJCOPY=llvm-objcopy
make olddefconfig >/dev/null
diff <(grep -v '^#\|^$' /work/config.base | sort) <(grep -v '^#\|^$' .config | sort) > /work/out/config.diff || true
cp .config /work/out/config.final
echo "== configuration differences (base -> final): $(grep -c '^[<>]' /work/out/config.diff) lines"
grep -E '^(CONFIG_SUSPEND|CONFIG_PM_SLEEP|CONFIG_INTERCONNECT_QCOM_MSM8916|CONFIG_CC_VERSION_TEXT|CONFIG_CFI_CLANG|CONFIG_DEBUG_INFO_BTF|CONFIG_MODULE_ALLOW_BTF_MISMATCH|CONFIG_STRICT_DEVMEM|CONFIG_DEVMEM|CONFIG_LOCALVERSION)=' /work/out/config.final || true
REL=$(make -s kernelrelease); echo "$REL" > /work/out/kernelrelease
echo "== kernelrelease: $REL"
B="KBUILD_BUILD_VERSION=1 KBUILD_BUILD_USER=release KBUILD_BUILD_HOST=build"
J=$(nproc)

DT=""; for d in $DTBS; do DT="$DT qcom/$d.dtb"; done
make -j"$J" $B Image.gz $DT > /work/out/make.log 2>&1 || { echo "== BUILD FAILED (kernel)"; grep -n -m12 -B2 -A3 -E "\*\*\* |: error|undefined reference|No rule" /work/out/make.log | cut -c1-200; exit 1; }
cp arch/arm64/boot/Image.gz /work/out/vmlinuz
for d in $DTBS; do cp arch/arm64/boot/dts/qcom/$d.dtb /work/out/; done

echo "== modules"
make -j"$J" $B modules > /work/out/modules.log 2>&1 || { echo "== BUILD FAILED (modules)"; grep -n -m12 -B2 -A3 -E "\*\*\* |: error|undefined reference|No rule" /work/out/modules.log | cut -c1-200; exit 1; }
echo "compiler warnings in the modules: $(grep -c 'warning:' /work/out/modules.log || true)"
rm -rf /work/out/stage
make modules_install INSTALL_MOD_PATH=/work/out/stage INSTALL_MOD_STRIP=1 > /work/out/modules_install.log 2>&1 \
  || { tail -20 /work/out/modules_install.log; exit 1; }

echo "== out-of-tree modules (-> extra/)"
for m in /work/modules/*/; do
  n=$(basename "$m")
  make -j"$J" $B M="$m" modules > "/work/out/module_$n.log" 2>&1 || { echo "== BUILD FAILED ($n)"; tail -20 "/work/out/module_$n.log"; exit 1; }
  make M="$m" modules_install INSTALL_MOD_PATH=/work/out/stage INSTALL_MOD_STRIP=1 INSTALL_MOD_DIR=extra >> "/work/out/module_$n.log" 2>&1 \
    || { tail -20 "/work/out/module_$n.log"; exit 1; }
done
echo "modules: $(find /work/out/stage -name '*.ko*' | wc -l) in /lib/modules/$REL"
( cd /work/out/stage/lib/modules && tar -czf /work/out/modules-"$REL".tar.gz "$REL" )
for f in kernel/drivers/gpu/drm/msm/msm.ko.zst kernel/drivers/net/wwan/rpmsg_wwan_ctrl.ko.zst extra/lm3632_bl.ko.zst; do
  echo "vermagic $f: $(modinfo -F vermagic /work/out/stage/lib/modules/$REL/$f)"
done
( cd /work/out && sha256sum vmlinuz modules-"$REL".tar.gz *.dtb kernelrelease config.final > SHA256SUMS )
ls -la /work/out
