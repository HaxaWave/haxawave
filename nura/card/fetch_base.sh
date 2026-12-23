#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# fetch_base.sh OUT.img   - the Nura image the card is made from: the newest official image of the interface (default Phosh)
# of a device of the msm8916 family, downloaded, checked against its sha256 and unpacked to a raw disk image (the server
# serves an xz-compressed Android sparse image: it is meant for `fastboot flash`).
# Why this one: it is a complete system (Phosh, the modem services, python3, NetworkManager) with no data of anybody in it, and
# its root file system is the same for every board of the family; only the files of its device package are the Wileyfox's
# (deviceinfo, the module list of its initramfs), and the card replaces the boot partition and brings the initramfs itself.
# Environment: NURA_RELEASE (v26.06), NURA_DEVICE (wileyfox-crackling), NURA_UI (phosh).
# Needs: curl, xz, simg2img (android-sdk-libsparse-utils).
set -euo pipefail
OUT=${1:?usage: fetch_base.sh OUT.img}
REL=${NURA_RELEASE:-v26.06}; DEV=${NURA_DEVICE:-wileyfox-crackling}; UI=${NURA_UI:-phosh}
BASE=https://images.nura.eco/bpo/$REL/$DEV/$UI
DATE=$(curl -fs "$BASE/" | grep -oE 'href="20[0-9]{6}-[0-9]+/"' | cut -d'"' -f2 | tr -d '/' | sort | tail -n 1)
[ -n "$DATE" ] || { echo "no image found at $BASE"; exit 1; }
NAME=$DATE-nura-$REL-$UI-$DEV
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
echo "image: $BASE/$DATE/$NAME.img.xz"
curl -fL -o "$T/$NAME.img.xz" "$BASE/$DATE/$NAME.img.xz"
curl -fs -o "$T/$NAME.img.xz.sha256" "$BASE/$DATE/$NAME.img.xz.sha256"
want=$(cut -d' ' -f1 "$T/$NAME.img.xz.sha256"); have=$(sha256sum "$T/$NAME.img.xz" | cut -d' ' -f1)
[ "$want" = "$have" ] || { echo "SHA256 MISMATCH: $have, expected $want"; exit 1; }
echo "sha256 ok: $have"
xz -d "$T/$NAME.img.xz"
if [ "$(head -c 4 "$T/$NAME.img" | od -An -tx1 | tr -d ' ')" = "3aff26ed" ]; then
  simg2img "$T/$NAME.img" "$OUT"
else
  mv "$T/$NAME.img" "$OUT"
fi
python3 - "$OUT" <<'PY'
import struct, sys
m = open(sys.argv[1], 'rb').read(512)
assert m[510:512] == b'\x55\xaa', 'the result has no MBR'
for i in range(4):
    e = m[446 + 16 * i:446 + 16 * (i + 1)]
    if e[4]:
        s, n = struct.unpack_from('<II', e, 8)
        print('p%d: start %d, %d MiB' % (i + 1, s, n * 512 // 2**20))
PY
echo "$OUT: $(stat -c %s "$OUT") B"
