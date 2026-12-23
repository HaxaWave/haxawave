#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""make_lk2nd_images.py LK2ND_IMAGE OUTDIR - builds the two files that are written to the phone (step 7 of the pack's README.md).

  lk2nd_recovery.img   lk2nd-msm8916 23.1 padded with zeros to 24 MiB (the size of the LG `recovery` partition)
  misc_boot_recovery.img   2048 bytes: "boot-recovery" + zeros (the flag that makes the factory aboot load `recovery`)

Get lk2nd-msm8916.img from https://github.com/msm8916-mainline/lk2nd/releases (release 23.1). The script refuses any other
file: the checksums below are those of the images that were written to the phone and tested.
Nothing here touches a phone."""
import hashlib, os, sys

LK2ND_SHA256 = '8f5f788b45b96447517ff121f20841e6bfc95a5d7c4b48fdedb855d90f593144'   # lk2nd-msm8916 23.1
EXPECT_MD5 = {'lk2nd_recovery.img': '676c961c3f1d1004bc41f4438bbb2a63',
              'misc_boot_recovery.img': '330e2c280e60b6a99780731b8f37a602'}
RECOVERY_SIZE = 24 * 1024 * 1024
MISC_HEAD = 2048        # LG keeps its own data in misc from 0x800: only the first 2048 bytes are ever written


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    src, out = sys.argv[1], sys.argv[2]
    lk = open(src, 'rb').read()
    if hashlib.sha256(lk).hexdigest() != LK2ND_SHA256:
        sys.exit('%s is not lk2nd-msm8916 23.1 (sha256 %s): stop' % (src, hashlib.sha256(lk).hexdigest()))
    if len(lk) > RECOVERY_SIZE:
        sys.exit('lk2nd larger than the recovery partition')
    os.makedirs(out, exist_ok=True)
    files = {'lk2nd_recovery.img': lk + b'\0' * (RECOVERY_SIZE - len(lk)),
             'misc_boot_recovery.img': b'boot-recovery\0'.ljust(MISC_HEAD, b'\0')}
    for name, data in files.items():
        md5 = hashlib.md5(data).hexdigest()
        ok = md5 == EXPECT_MD5[name]
        open(os.path.join(out, name), 'wb').write(data)
        print('%-24s %9d B  md5 %s  %s' % (name, len(data), md5, 'OK' if ok else 'DIFFERENT FROM THE TESTED IMAGE'))
        if not ok:
            sys.exit(1)


if __name__ == '__main__':
    main()
