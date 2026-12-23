#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""List the ALSA mixer controls of card 0 with their values (ctypes + libasound, for phones without alsa-utils). usage: mixer.py [REGEX]"""
import ctypes as C, re, sys

a = C.CDLL("libasound.so.2")
P = C.c_void_p
def new(kind):
    p = P()
    getattr(a, "snd_ctl_elem_%s_malloc" % kind)(C.byref(p))
    return p
ctl = P()
assert a.snd_ctl_open(C.byref(ctl), b"hw:0", 0) == 0
lst, info, val, eid = new("list"), new("info"), new("value"), new("id")
for f, res in (("snd_ctl_elem_list_get_count", C.c_uint), ("snd_ctl_elem_list_get_numid", C.c_uint), ("snd_ctl_elem_info_get_name", C.c_char_p),
               ("snd_ctl_elem_info_get_type", C.c_int), ("snd_ctl_elem_info_get_count", C.c_uint), ("snd_ctl_elem_value_get_integer", C.c_long),
               ("snd_ctl_elem_value_get_boolean", C.c_int), ("snd_ctl_elem_value_get_enumerated", C.c_uint), ("snd_ctl_elem_info_get_item_name", C.c_char_p)):
    getattr(a, f).restype = res
a.snd_ctl_elem_list(ctl, lst)
n = a.snd_ctl_elem_list_get_count(lst)
a.snd_ctl_elem_list_alloc_space(lst, n)
a.snd_ctl_elem_list(ctl, lst)
for i in range(n):
    numid = a.snd_ctl_elem_list_get_numid(lst, i)
    a.snd_ctl_elem_info_set_numid(info, numid)
    a.snd_ctl_elem_info(ctl, info)
    name = a.snd_ctl_elem_info_get_name(info).decode()
    if len(sys.argv) > 1 and not re.search(sys.argv[1], name):
        continue
    a.snd_ctl_elem_value_set_numid(val, numid)
    a.snd_ctl_elem_read(ctl, val)
    kind, values = a.snd_ctl_elem_info_get_type(info), []
    for j in range(min(a.snd_ctl_elem_info_get_count(info), 8)):
        if kind == 3:
            item = a.snd_ctl_elem_value_get_enumerated(val, j)
            a.snd_ctl_elem_info_set_item(info, item)
            a.snd_ctl_elem_info(ctl, info)
            values.append(a.snd_ctl_elem_info_get_item_name(info).decode())
        else:
            values.append(a.snd_ctl_elem_value_get_boolean(val, j) if kind == 1 else a.snd_ctl_elem_value_get_integer(val, j))
    print("%-45s %s" % (name, values))
