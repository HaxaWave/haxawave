#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# make_base.sh OUT.img   - the Nura base image of build_card.sh, built from the GENERIC port of the msm8916 family
# (device-qcom-msm8916: one device package for every phone of the family, the kernel brings all their device trees) with
# pmbootstrap. The alternative is fetch_base.sh, which downloads the image of one phone (wileyfox-crackling); Nura builds
# images of single phones less and less (the v26.12 release has no wileyfox-crackling, and has the generic package).
#
# What it does: a pmbootstrap and a pmaports of the release in PMB_DIR (cloned), a configuration for the generic device with
# Phosh and systemd, `pmbootstrap install --no-image` (all packages are prebuilt: nothing is compiled; the install scripts of the
# packages run in an aarch64 chroot through qemu-user), then make_base_image.sh makes the two-partition image from the tree.
# Why --no-image: pmbootstrap's own image step needs partition devices of a loop device, which a container does not give.
#
# Needs: git, python3, rsync, e2fsprogs, sudo without a password, qemu-user for aarch64 REGISTERED in binfmt_misc (a package
# qemu-user-static / binfmt-support, or `docker run --privileged --rm tonistiigi/binfmt --install arm64`; the check below says so).
# The first run downloads ~1.5 GB of packages and takes ~10 minutes; the next ones use the cache in PMB_DIR.
# Environment: NURA_RELEASE (v26.12), PMB_DIR (~/.cache/nura/pmb), NURA_PASSWORD (147147: the public password of the image),
#              PMB_ADD (extra packages, comma separated; the default adds the modem services, see below).
set -euo pipefail
OUT=${1:?usage: make_base.sh OUT.img}
HERE=$(cd "$(dirname "$0")" && pwd)
REL=${NURA_RELEASE:-v26.12}; PMB_DIR=${PMB_DIR:-$HOME/.cache/nura/pmb}; PASSWORD=${NURA_PASSWORD:-147147}
# the generic device package does not install the remote processors (modem, WiFi, BT): rmtfs, q6voiced, msm-modem. Every
# phone of this repository needs them, and the device package of a single phone depends on this one.
ADD=${PMB_ADD:-soc-qcom-msm8916-rproc}
PMB_GIT=https://gitlab.nura.eco/nura/pmbootstrap.git; PMB_COMMIT=c062aa7662b709139815d37ebbb5a0b35e23dc66   # 3.13.0
APORTS_GIT=https://gitlab.nura.eco/nura/pmaports.git

for c in git python3 rsync mke2fs uuidgen sudo; do command -v "$c" >/dev/null || { echo "$c is needed"; exit 1; }; done
sudo -n true 2>/dev/null || { echo "sudo without a password is needed (pmbootstrap makes chroots)"; exit 1; }
if [ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]; then
  echo "qemu-user for aarch64 is not registered in binfmt_misc: the install scripts of the packages cannot run."
  echo "  Debian/Ubuntu: sudo apt install qemu-user-static binfmt-support"
  echo "  or:            docker run --privileged --rm tonistiigi/binfmt --install arm64"
  exit 1
fi
export GIT_TERMINAL_PROMPT=0
mkdir -p "$PMB_DIR"; cd "$PMB_DIR"

echo "== pmbootstrap $PMB_COMMIT and pmaports $REL"
if [ ! -d pmbootstrap ]; then
  git init -q pmbootstrap && git -C pmbootstrap remote add origin "$PMB_GIT"
  git -C pmbootstrap fetch -q --depth 1 origin "$PMB_COMMIT" && git -C pmbootstrap checkout -q FETCH_HEAD
fi
# pmbootstrap 3.13.0 does not read an index of Alpine 3.25: a long "p:" line is split in several (the patch joins them)
git -C pmbootstrap apply --check "$HERE/patches/pmbootstrap-3.13.0-provides.patch" 2>/dev/null &&
  git -C pmbootstrap apply "$HERE/patches/pmbootstrap-3.13.0-provides.patch"
if [ ! -d pmaports ]; then
  git init -q pmaports && git -C pmaports remote add origin "$APORTS_GIT"
fi
# pmbootstrap reads channels.cfg from origin/main and checks out the branch of the release
git -C pmaports fetch -q --depth 1 origin "$REL:refs/remotes/origin/$REL" main:refs/remotes/origin/main
git -C pmaports checkout -q -B "$REL" "origin/$REL"

echo "== configuration"
mkdir -p work
WORK_VERSION=$(sed -n 's/^work_version = //p' pmbootstrap/pmb/config/__init__.py)
[ -f work/version ] || echo "$WORK_VERSION" > work/version
printf '[pmbootstrap]\naports = %s/pmaports\nwork = %s/work\n' "$PWD" "$PWD" > pmb.cfg
PM=(python3 "$PWD/pmbootstrap/pmbootstrap.py" -c "$PWD/pmb.cfg" -y)
for kv in "device qcom-msm8916" "kernel extlinux" "ui phosh" "user user" "hostname nura" "timezone Etc/UTC" "locale en_US" \
          "keymap us" "service_manager systemd"; do
  set -- $kv; "${PM[@]}" config "$1" "$2" >/dev/null
done

echo "== pmbootstrap install --no-image (packages: the device's, Phosh, $ADD)"
"${PM[@]}" --details-to-stdout install --no-image --password "$PASSWORD" --add "$ADD" > install.log 2>&1 \
  || { echo "pmbootstrap failed; the end of $PMB_DIR/install.log:"; sed -E 's/\x1b\[[0-9;]*m//g' install.log | tail -12; exit 1; }
"${PM[@]}" shutdown >/dev/null 2>&1 || true

echo "== the image"
bash "$HERE/make_base_image.sh" "$PMB_DIR/work/chroot_rootfs_qcom-msm8916" "$OUT"
