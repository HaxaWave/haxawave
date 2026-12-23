#!/usr/bin/env python3
# verify_partitions.py - READ ONLY. The check after every write:
#  1. the partition's address from the GPT read FROM THE PHONE (not from a file on the computer),
#  2. a dump of the partition and its md5 compared with the expected one.
# Usage: lgvenv/bin/python android/verify_partitions.py boot laf recovery=<md5> aboot=<md5>
# (a partition without a given sum is compared with BACKUP_DIR/md5.txt)
import subprocess, re, hashlib, sys, os

os.chdir(os.environ['LG_DIR'])  # the work directory that holds lglaf/ lgvenv/
D = os.environ.get('BACKUP_DIR', 'backup')

def laf(args, timeout=180):
    r = subprocess.run(['sudo', '-n', 'lgvenv/bin/python', 'lglaf/partitions.py'] + args,
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr

lines = [l for l in laf(['--list']).splitlines() if not re.search(r'deprecat|_logger', l, re.I)]
gpt = {}
for i, l in enumerate(lines):
    m = re.match(r'\s*(\d+)\s+\S+\s+(\d+)\s+(\d+)\s+[0-9A-F-]{36}\s', l)
    if m and i + 1 < len(lines):
        gpt[lines[i + 1].split()[-1]] = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
if not gpt:
    sys.exit('cannot read the GPT of the phone (is LAF answering?)')

backup = {}
for l in open(D + '/md5.txt'):
    h, f = l.split()
    backup[os.path.basename(f)[:-4]] = h
os.makedirs(D + '/check', exist_ok=True)

ok_all = True
print('GPT of the phone: %d partitions' % len(gpt))
for spec in sys.argv[1:]:
    p, _, want = spec.partition('=')
    want = want or backup.get(p)
    if p not in gpt:
        print('%-10s NOT IN THE GPT!' % p); ok_all = False; continue
    num, a, b = gpt[p]
    out = '%s/check/%s.img' % (D, p)
    laf([p, '--dump', out])
    h = hashlib.md5(open(out, 'rb').read()).hexdigest()
    st = 'OK' if (want and h == want) else 'DIFFERENT'
    ok_all = ok_all and st == 'OK'
    print('%-10s nr %-2d  LBA %8d-%-8d  bajty 0x%09x-0x%09x  %9d B  md5=%s  expected=%s  %s' % (
        p, num, a, b, a * 512, (b + 1) * 512 - 1, (b - a + 1) * 512, h[:8], (want or '?')[:8], st))
print('RESULT:', 'ALL MATCH' if ok_all else 'WARNING: NOT ALL MATCH')
