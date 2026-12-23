#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""make_initramfs.py BASE_INITRAMFS MODULES_TARBALL OUT_INITRAMFS [--release REL] [--modules FILE]

Makes the initramfs of OUR kernel from the initramfs of the Nura image, without running mkinitfs (an aarch64 program
that starts the shell of boot-deploy: it cannot run on a build host).

What depends on the kernel release in a pmOS initramfs is only the module directory: the modules that mkinitfs picked
(the same relative paths exist in our build, it is the same source tree) and the modprobe metadata (modules.dep,
modules.alias, modules.softdep, modules.builtin.modinfo and the .bin files), which mkinitfs copies whole from
/lib/modules/<release>. This tool takes the list of modules from BASE_INITRAMFS, replaces each with the module of the
same path from MODULES_TARBALL (modules-<release>.tar.gz of nura/kernel/build_kernel.sh), replaces the metadata and
renames the directory to the new release. A module of the base that our kernel has built in (modules.builtin) is dropped.
Everything else is copied byte for byte.
--modules FILE: the modules (one name per line) that the initramfs must hold and load at start (usr/lib/modules/initramfs.load):
the image's own initramfs holds the modules of ITS phone only (the panel, the touch), one card has to serve several. Each
missing module is added with the modules it depends on (from modules.dep), and the list replaces initramfs.load.
Needs: python3, zstd. Prints what it did; refuses when a module of the base has no counterpart."""
import io, os, re, subprocess, sys, tarfile

def read_cpio(data):
    ents = []; p = 0
    while data[p:p + 6] == b'070701':
        h = [int(data[p + 6 + 8 * k:p + 6 + 8 * (k + 1)], 16) for k in range(13)]
        nsz, size = h[11], h[6]
        name = data[p + 110:p + 110 + nsz - 1].decode()
        ds = (p + 110 + nsz + 3) & ~3
        ents.append([h, name, data[ds:ds + size]])
        p = (ds + size + 3) & ~3
        if name == 'TRAILER!!!':
            break
    return ents

def write_cpio(ents):
    out = bytearray()
    for h, name, body in ents:
        h = list(h); h[6] = len(body); h[11] = len(name.encode()) + 1
        out += b'070701' + b''.join(b'%08X' % v for v in h)
        nm = name.encode() + b'\0'
        out += nm; out += b'\0' * ((-(110 + len(nm))) % 4)
        out += body; out += b'\0' * ((-len(body)) % 4)
    out += b'\0' * ((-len(out)) % 512)
    return bytes(out)

def main():
    args = sys.argv[1:]
    rel = None; modfile = None
    if '--release' in args:
        i = args.index('--release'); rel = args[i + 1]; del args[i:i + 2]
    if '--modules' in args:
        i = args.index('--modules'); modfile = args[i + 1]; del args[i:i + 2]
    base, tarball, out = args
    ents = read_cpio(subprocess.run(['zstd', '-dc', base], capture_output=True, check=True).stdout)
    tf = tarfile.open(tarball)
    files = {m.name: m for m in tf.getmembers() if m.isfile()}
    top = {n.split('/')[0] for n in files}
    if len(top) != 1:
        sys.exit('the modules tarball must hold one directory: <release>/')
    new = top.pop()
    if rel and rel != new:
        sys.exit('release %s asked, the tarball holds %s' % (rel, new))
    old = {m.group(1) for n in (e[1] for e in ents) for m in [re.match(r'usr/lib/modules/([^/]+)', n)] if m and m.group(1) != 'initramfs.load'}
    if len(old) != 1:
        sys.exit('the base initramfs has module directories: %s' % sorted(old))
    old = old.pop()
    META = ('modules.dep', 'modules.dep.bin', 'modules.alias', 'modules.alias.bin', 'modules.builtin.modinfo', 'modules.softdep')
    prefix = 'usr/lib/modules/%s/' % old
    replaced = 0; meta = 0; missing = []; builtin_dropped = []
    # modules of the base's kernel that ours has built in (no file any more): they leave the initramfs
    builtin = set()
    if '%s/modules.builtin' % new in files:
        builtin = {l.strip() for l in tf.extractfile(files['%s/modules.builtin' % new]).read().decode().split('\n') if l.strip()}
    for e in ents:
        n = e[1]
        if n == 'usr/lib/modules/' + old:
            e[1] = 'usr/lib/modules/' + new
        elif n.startswith(prefix):
            rest = n[len(prefix):]
            e[1] = 'usr/lib/modules/%s/%s' % (new, rest)
            if rest.endswith('.ko.zst'):
                m = files.get('%s/%s' % (new, rest))
                if m is None:
                    if rest[:-len('.zst')] in builtin:
                        builtin_dropped.append(rest); e[1] = None; continue
                    missing.append(rest); continue
                e[2] = tf.extractfile(m).read(); replaced += 1
            elif rest in META:
                m = files.get('%s/%s' % (new, rest))
                if m is None:
                    missing.append(rest); continue
                e[2] = tf.extractfile(m).read(); meta += 1
    if missing:
        sys.exit('no counterpart in the new build for: %s' % ', '.join(missing[:10]))
    ents[:] = [e for e in ents if e[1] is not None]
    added = 0
    if modfile:
        want = [l.strip() for l in open(modfile) if l.strip() and not l.startswith('#')]
        norm = lambda n: n.replace('-', '_')
        dep = {}
        for line in tf.extractfile(files['%s/modules.dep' % new]).read().decode().split('\n'):
            if ':' in line:
                m, ds = line.split(':', 1); dep[m.strip()] = ds.split()
        byname = {norm(os.path.basename(m).split('.ko')[0]): m for m in dep}
        have = {e[1] for e in ents}
        need = []; seen = set()
        def visit(m):
            if m in seen: return
            seen.add(m)
            for d in dep.get(m, []): visit(d)
            need.append(m)
        absent = [w for w in want if norm(w) not in byname]
        for w in want:
            if norm(w) in byname: visit(byname[norm(w)])
        if absent:
            print('not modules of this build (kept in the load list, as in the image the list comes from): ' + ' '.join(absent))
        top = max(h[0] for h, _, _ in ents)
        mtime = ents[0][0][5]
        newents = []
        for m in need:
            path = 'usr/lib/modules/%s/%s' % (new, m)
            if path in have: continue
            parts = path.split('/')[:-1]
            for k in range(1, len(parts) + 1):
                d = '/'.join(parts[:k])
                if d not in have:
                    top += 1; have.add(d)
                    newents.append([[top, 0o040755, 0, 0, 2, mtime, 0, 0, 0, 0, 0, 0, 0], d, b''])
            body = tf.extractfile(files['%s/%s' % (new, m)]).read()
            top += 1; have.add(path); added += 1
            newents.append([[top, 0o100644, 0, 0, 1, mtime, len(body), 0, 0, 0, 0, 0, 0], path, body])
        # before the trailer; directories come before the files in them
        ents[-1:-1] = newents
        for e in ents:
            if e[1] == 'usr/lib/modules/initramfs.load':
                e[2] = ('\n'.join(want) + '\n').encode()
    data = write_cpio(ents)
    comp = subprocess.run(['zstd', '-q', '-T0', '-3', '-c'], input=data, capture_output=True, check=True).stdout
    open(out, 'wb').write(comp)
    print('%s: %d B (unpacked %d B); modules replaced: %d, added: %d, built in (dropped): %d, metadata files: %d; %s -> %s' % (out, len(comp), len(data), replaced, added, len(builtin_dropped), meta, old, new))

main()
