#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""Read the wiring of the phone's hardware out of the device trees of its stock Android, without dtc.

  stock_dt.py BOOT.img REGEX [--with NODE]     print the nodes whose path matches REGEX, with their properties

BOOT.img is a dump of the `boot` partition (read only, on Nura: sudo cat /dev/disk/by-partlabel/boot > stock_boot.img; do not
publish it). The image holds several device trees; the first one that has a node matching --with is used (default: REGEX).
Phandles in pinctrl-* and *-supply properties are resolved to node paths."""
import argparse
import re
import struct


def parse(blob):
    _magic, _size, off_struct, off_strings = struct.unpack(">4I", blob[:16])
    pos, stack, nodes = off_struct, [], {}
    while True:
        token = struct.unpack(">I", blob[pos:pos + 4])[0]
        pos += 4
        if token == 1:                                   # begin node
            end = blob.index(b"\0", pos)
            stack.append(blob[pos:end].decode("latin1"))
            pos = (end + 4) & ~3
            nodes["/".join(stack)] = {}
        elif token == 2:                                 # end node
            stack.pop()
        elif token == 3:                                 # property
            length, name = struct.unpack(">2I", blob[pos:pos + 8])
            pos += 8
            key = blob[off_strings + name:blob.index(b"\0", off_strings + name)].decode()
            nodes["/".join(stack)][key] = blob[pos:pos + length]
            pos = (pos + length + 3) & ~3
        elif token == 9:                                 # end of the tree
            return nodes


def device_trees(data):
    for match in re.finditer(rb"\xd0\x0d\xfe\xed", data):
        size = struct.unpack(">I", data[match.start() + 4:match.start() + 8])[0]
        if 1000 < size < 2_000_000:
            try:
                yield parse(data[match.start():match.start() + size])
            except (ValueError, KeyError, struct.error, UnicodeDecodeError):
                continue


def show(value):
    if value.endswith(b"\0") and all(32 <= c < 127 or c == 0 for c in value):
        return value[:-1].decode().replace("\0", ", ")
    if len(value) % 4 == 0:
        return " ".join("0x%x" % x for x in struct.unpack(">%dI" % (len(value) // 4), value))
    return value.hex()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image")
    ap.add_argument("regex")
    ap.add_argument("--with", dest="marker", help="use the device tree that has a node matching this")
    args = ap.parse_args()
    for nodes in device_trees(open(args.image, "rb").read()):
        if not any(re.search(args.marker or args.regex, path) for path in nodes):
            continue
        phandles = {struct.unpack(">I", p["phandle"])[0]: path for path, p in nodes.items() if "phandle" in p}
        for path, props in nodes.items():
            if not re.search(args.regex, path):
                continue
            print(path or "/")
            for key, value in props.items():
                note = ""
                if (re.fullmatch(r"pinctrl-\d+", key) or key.endswith("-supply")) and len(value) % 4 == 0:
                    note = "  -> " + ", ".join(phandles.get(x, "?") for x in struct.unpack(">%dI" % (len(value) // 4), value))
                print("    %s = %s%s" % (key, show(value)[:300], note))
        break


if __name__ == "__main__":
    main()
