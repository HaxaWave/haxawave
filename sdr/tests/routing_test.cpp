// SPDX-FileCopyrightText: 2026 Piotr Krysik
// SPDX-License-Identifier: GPL-3.0-only
// Host test of the routing in sdrd.cpp (band_ok / choose_route): it includes sdrd.cpp, fakes the list of loaded DSP
// programs and asks choose_route() for a few frequencies. Build and run (from anywhere):
//   g++ -std=c++11 -w -pthread -fno-exceptions -fno-rtti sdr/tests/routing_test.cpp -o /tmp/routing_test && /tmp/routing_test
// Exit code 0 = every check passed.
//
// The routes depend on which DSP programs the firmware can run: with every program (a custom build: nv_bands widens
// the band mask, ccs_replay tunes off the channel grid) every band and every free range is offered; without nv_bands
// (the stock image until its table builder was found) only the firmware's factory bands 3, 7 and 20 carry a channel,
// and a channel of another band makes the test mode fail - so those are refused or tuned by a script; without
// ccs_replay there is no free tuning at all.
#include <initializer_list>
#define main sdrd_real_main
#include "../sdrd.cpp"
#undef main

static int g_failed = 0;

static void setblobs(std::initializer_list<const char*> names, int nfam)
{
    g_nblobs = 0;
    for (const char* n : names) {
        snprintf(g_blobs[g_nblobs].name, sizeof g_blobs[0].name, "%s", n);
        g_nblobs++;
    }
    g_nfam = nfam;
}

struct Want {
    double      mhz;
    int         band;   // -1: refused, 0: free tuning
    const char* script; // free tuning: the script family
    u32         earfcn;
};

static void check(const char* set, const Want& r)
{
    u32 e = 0;
    double lo = 0;
    const FreeRange* R = 0;
    bool ok          = choose_route(r.mhz * 1e6, &e, &lo, &R);
    char got[96];
    if (!ok)
        snprintf(got, sizeof got, "REFUSED");
    else if (R)
        snprintf(got, sizeof got, "free %s", R->fam);
    else
        snprintf(got, sizeof got, "band %d earfcn %u", band_of_earfcn(e) ? band_of_earfcn(e)->num : -1, e);
    char want[96];
    if (r.band < 0)
        snprintf(want, sizeof want, "REFUSED");
    else if (r.band == 0)
        snprintf(want, sizeof want, "free %s", r.script);
    else
        snprintf(want, sizeof want, "band %d earfcn %u", r.band, r.earfcn);
    bool pass = !strcmp(got, want);
    printf("  %s %-18s %8.1f MHz -> %s%s\n", pass ? "ok  " : "FAIL", set, r.mhz, got, pass ? "" : "   (want)");
    if (!pass) {
        printf("       want: %s\n", want);
        g_failed++;
    }
}

int main()
{
    // The routes below are those of a board whose profile enables free tuning (FREE_ROUTES=1: the Wileyfox Swift, where
    // the ROUTES table was measured). Without that setting sdrd uses the hardware grid only (test_board_profile.cpp).
    {
        FILE* f = fopen("/tmp/routing_test_sdrd.conf", "w");
        fputs("FREE_ROUTES=1\n", f);
        fclose(f);
        g_sdrd_conf = "/tmp/routing_test_sdrd.conf";
    }
    printf("[1] every program (a custom build): all bands, all free ranges\n");
    setblobs({ "reg_read", "reg_write", "mem_alloc", "mcdma", "ccs_replay", "pll_calc", "nv_bands" }, 2);
    const Want full[] = { { 806, 20, 0, 6300 },    { 869, 27, 0, 9209 },     { 935, 8, 0, 3550 },
                           { 1842.5, 0, "b3", 0 },  { 1879, 0, "b3", 0 },      { 2140, 4, 0, 2250 },
                           { 2650, 7, 0, 3050 } };
    for (const Want& r : full) check("custom", r);
    int offered = 0, core = 0;
    for (int i = 0; i < NBANDS; i++) { offered += band_ok(BANDS[i].num); core += !BANDS[i].ext; }
    printf("  %s custom: every non-ext band offered (%d of %d; the ext ones need BANDS_ON)\n", offered == core ? "ok  " : "FAIL", offered, core);
    g_failed += offered != core;

    printf("[2] no nv_bands, ccs_replay present: factory bands only, the rest by script where one exists\n");
    setblobs({ "reg_read", "reg_write", "mem_alloc", "mcdma", "ccs_replay", "pll_calc" }, 2);
    const Want no_nv[] = { { 806, 20, 0, 6300 },   { 869, 0, "b20", 0 },      { 935, 0, "b20", 0 },
                            { 1842.5, 0, "b3", 0 }, { 1879, 0, "b3", 0 },      { 2140, 0, "b3", 0 },
                            { 2650, 7, 0, 3050 } };
    for (const Want& r : no_nv) check("no nv_bands", r);
    offered = 0;
    for (int i = 0; i < NBANDS; i++) offered += band_ok(BANDS[i].num);
    printf("  %s no nv_bands: bands 3, 7, 20 offered (%d bands)\n", offered == 3 ? "ok  " : "FAIL", offered);
    g_failed += offered != 3;

    printf("[3] neither (the stock image with only the stream's own programs)\n");
    setblobs({ "reg_read", "reg_write", "mem_alloc", "mcdma" }, 2);
    const Want bare[] = { { 806, 20, 0, 6300 },   { 869, -1, 0, 0 },          { 935, -1, 0, 0 },
                           { 1842.5, 3, 0, 1575 }, { 1879, 3, 0, 1940 },       { 2140, -1, 0, 0 },
                           { 2650, 7, 0, 3050 } };
    for (const Want& r : bare) check("stock bare", r);

    printf("\n%s\n", g_failed ? "FAILED" : "all routing checks passed");
    return g_failed ? 1 : 0;
}
