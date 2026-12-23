#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""bake_rootfs.py IMAGE OFFSET_BYTES OPERATION...   (OFFLINE, no root, nothing is mounted: debugfs on the image)

Puts files into the ext4 root file system of a card image, the way a tree is copied, and checks every file afterwards.
  --tree SRC:DEST      copy the directory tree SRC to DEST (the modes of the files are kept; owner root)
  --file SRC:DEST      copy one file
  --link TARGET:PATH   a symbolic link PATH -> TARGET
  --rm PATH            remove a file (when it exists)
  --chmod dMODE:PATH   the mode of a directory (d0700) or of a file (f0600) to an octal MODE (after everything else)
The file system must be clean (a base image is). Files of a tree that already exist are replaced.
After the writing: every written file is read back and compared, and `e2fsck -fn` must find nothing."""
import hashlib, os, subprocess, sys, tempfile

def norm(p):
    # an absolute path without doubled slashes (posixpath.normpath keeps a leading '//')
    return '/' + '/'.join(x for x in p.split('/') if x and x != '.')

def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

def main():
    image, offset = sys.argv[1], int(sys.argv[2])
    ops = []; a = sys.argv[3:]
    while a:
        k = a.pop(0); v = a.pop(0)
        if k not in ('--tree', '--file', '--link', '--rm', '--chmod'):
            sys.exit('unknown option ' + k)
        ops.append((k, v))
    dev = '%s?offset=%d' % (image, offset)
    st = run(['dumpe2fs', '-h', dev]).stdout
    if 'needs_recovery' in st:
        sys.exit('the file system needs recovery: not touching it')
    cmds = []; created = set(); expect = []; late = []   # expect: (dest, src_path or ('link', target))
    exists_cache = {}
    def exists(path):
        if path not in exists_cache:
            exists_cache[path] = run(['debugfs', '-R', 'stat ' + path, dev]).stdout.find('Inode:') >= 0
        return exists_cache[path]
    def mkdirs(path):
        parts = [p for p in path.split('/') if p]; cur = ''
        for p in parts:
            cur += '/' + p
            if cur in created or exists(cur):
                created.add(cur); continue
            cmds.append('mkdir ' + cur); created.add(cur)
    def mode_cmd(src, dest):
        # the mode is explicit: 0755 when the source is executable for its owner, else 0644 (not the umask of the host)
        return 'set_inode_field %s mode 0%o' % (dest, 0o100755 if os.stat(src).st_mode & 0o100 else 0o100644)
    for k, v in ops:
        if k == '--rm':
            if exists(v): cmds.append('rm ' + v)
        elif k == '--chmod':
            late.append(v)
        elif k == '--link':
            target, path = v.split(':', 1)
            mkdirs(os.path.dirname(path))
            if exists(path): cmds.append('rm ' + path)
            cmds.append('symlink %s %s' % (path, target)); expect.append((path, ('link', target)))
        elif k == '--file':
            src, dest = v.split(':', 1)
            mkdirs(os.path.dirname(dest))
            if exists(dest): cmds.append('rm ' + dest)
            cmds.append('write %s %s' % (src, dest)); cmds.append(mode_cmd(src, dest)); expect.append((dest, src))
        else:
            src, dest = v.split(':', 1); src = src.rstrip('/')
            dest = norm(dest); mkdirs(dest)
            for root, dirs, files in os.walk(src):
                dirs.sort()
                rel = os.path.relpath(root, src); d = norm(dest if rel == '.' else dest + '/' + rel)
                mkdirs(d)
                for f in sorted(files):
                    s = os.path.join(root, f); t = norm(d + '/' + f)
                    if os.path.islink(s):
                        if exists(t): cmds.append('rm ' + t)
                        cmds.append('symlink %s %s' % (t, os.readlink(s))); expect.append((t, ('link', os.readlink(s)))); continue
                    if exists(t): cmds.append('rm ' + t)
                    cmds.append('write %s %s' % (s, t)); cmds.append(mode_cmd(s, t)); expect.append((t, s))
    for v in late:
        m, path = v.split(':', 1)
        cmds.append('set_inode_field %s mode 0%o' % (path, (0o40000 if m[0] == 'd' else 0o100000) | int(m[1:], 8)))
    with tempfile.NamedTemporaryFile('w', suffix='.cmd', delete=False) as f:
        f.write('\n'.join(cmds) + '\n'); script = f.name
    r = run(['debugfs', '-w', '-f', script, dev])
    os.unlink(script)
    errs = [l for l in (r.stdout + r.stderr).split('\n') if l and ('error' in l.lower() or 'not found' in l.lower() or 'already exists' in l.lower() or 'cannot' in l.lower())]
    print('%d commands, %d messages that look like errors' % (len(cmds), len(errs)))
    for l in errs[:8]: print('  ' + l[:160])
    # read back
    bad = 0
    with tempfile.TemporaryDirectory() as td:
        batch = []
        for i, (dest, src) in enumerate(expect):
            if isinstance(src, tuple):
                out = run(['debugfs', '-R', 'stat ' + dest, dev]).stdout
                if ('Fast link dest: "%s"' % src[1]) not in out and src[1] not in out:
                    print('LINK DIFFERENT', dest, src[1]); bad += 1
            else:
                batch.append((dest, src, os.path.join(td, str(i))))
        # one debugfs run for all dumps
        script = os.path.join(td, 'dump.cmd')
        open(script, 'w').write('\n'.join('dump %s %s' % (d, o) for d, _, o in batch) + '\n')
        run(['debugfs', '-f', script, dev])
        for dest, src, o in batch:
            if not os.path.exists(o) or hashlib.md5(open(o, 'rb').read()).digest() != hashlib.md5(open(src, 'rb').read()).digest():
                print('FILE DIFFERENT', dest); bad += 1
    fs = run(['e2fsck', '-fn', dev])
    clean = fs.returncode == 0
    print('written %d entries, read back: %s; e2fsck -fn: %s' % (len(expect), 'all equal' if bad == 0 else '%d DIFFERENT' % bad, 'clean' if clean else 'PROBLEMS: ' + fs.stdout.strip().split('\n')[-1][:120]))
    sys.exit(0 if (bad == 0 and clean and not errs) else 1)

main()
