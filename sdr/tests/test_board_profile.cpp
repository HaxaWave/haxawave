// SPDX-FileCopyrightText: 2026 Piotr Krysik
// SPDX-License-Identifier: GPL-3.0-only
// Host test of the board profile logic of sdrd (no phone): which file is the profile of a board, what the defaults are
// without one, that sdrd.conf overrides it, and that FREE_ROUTES decides whether the tuning scripts are used.
//   g++ -std=c++11 -O1 -Wall -fno-exceptions -fno-rtti test_board_profile.cpp -o /tmp/test_board_profile && /tmp/test_board_profile
// sdrd.cpp is included whole (its main renamed): the functions under test are static.
#define main sdrd_main
#include "../sdrd.cpp"
#undef main

#include <sys/stat.h>

static int fails = 0;
static void check(bool c, const char* what)
{
    printf("  %s %s\n", c ? "ok  " : "FAIL", what);
    if (!c)
        fails++;
}
static void put(const char* path, const char* text, size_t n = 0)
{
    FILE* f = fopen(path, "wb");
    fwrite(text, 1, n ? n : strlen(text), f);
    fclose(f);
}
// every call looks again: the profile is found once per process, so the cache is reset by hand
static void reset_profile_cache() { /* board_profile() keeps a function-static: run each scenario in a child */ }

// one scenario in a child process (board_profile() caches its result for the life of the process)
static int scenario(const char* compat, const char* dir, const char* conf, bool with_ccs, double mhz, int* out_pins, int* out_free,
                    int* out_band, int* out_is_free, bool* out_found)
{
    int fd[2];
    if (pipe(fd))
        return -1;
    pid_t pid = fork();
    if (pid == 0) {
        g_dt_compat  = compat;
        g_boards_dir = dir;
        g_sdrd_conf  = conf;
        strcpy(g_blobs[0].name, "nv_bands"); // widens the band mask: band 8 is offered (the LG and the Wileyfox both have it)
        g_nblobs = 1;
        if (with_ccs) {
            strcpy(g_blobs[1].name, "ccs_replay");
            g_nblobs = 2;
            g_nfam   = 3;
        }
        int   r[5];
        r[0] = path_pins_enabled();
        r[1] = free_routes_enabled();
        u32              e  = 0;
        double           lo = 0;
        const FreeRange* R  = 0;
        bool             ok = choose_route(mhz * 1e6, &e, &lo, &R);
        const Band*      b  = (ok && !R) ? band_of_earfcn(e) : 0;
        r[2] = b ? b->num : 0;
        r[3] = R ? 1 : 0;
        r[4] = ok;
        (void)!write(fd[1], r, sizeof r);
        _exit(0);
    }
    int r[5] = { -1, -1, -1, -1, -1 };
    (void)!read(fd[0], r, sizeof r);
    int st;
    waitpid(pid, &st, 0);
    close(fd[0]);
    close(fd[1]);
    *out_pins = r[0]; *out_free = r[1]; *out_band = r[2]; *out_is_free = r[3]; *out_found = r[4] != 0;
    return 0;
}

int main()
{
    (void)reset_profile_cache;
    system("rm -rf /tmp/sdrd_boards_test && mkdir -p /tmp/sdrd_boards_test/boards");
    put("/tmp/sdrd_boards_test/boards/longcheer,l8150.conf", "# wileyfox\nPATH_PINS=1\nFREE_ROUTES=1\n");
    put("/tmp/sdrd_boards_test/boards/lg,c50.conf", "# lg\nPATH_PINS=0\nFREE_ROUTES=0\nBANDS_OFF=27\nBANDS_ON=1,2,3,4,5,7,8,12,17,20,25,26,28,30\n");
    // the DT "compatible" property: NUL separated strings, the board first, the SoC after it
    put("/tmp/sdrd_boards_test/compat_wileyfox", "longcheer,l8150\0qcom,msm8916\0", 30);
    put("/tmp/sdrd_boards_test/compat_lg", "lg,c50\0qcom,msm8916\0", 21);
    put("/tmp/sdrd_boards_test/boards/test,ext.conf", "# lg with the ext bands\nPATH_PINS=0\nFREE_ROUTES=0\nBANDS_OFF=27\nBANDS_ON=1,2,3,4,5,7,8,10,12,17,20,25,26,28,30\n");
    put("/tmp/sdrd_boards_test/compat_ext", "test,ext\0qcom,msm8916\0", 22);
    put("/tmp/sdrd_boards_test/compat_unknown", "acme,phone1\0qcom,msm8916\0", 26);
    put("/tmp/sdrd_boards_test/sdrd_empty.conf", "FIRMWARE=stock\nIDLE_ONLINE=0\n");
    put("/tmp/sdrd_boards_test/sdrd_override.conf", "FIRMWARE=stock\nPATH_PINS=1\nFREE_ROUTES=1\n");
    const char* B = "/tmp/sdrd_boards_test/boards";
    const char* E = "/tmp/sdrd_boards_test/sdrd_empty.conf";
    int p, f, band, isf;
    bool found;

    printf("[1] defaults and profiles\n");
    scenario("/tmp/sdrd_boards_test/compat_wileyfox", B, E, true, 1875.0, &p, &f, &band, &isf, &found);
    check(p == 1 && f == 1, "Wileyfox profile: PATH_PINS=1 FREE_ROUTES=1");
    scenario("/tmp/sdrd_boards_test/compat_lg", B, E, true, 1875.0, &p, &f, &band, &isf, &found);
    check(p == 0 && f == 0, "LG profile: PATH_PINS=0 FREE_ROUTES=0");
    scenario("/tmp/sdrd_boards_test/compat_unknown", B, E, true, 1875.0, &p, &f, &band, &isf, &found);
    check(p == 0 && f == 0, "unknown board (no profile): the SAFE defaults, both off");
    scenario("/nonexistent", B, E, true, 1875.0, &p, &f, &band, &isf, &found);
    check(p == 0 && f == 0, "no device tree: safe defaults");

    printf("[2] sdrd.conf overrides the profile, key by key\n");
    scenario("/tmp/sdrd_boards_test/compat_lg", B, "/tmp/sdrd_boards_test/sdrd_override.conf", true, 1875.0, &p, &f, &band, &isf, &found);
    check(p == 1 && f == 1, "LG profile + sdrd.conf PATH_PINS=1 FREE_ROUTES=1 -> on");

    printf("[3] the route of 1875 MHz (inside band 3, 1805 - 1879.9 MHz)\n");
    scenario("/tmp/sdrd_boards_test/compat_wileyfox", B, E, true, 1875.0, &p, &f, &band, &isf, &found);
    check(found && isf, "Wileyfox: the free-b3 tuning script (as measured on that board, unchanged)");
    scenario("/tmp/sdrd_boards_test/compat_lg", B, E, true, 1875.0, &p, &f, &band, &isf, &found);
    check(found && !isf && band == 3, "LG: the band 3 hardware grid (no tuning script)");
    scenario("/tmp/sdrd_boards_test/compat_unknown", B, E, true, 1875.0, &p, &f, &band, &isf, &found);
    check(found && !isf && band == 3, "unknown board: the band 3 hardware grid");

    printf("[4] a frequency outside every LTE band (1500 MHz): only a tuning script reaches it\n");
    scenario("/tmp/sdrd_boards_test/compat_wileyfox", B, E, true, 1500.0, &p, &f, &band, &isf, &found);
    check(found && isf, "Wileyfox: tunable with the script");
    scenario("/tmp/sdrd_boards_test/compat_lg", B, E, true, 1500.0, &p, &f, &band, &isf, &found);
    check(!found, "LG (FREE_ROUTES=0): TUNE fails cleanly instead of running a script");

    printf("[5] band 8 (935 MHz) is the hardware grid on every board\n");
    scenario("/tmp/sdrd_boards_test/compat_wileyfox", B, E, true, 935.0, &p, &f, &band, &isf, &found);
    check(found && !isf && band == 8, "Wileyfox 935 MHz: band 8");
    scenario("/tmp/sdrd_boards_test/compat_lg", B, E, true, 935.0, &p, &f, &band, &isf, &found);
    check(found && !isf && band == 8, "LG 935 MHz: band 8");

    printf("[6] 868 MHz: band 27 is off on the LG (it wedges the test mode there), on the Wileyfox it stays\n");
    scenario("/tmp/sdrd_boards_test/compat_wileyfox", B, E, true, 868.0, &p, &f, &band, &isf, &found);
    check(found && !isf && band == 27, "Wileyfox 868 MHz: band 27 (as measured on that board, unchanged)");
    scenario("/tmp/sdrd_boards_test/compat_lg", B, E, true, 868.0, &p, &f, &band, &isf, &found);
    check(found && !isf && band == 5, "LG 868 MHz: band 5 (edge channel; band 26 hears 30 dB less here), NOT band 27");
    printf("      LG 868 MHz -> band %d\n", band);
    scenario("/tmp/sdrd_boards_test/compat_lg", B, E, true, 862.0, &p, &f, &band, &isf, &found);
    check(found && band == 26, "LG 862 MHz: band 26 (nothing else reaches it)");
    scenario("/tmp/sdrd_boards_test/compat_unknown", B, E, true, 868.0, &p, &f, &band, &isf, &found);
    check(found && band == 27, "unknown board: nothing is switched off");

    printf("[7] bands marked ext (10, 12, 25, 30) need BANDS_ON; nothing else changes\n");
    scenario("/tmp/sdrd_boards_test/compat_wileyfox", B, E, true, 2355.0, &p, &f, &band, &isf, &found);
    check(!found || isf, "Wileyfox (no BANDS_ON): 2355 MHz is tuned by script (free route), not through band 30");
    scenario("/tmp/sdrd_boards_test/compat_lg", B, E, true, 2355.0, &p, &f, &band, &isf, &found);
    check(found && band == 30, "LG (BANDS_ON has 30): 2355 MHz -> band 30");
    scenario("/tmp/sdrd_boards_test/compat_ext", B, E, true, 2355.0, &p, &f, &band, &isf, &found);
    check(found && !isf && band == 30, "BANDS_ON with 30: 2355 MHz -> band 30");
    scenario("/tmp/sdrd_boards_test/compat_ext", B, E, true, 731.0, &p, &f, &band, &isf, &found);
    check(found && !isf && band == 12, "BANDS_ON with 12: 731 MHz -> band 12");
    scenario("/tmp/sdrd_boards_test/compat_wileyfox", B, E, true, 731.0, &p, &f, &band, &isf, &found);
    check(!found || band != 12, "Wileyfox: 731 MHz is not routed through band 12");
    scenario("/tmp/sdrd_boards_test/compat_unknown", B, E, true, 2355.0, &p, &f, &band, &isf, &found);
    check(!found, "unknown board: ext bands stay off");
    scenario("/tmp/sdrd_boards_test/compat_lg", B, E, true, 1850.0, &p, &f, &band, &isf, &found);
    check(found && band == 3, "LG: 1850 MHz still band 3");
    scenario("/tmp/sdrd_boards_test/compat_lg", B, E, true, 868.0, &p, &f, &band, &isf, &found);
    check(found && band == 5, "LG: 868 MHz band 5");

    printf("\n%s\n", fails ? "FAILED" : "ALL PASSED");
    return fails ? 1 : 0;
}
