#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# build_kernel.sh [WORKDIR] - one kernel for every phone of this repository: the kernel, ALL its modules, the patched
# modules of this project and the device trees of every board, from one build (gcc, no CFI, no BTF).
#
# Why one build: a kernel and its modules must come from the same build. The Nura image of the day carries a clang
# kernel with CFI and BTF; its modules fail on any other kernel (a trap at the first call through a function pointer).
#
# Inputs (downloaded when not given):
#   KERNEL_TARBALL  linux-v6.12.1-msm8916.tar.gz (https://github.com/msm8916-mainline/linux, tag v6.12.1-msm8916)
#   BASE_VMLINUZ    the kernel of the Nura image the card is made from: its configuration (IKCONFIG) is the base of ours;
#                   by default read from the kernel package of the Nura mirror (BASE_APK_URL)
# Patches: nura/kernel/patches/ (every board) and the device patches numbered 0100 and up of nura/*/kernel/patches/
# (they touch device trees only, so every board's tree is built from one source).
# Output in WORKDIR/out: vmlinuz (Image.gz), <board>.dtb of every board, modules-<release>.tar.gz (kernel/ and extra/),
# kernelrelease, config.final, config.diff, SHA256SUMS.
# Optional: APT_MIRROR=http://host/debian  (a closer mirror for the packages of the build container)
# Requires: docker (your user in the docker group; otherwise "sudo docker"), curl, python3, tar.
set -euo pipefail
if docker info >/dev/null 2>&1; then DOCKER=(docker); else DOCKER=(sudo docker); fi
HERE=$(cd "$(dirname "$0")" && pwd)
NURA=$(cd "$HERE/.." && pwd)
W=${1:-${TMPDIR:-/tmp}/nura-kernel}
TAG=v6.12.1-msm8916
BASE_APK_URL=${BASE_APK_URL:-https://mirror.nura.eco/postmarketos/v26.12/postmarketos/aarch64/linux-postmarketos-qcom-msm8916-6.12.1-r7.apk}
W=$(mkdir -p "$W" && cd "$W" && pwd)
"${DOCKER[@]}" run --rm -v "$W":/work debian:trixie rm -rf /work/src /work/out /work/patches /work/modules /work/kbuild_inner.sh
mkdir -p "$W/out" "$W/src" "$W/patches" "$W/modules"

TARBALL=$W/linux-$TAG.tar.gz
if [ ! -s "$TARBALL" ]; then
  if [ -n "${KERNEL_TARBALL:-}" ]; then cp "$KERNEL_TARBALL" "$TARBALL"
  else echo "[1/4] downloading the kernel sources $TAG"; curl -fL -o "$TARBALL" "https://github.com/msm8916-mainline/linux/archive/$TAG.tar.gz"; fi
fi
echo "source tarball sha256: $(sha256sum "$TARBALL" | cut -d' ' -f1)" | tee "$W/out/tarball.sha256"
tar -xzf "$TARBALL" -C "$W/src" --strip-components=1

if [ -n "${BASE_VMLINUZ:-}" ]; then cp "$BASE_VMLINUZ" "$W/base_vmlinuz"
else
  echo "[2/4] the base configuration: $BASE_APK_URL"
  curl -fL -o "$W/base.apk" "$BASE_APK_URL"; tar -xzf "$W/base.apk" -C "$W" boot/vmlinuz 2>/dev/null; mv "$W/boot/vmlinuz" "$W/base_vmlinuz"; rm -rf "$W/boot" "$W/base.apk"
fi
echo "base kernel md5: $(md5sum < "$W/base_vmlinuz" | cut -c1-32)" | tee "$W/out/base_vmlinuz.md5"

cp "$NURA"/kernel/patches/*.patch "$W/patches/"
cp "$NURA"/*/kernel/patches/0[1-9][0-9][0-9]-*.patch "$W/patches/"
cp -r "$HERE/modules/." "$W/modules/"
cp "$HERE/kbuild_inner.sh" "$W/kbuild_inner.sh"
echo "[3/4] building in a debian:trixie container (aarch64 cross toolchain)"
"${DOCKER[@]}" run --rm --network host -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" -e APT_MIRROR="${APT_MIRROR:-}" -e DTBS="${DTBS:-}" \
  -v "$W":/work -w /work debian:trixie bash /work/kbuild_inner.sh > "$W/build.log" 2>&1 || { tail -30 "$W/build.log"; exit 1; }
tail -6 "$W/build.log"
echo "[4/4] output:"; ls -la "$W/out"
