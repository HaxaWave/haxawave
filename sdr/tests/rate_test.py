#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""rate_test.py - host test of the sample-rate programming (apply_rate) in ../sdrd.cpp. Exit code 0 = passed.

Runs the real apply_rate() / plan_rate() of sdrd.cpp against a simulated register file and checks every register
write. sdrd.cpp is included as a translation unit (the pattern of routing_test.cpp); its two hardware calls
reg_read / reg_write are given a hook first, on a scratch copy (the two function bodies only). Build and run:

    python3 sdr/tests/rate_test.py

The chain's state after a tune depends on what the firmware tuned last, so apply_rate programs the chain from the
mode's table and leaves alone what already holds the wanted value (see the comment above apply_rate in sdrd.cpp)."""

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

SDRD = Path(__file__).resolve().parent.parent / "sdrd.cpp"

HOOKS = {
    """static u32 reg_read(u32 a)
{
    u32 r = 0;
    dsp_call("reg_read", a, 0, 0, &r);
    return r;
}""": """static u32 reg_read(u32 a)
{
    if (g_test_rd)
        return g_test_rd(a);
    u32 r = 0;
    dsp_call("reg_read", a, 0, 0, &r);
    return r;
}""",
    """static bool reg_write(u32 a, u32 v)
{
    u32 r = 0;""": """static bool reg_write(u32 a, u32 v)
{
    if (g_test_wr)
        return g_test_wr(a, v);
    u32 r = 0;""",
}

TEST = r"""
#include <cmath>
#include <map>
#include <set>
#include <string>
#include <vector>
// the hooks (see the Python driver): the two hardware calls of sdrd.cpp consult these first
static unsigned int (*g_test_rd)(unsigned int);   // u32: sdrd.cpp's typedef is not visible yet here
static bool         (*g_test_wr)(unsigned int, unsigned int);
#define main sdrd_real_main
#include "SDRD_SCRATCH"
#undef main
static std::map<u32, u32>              regs;
static std::vector<std::pair<u32, u32>> writes;
static std::set<u32>                   stuck;    // registers that keep their value whatever is written
static int g_failed = 0;
static u32 trd(u32 a) { return regs.count(a) ? regs[a] : 0xFFFFFFFFu; }
static bool twr(u32 a, u32 v) { writes.push_back(std::make_pair(a, v)); if (!stuck.count(a)) regs[a] = v; return true; }
static const char* names[6] = { "clkdiv", "mux", "adclogic", "decim", "rsmcfg", "m" };
static std::string writes_text()
{
    std::string s;
    for (size_t i = 0; i < writes.size(); i++) {
        const char* n = "???";
        for (int k = 0; k < 6; k++) if (writes[i].first == FS_REGS[k]) n = names[k];
        if (writes[i].first == 0xEC364090u) n = "LOAD";
        char b[64];
        snprintf(b, sizeof b, " %s<-%#x", n, writes[i].second);
        s += b;
    }
    return s;
}
static void expect(const char* tag, const char* want_writes, double want_fs)
{
    std::string got = writes_text();
    bool ok = got == want_writes && fabs(g_cur_fs - want_fs) < 1.0;
    printf("  %s %-44s writes:%s   cur_fs=%.4f MS/s\n", ok ? "ok  " : "FAIL", tag, got.c_str(), g_cur_fs / 1e6);
    if (!ok) {
        printf("       want writes:%s   cur_fs %.4f\n", want_writes, want_fs / 1e6);
        g_failed++;
    }
    writes.clear();
}
static void reset()
{
    regs.clear(); writes.clear(); stuck.clear();
    g_fs_have = false; g_cur_fs = 0; g_applied_fs = 0;
    g_test_rd = trd; g_test_wr = twr;
}
static void set(const u32 v[6]) { for (int i = 0; i < 6; i++) regs[FS_REGS[i]] = v[i]; }
// a chain in mode A as the firmware leaves it: the mode's clock and decimation, its resampler configuration, and its
// oscillator correction (T2BYT1M1 = 0xDFFF4720 on the custom build)
static const u32 MODE_A[6] = { 1, 0, 0, 0x19, 0x001AC000u, 0xDFFF4720u };
// measured on the stock image after a band 3 channel (18 MS/s): decimation 4, m = 0.6
static const u32 AFTER_B3[6] = { 1, 0, 0, 0x18, 0x001AC000u, 0x9999999Au };
int main()
{
    printf("[1] the firmware leaves the chain in mode A (the factory state)\n");
    reset(); set(MODE_A); g_want_fs = 7.68e6; apply_rate();
    expect("7.68 MS/s", " m<-0xdfff4720 LOAD<-0x3", 7.68e6);      // nothing to switch: only the resampler factor
    reset(); set(MODE_A); g_want_fs = 10.0e6; apply_rate();
    expect("10.0 MS/s (mode B)", " clkdiv<-0x3 mux<-0x2 adclogic<-0x1 decim<-0x18 rsmcfg<-0x11c000 m<-0xcccc1b52 LOAD<-0x3", 10.0e6);
    reset(); set(MODE_A); g_want_fs = 14.4e6; apply_rate();
    expect("14.4 MS/s (mode C)", " decim<-0x18 rsmcfg<-0x100000 m<-0xffff3acd LOAD<-0x3", 14.4e6);

    printf("[2] the firmware leaves the chain in another state (after a band 3 channel)\n");
    reset(); set(AFTER_B3); g_want_fs = 7.68e6; apply_rate();
    expect("7.68 MS/s", " decim<-0x19 rsmcfg<-0x110000 m<-0xe0000000 LOAD<-0x3", 7.68e6);
    reset(); set(AFTER_B3); g_want_fs = 14.4e6; apply_rate();
    expect("14.4 MS/s (mode C)", " rsmcfg<-0x100000 m<-0xfffffe53 LOAD<-0x3", 14.4e6);
    reset(); set(AFTER_B3); g_want_fs = 10.0e6; apply_rate();
    expect("10.0 MS/s (mode B)", " clkdiv<-0x3 mux<-0x2 adclogic<-0x1 rsmcfg<-0x11c000 m<-0xcccccccd LOAD<-0x3", 10.0e6);

    printf("[3] band 8 first, then band 3: the firmware retunes the chain between two STARTs of this service\n");
    reset(); set(MODE_A); g_want_fs = 7.68e6; apply_rate();
    expect("first START (mode A)", " m<-0xdfff4720 LOAD<-0x3", 7.68e6);
    set(AFTER_B3); g_want_fs = 7.68e6; apply_rate();   // the snapshot (mode A, with the oscillator correction) is
                                                        // kept; the live registers say what must be written
    expect("then after a band 3 channel", " decim<-0x19 m<-0xdfff4720 LOAD<-0x3", 7.68e6);

    printf("[4] a register that does not take its value is reported\n");
    reset(); set(AFTER_B3); stuck.insert(FS_REGS[3]); g_want_fs = 7.68e6;
    bool ok = apply_rate();
    expect("decimator stuck at 4", " decim<-0x19 rsmcfg<-0x110000 m<-0xe0000000 LOAD<-0x3", 7.68e6);
    ok = ok && trd(FS_REGS[3]) == 0x18;
    printf("  %s the stream still starts (true), the decimator still holds %#x; 'holds' is in the log above\n",
           ok ? "ok  " : "FAIL", trd(FS_REGS[3]));
    g_failed += !ok;

    printf("\n%s\n", g_failed ? "FAILED" : "all rate checks passed");
    return g_failed ? 1 : 0;
}
"""


def main():
    text = SDRD.read_text()
    for old, new in HOOKS.items():
        if text.count(old) != 1:
            sys.exit("%s: hook anchor not found exactly once:\n%s" % (SDRD, old))
        text = text.replace(old, new)
    d = Path(tempfile.mkdtemp(prefix="rate_test_", dir="/tmp/opencode" if Path("/tmp/opencode").is_dir() else None))
    scratch = d / "sdrd_scratch.cpp"
    scratch.write_text(text)
    (d / "test.cpp").write_text(TEST.replace("SDRD_SCRATCH", str(scratch)))
    exe = d / "test"
    subprocess.run(["g++", "-std=c++11", "-O1", "-w", "-pthread", "-fno-exceptions", "-fno-rtti", "-I", str(SDRD.parent), str(d / "test.cpp"),
                    "-o", str(exe)], check=True)
    r = subprocess.run([str(exe)], capture_output=True, text=True)
    print(r.stdout, end="")
    # the log lines of apply_rate (stderr): show the ones of the last scenarios
    for l in r.stderr.splitlines():
        if "sample-rate" in l or "not mode A" in l:
            print("  log: " + l[:150])
    print("sha256 of the tested sdrd.cpp: %s" % hashlib.sha256(SDRD.read_bytes()).hexdigest()[:16])
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
