#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
"""test_hotpatch_apply.py MANIFEST_DIR - host test of hotpatch-apply (no phone, no /dev/mem).

Runs the real script's functions against a simulated modem memory and a simulated worker thread:
manifest selection by the bytes in memory, the alive check (idle, inside a program, dead, stale state
file), the FTM launch flow end to end (deploy, trigger, verify, state file) and the --via-sandbox flow.
MANIFEST_DIR is a build directory of hotpatch/build.py (ftm_thread.json + the .bin files), e.g. the
stock one: the test only needs the files to be consistent.

    python3 hotpatch/test_hotpatch_apply.py /path/to/build
"""
import importlib.machinery, importlib.util, json, os, struct, sys, tempfile, types

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hotpatch-apply")
loader = importlib.machinery.SourceFileLoader("hotpatch_apply", SRC)
spec = importlib.util.spec_from_loader("hotpatch_apply", loader)
hp = importlib.util.module_from_spec(spec)
loader.exec_module(hp)

BUILD = sys.argv[1]
BASE_PA = 0x8E800000            # the mpss carve-out base of the phone
REGION_PA = 0x94000000
IAT_BASE = 0x08600F54
MODEM_GEN = 123456789
failures = []


def check(cond, what):
    print("  %s %s" % ("ok  " if cond else "FAIL", what))
    if not cond:
        failures.append(what)


class Sim:
    """Modem memory (a dict of byte strings, word granular), the worker thread and the rf_sandbox task."""
    def __init__(self, m, d):
        self.mem, self.m, self.d = {}, m, d
        self.thread = "dead"      # dead | idle | program
        self.counter = 0
        self.seq = self.ack = 0
        self.sandbox_seq = self.sandbox_ack = 0
        self.restart_calls = 0
        self.trigger_calls = 0
        self.modem = "running"
        self.gen = MODEM_GEN

    # memory
    def pread(self, fd, n, pa):
        out = b""
        for a in range(pa, pa + n, 4):
            if a not in self.mem:
                raise OSError("simulated SIGBUS at %#x" % a)
            out += self.mem[a][: n - (a - pa)]
        return out

    def pwrite(self, fd, data, pa):
        for k in range(0, len(data), 4):
            w = data[k:k + 4]
            self.mem[pa + k] = w + b"\0" * (4 - len(w))
        self.tick()
        return len(data)

    def rd(self, pa):
        return struct.unpack("<I", self.pread(0, 4, pa))[0]

    def put(self, pa, *words):
        self.pwrite(0, struct.pack("<%dI" % len(words), *words), pa)

    def load_firmware(self):
        """The original firmware: its own bytes at the handler and the cave (the manifest's snapshot)."""
        for key in ("ftm_common_get_thermistor_read", "ftm_common_get_aclr"):
            r = self.m["resolved"][key]
            data = bytes.fromhex(r["orig32"])
            for k in range(0, len(data), 4):
                self.mem[hp.phys(r["va"] + k, BASE_PA)] = data[k:k + 4]
        for a in range(REGION_PA, REGION_PA + 0x60, 4):
            self.mem[a] = b"\0" * 4
        for a in range(IAT_BASE, IAT_BASE + 40, 4):
            self.mem[a] = b"\0" * 4

    def start_thread(self):
        """What hotpatch_entry does: map the region, write the header and the ctrl block."""
        th = self.m["thread"]
        self.put(REGION_PA, int(th["disc_magic64"], 16) & 0xffffffff, int(th["disc_magic64"], 16) >> 32,
                 REGION_PA + hp.CTRL_OFF, int(th["scratch"], 16), 1, 0)
        self.put(REGION_PA + hp.CTRL_OFF, hp.CTRL_MAGIC, 0, 0)
        self.thread, self.counter, self.seq, self.ack = "idle", 0, 0, 0

    def kill_thread(self):
        self.thread = "dead"

    # called after every write: the thread and the sandbox task react to a new seq
    def tick(self):
        if self.thread != "dead":
            self.tick_thread()
        if getattr(self, "sandbox_ctrl", 0) and self.sandbox_seq != self.sandbox_ack:
            self.sandbox_ack = self.sandbox_seq
            c = self.sandbox_ctrl
            self.put(c + 0x1C, 0)  # qurt_thread_create rc
            self.put(c + 0x18, hp.STATUS_DONE)
            self.put(c + 8, self.sandbox_ack)
            self.start_thread()

    def tick_thread(self):
        self.counter += 1
        self.mem[REGION_PA + hp.COUNTER_OFF] = struct.pack("<I", self.counter)
        ctrl = REGION_PA + hp.CTRL_OFF
        seq = self.rd(ctrl + 4)
        if seq != self.ack:
            self.seq = self.ack = seq
            fn = self.rd(ctrl + 0x10)
            lo = int(self.m["thread"]["scratch"], 16)
            ok = lo <= fn < lo + self.m["thread"]["scratch_bytes"]   # only the scratch may be called
            self.put(ctrl + 0x1C, 0x5A5A if ok else 0xE0000001)       # the test program returns 0x5A5A
            self.put(ctrl + 0x18, hp.STATUS_DONE)                     # status, then the ack (word 2)
            self.put(ctrl + 8, seq)

    # the rf_sandbox task's table and ctrl block (for --via-sandbox)
    def start_sandbox(self):
        self.sandbox_ctrl = hp.phys(0xC3000000, BASE_PA)
        scratch_va = 0xC3001000
        for a in range(hp.phys(0xC3000000, BASE_PA), hp.phys(0xC3000000, BASE_PA) + 0x60, 4):
            self.mem[a] = b"\0" * 4
        for a in range(hp.phys(scratch_va, BASE_PA), hp.phys(scratch_va, BASE_PA) + 0x800, 4):
            self.mem[a] = b"\0" * 4
        self.put(hp.SBFR_TABLE, hp.SBFR_MAGIC, 1, 0xC3000000, scratch_va, 0xC3002000)
        self.put(self.sandbox_ctrl, hp.CTRL_MAGIC, 0, 0)
        self.sandbox_ctrl = hp.phys(0xC3000000, BASE_PA)

    def sandbox_cmd_seen(self, pa, v):
        if pa == getattr(self, "sandbox_ctrl", 0) + 4:
            self.sandbox_seq = v


def install(sim, state_file):
    """Replace everything that touches the phone with the simulation."""
    def read_mem(pa, n):
        # an idle thread advances its counter about every 4 ms (entry.c's poll loop): so does the simulation
        # whenever the counter is looked at; inside a program ("program") the counter stands still
        if pa == REGION_PA + hp.COUNTER_OFF and sim.thread == "idle":
            sim.counter += 1
            sim.mem[pa] = struct.pack("<I", sim.counter)
        return sim.pread(0, n, pa) if all(pa + k in sim.mem for k in range(0, n, 4)) else None
    hp.read_mem = read_mem
    real_pwrite = sim.pwrite
    def pwrite(fd, data, pa):
        if len(data) == 4:
            sim.sandbox_cmd_seen(pa, struct.unpack("<I", data)[0])
        return real_pwrite(fd, data, pa)
    hp.os.pread, hp.os.pwrite, hp.os.open, hp.os.close = sim.pread, pwrite, (lambda *a: 3), (lambda fd: None)
    hp.modem_base_pa = lambda: BASE_PA
    hp.modem_state = lambda: sim.modem
    hp.modem_generation = lambda: sim.gen
    hp.modem_restart = lambda keep_service=False: setattr(sim, "restart_calls", sim.restart_calls + 1)
    hp.trigger = lambda: (setattr(sim, "trigger_calls", sim.trigger_calls + 1), sim.start_thread())
    hp.subprocess.run = lambda *a, **k: types.SimpleNamespace(returncode=0)
    hp.state_path = lambda m: state_file
    hp.manifest_dirs_real = hp.manifest_dirs
    sim.dirs = [os.path.join(tempfile.gettempdir(), "hotpatch_test", "a")]  # one firmware installed
    hp.manifest_dirs = lambda hint: hp.manifest_dirs_real(hint) if hint else list(sim.dirs)
    fake_dt(BASE_PA, 0x6000000)  # the phone's device tree: the mpss reservation (88 MiB image + the 8 MiB window)
    if os.path.exists(state_file):
        os.remove(state_file)


def fake_dt(base, size):
    """A device tree with one no-map reservation (mpss@base) for check_region_reserved()."""
    # a fresh directory each time: the test replaces os.open & co. globally, so nothing could be removed (shutil.rmtree)
    root = tempfile.mkdtemp(prefix="hotpatch_test_dt")
    node = os.path.join(root, "mpss@%x" % base)
    os.makedirs(node)
    open(os.path.join(node, "reg"), "wb").write(struct.pack(">QQ", base, size))
    open(os.path.join(node, "no-map"), "wb").close()
    hp.DT_RESERVED = root


def run(sim, *argv):
    """Run hotpatch-apply's main() with these arguments; its exit code (its output goes to the log)."""
    sys.argv = ["hotpatch-apply", *argv]
    print("      $ hotpatch-apply %s" % " ".join(argv))
    try:
        hp.main()
        return 0
    except SystemExit as e:
        if isinstance(e.code, str):
            print("      exit: " + e.code.replace("\n", "\n      "))
        return e.code if isinstance(e.code, int) else 1


def main():
    fake_dt(BASE_PA, 0x6000000)       # the window comes from the device tree, as in the tool
    m = hp.load_manifest(BUILD)
    th = m["thread"]
    th["state_file"] = os.path.join(tempfile.gettempdir(), "hotpatch_test_state")
    d1 = os.path.join(tempfile.gettempdir(), "hotpatch_test", "a")
    d2 = os.path.join(tempfile.gettempdir(), "hotpatch_test", "b")
    for d in (d1, d2):
        os.makedirs(d, exist_ok=True)
        for f in ("ftm_thread.json", "ftm_thread_entry.bin", "ftm_thread_stub.bin", "ftm_trampoline.bin", "test_program.bin"):
            open(os.path.join(d, f), "wb").write(open(os.path.join(BUILD, f), "rb").read())
    sim = Sim(m, d1)
    install(sim, th["state_file"])

    print("[1] a fresh modem: the firmware's own bytes at the handler and the cave")
    sim.load_firmware()
    d, mm, state = hp.select_manifest(None, BASE_PA)
    check(state == "original" and os.path.realpath(d) == os.path.realpath(d1), "select_manifest without --dir: the one manifest, original")
    check(hp.is_alive(d1, m) is False, "is_alive: nothing at the region -> not running")
    rc = run(sim, "--dir", d1, "--check")
    check(rc == 1, "--check on a fresh modem: exit 1")
    rc = run(sim, "--dir", d1, "--dry-run")
    check(rc == 0 and sim.restart_calls == 0 and hp.read_state(m) is None, "--dry-run writes nothing, restarts nothing")

    print("[2] the FTM launch: deploy (entry, stub, region, IAT), trigger, verify, state file")
    sim.put(REGION_PA + int(th["ring_off"], 16), 0x32534843, 1)   # a copy program's block left by a dead modem
    rc = run(sim, "--dir", d1, "--keep-service")
    check(rc == 0, "apply: exit 0")
    check(sim.rd(REGION_PA + int(th["ring_off"], 16)) == 0, "the dead copy program's block magic is cleared")
    r, b = m["resolved"], m["built"]
    entry = open(os.path.join(d1, "ftm_thread_entry.bin"), "rb").read()
    stub = open(os.path.join(d1, "ftm_thread_stub.bin"), "rb").read()
    check(sim.pread(0, len(entry), hp.phys(b["entry"]["va"], BASE_PA)) == entry, "entry written at the cave")
    check(sim.pread(0, len(stub), hp.phys(b["stub"]["va"], BASE_PA)) == stub, "stub written at the handler")
    check(sim.rd(int(th["map_pa_word"], 16)) == REGION_PA, "region PA published in the IMEM mailbox")
    words = [sim.rd(IAT_BASE + 4 * e["slot"]) for e in m["iat"]["entries"]]
    check(words == [e["va"] for e in m["iat"]["entries"]], "IAT written from the manifest (%d slots)" % len(words))
    st = hp.read_state(m)
    check(st is not None and st["ctrl_pa"] == REGION_PA + 0x20 and st["scratch_va"] == int(th["scratch"], 16)
          and st["launcher"] == "ftm" and st["gen"] == MODEM_GEN and st["ring_off"] == int(th["ring_off"], 16)
          and isinstance(st["region_pa"], int), "state file: ctrl_pa, scratch_va, launcher, gen, region (bare integers)")
    check(sim.restart_calls == 1 and sim.trigger_calls == 1, "one modem restart, one FTM trigger")
    d, mm, state = hp.select_manifest(None, BASE_PA)
    check(state == "patched", "select_manifest after the launch: patched")
    rc = run(sim, "--dir", d1, "--check")
    check(rc == 0, "--check: running (exit 0)")
    rc = run(sim, "--dir", d1, "--keep-service")
    check(rc == 0 and sim.restart_calls == 1, "second apply: already running, no restart")

    print("[3] the alive check while a stream runs: the thread sits in the copy program, the counter is frozen")
    ctrl = REGION_PA + hp.CTRL_OFF
    sim.thread = "dead"   # no more counter movement ...
    sim.put(ctrl + 0x18, hp.STATUS_IDLE, 0)   # ... but status IDLE ...
    sim.seq = sim.ack = sim.rd(ctrl + 4)
    sim.put(ctrl + 4, sim.seq + 1)            # ... with a seq that is not acked: a program is running
    sim.thread = "program"
    rc = run(sim, "--dir", d1, "--check")
    check(rc == 0, "--check: running (program running, state file of this boot)")
    sim.put(ctrl + 0x18, hp.STATUS_DONE, 0)
    sim.put(ctrl + 8, sim.rd(ctrl + 4))
    sim.thread = "dead"
    rc = run(sim, "--dir", d1, "--check")
    check(rc == 1, "--check: thread dead (counter frozen, no program) -> not running")
    sim.gen += 1  # the modem restarted; the block in DDR still looks like a thread inside a program
    sim.put(ctrl + 0x18, hp.STATUS_IDLE, 0)
    sim.put(ctrl + 4, sim.rd(ctrl + 4) + 1)
    sim.thread = "stale"
    rc = run(sim, "--dir", d1, "--check")
    check(rc == 1, "--check: a stale block of an earlier boot that looks mid-program -> not running")
    if os.path.exists(th["state_file"]):
        os.remove(th["state_file"])
    sim.thread = "idle"
    rc = run(sim, "--dir", d1, "--check")
    check(rc == 0 and hp.read_state(m) is None, "no state file, but the header is alive (counter moves): --check passes, writes nothing")
    rc = run(sim, "--dir", d1, "--keep-service")
    check(rc == 0 and hp.read_state(m) is not None and sim.restart_calls == 1, "apply: already running, the state file is rewritten, no restart")
    check(hp.read_state(m)["gen"] == sim.gen, "the rewritten state file carries the current boot")

    print("[4] two manifests in memory: selection")
    sim.dirs.append(d2)  # a second copy of the same manifest: two match the firmware
    d, mm, state = hp.select_manifest(None, BASE_PA)
    check(os.path.realpath(d) == os.path.realpath(d1), "with a state file of this boot the manifest that launched the thread wins")
    os.remove(th["state_file"])
    try:
        hp.select_manifest(None, BASE_PA)
        check(False, "two manifests, no state file: refuses")
    except SystemExit as e:
        check("keep one per firmware" in str(e), "two manifests, no state file: refuses (%s)" % str(e)[:60])
    # a manifest of another firmware (its snapshot of the handler differs), on an unpatched modem
    m2 = json.load(open(os.path.join(d2, "ftm_thread.json")))
    m2["resolved"]["ftm_common_get_thermistor_read"]["orig32"] = "00" * 32
    json.dump(m2, open(os.path.join(d2, "ftm_thread.json"), "w"))
    sim.load_firmware()
    d, mm, state = hp.select_manifest(None, BASE_PA)
    check(state == "original" and os.path.realpath(d) == os.path.realpath(d1), "a manifest of another firmware is skipped")
    open(os.path.join(d2, "ftm_thread.json"), "wb").write(open(os.path.join(BUILD, "ftm_thread.json"), "rb").read())
    sim.dirs = [d1]

    print("[5] --via-sandbox: no restart, the sandbox task runs the trampoline")
    sim.load_firmware()             # a fresh boot: original firmware
    sim.thread = "dead"
    sim.sandbox_seq = sim.sandbox_ack = 0
    rc = run(sim, "--dir", d1, "--via-sandbox", "--keep-service")
    check(rc == 1 and sim.restart_calls == 1, "without an rf_sandbox task: refused, nothing restarted")
    sim.start_sandbox()
    rc = run(sim, "--dir", d1, "--via-sandbox", "--keep-service")
    check(rc == 0 and sim.restart_calls == 1 and sim.trigger_calls == 1, "launched: no modem restart, no FTM trigger")
    check(sim.pread(0, 32, hp.phys(b["stub"]["va"], BASE_PA)) == bytes.fromhex(r["ftm_common_get_thermistor_read"]["orig32"]),
          "the FTM handler is untouched")
    tr = open(os.path.join(d1, "ftm_trampoline.bin"), "rb").read()
    check(sim.pread(0, len(tr), hp.phys(0xC3001000, BASE_PA)) == tr, "trampoline written into the sandbox scratch")
    st = hp.read_state(m)
    check(st["launcher"] == "sandbox", "state file: launcher sandbox")
    d, mm, state = hp.select_manifest(None, BASE_PA)
    check(state == "sandbox", "select_manifest: entry in the cave, handler original -> sandbox")

    print("[6] --dir with a manifest of another firmware")
    m2 = json.load(open(os.path.join(d2, "ftm_thread.json")))
    m2["resolved"]["ftm_common_get_thermistor_read"]["orig32"] = "00" * 32
    json.dump(m2, open(os.path.join(d2, "ftm_thread.json"), "w"))
    try:
        hp.select_manifest(d2, BASE_PA)
        d, mm, state = hp.select_manifest(d2, BASE_PA)
        check(state is None, "--dir: the mismatch is reported, not fatal here")
    except SystemExit as e:
        check(False, "unexpected exit %s" % e)
    rc = run(sim, "--dir", d2, "--keep-service")
    check(rc == 1, "apply with --dir of a non-matching manifest: refuses")

    print("[7] --no-restart: a caller that has just restarted the modem itself")
    sim.load_firmware()
    if os.path.exists(th["state_file"]):
        os.remove(th["state_file"])
    sim.thread = "dead"
    restarts = sim.restart_calls
    rc = run(sim, "--dir", d1, "--no-restart", "--keep-service")
    check(rc == 0 and sim.restart_calls == restarts and hp.read_state(m) is not None,
          "deployed and verified without a modem restart; state file written")
    sim.modem = "offline"
    rc = run(sim, "--dir", d1, "--no-restart", "--keep-service")
    check(rc == 1, "modem not running: refuses")
    sim.modem = "running"

    print("[8] the window must lie in a no-map reservation of the device tree (it was ordinary RAM on the LG: 0x94000000)")
    check(hp.check_region_reserved(0x94000000, 0x400000).startswith("mpss@"),
          "the Wileyfox window (mpss base + 88 MiB) is inside the reservation")
    fake_dt(0x86800000, 0x6000000)  # the LG: mpss@86800000, 96 MiB, ends at 0x8c800000
    check(hp.check_region_reserved(0x8C000000, 0x400000).startswith("mpss@"),
          "the LG window 0x8c000000 is inside the LG's reservation")
    try:
        hp.check_region_reserved(0x94000000, 0x400000)
        check(False, "the Wileyfox window on the LG's tree: must be refused")
    except SystemExit as e:
        check("not inside a no-map reserved-memory node" in str(e.code), "0x94000000 on the LG: refused with the reason")
    try:
        hp.check_region_reserved(0x8C600000, 0x400000)  # starts inside, ends past the reservation
        check(False, "a window that sticks out of the reservation: must be refused")
    except SystemExit:
        check(True, "a window that sticks out of the reservation is refused")
    hp.DT_RESERVED = "/nonexistent"
    try:
        hp.check_region_reserved(0x8C000000, 0x400000)
        check(False, "no device tree: must be refused")
    except SystemExit:
        check(True, "no reserved-memory in the device tree: refused")
    fake_dt(BASE_PA, 0x6000000)

    print("[9] the window is derived from the device tree (nothing board specific in the manifest)")
    fake_dt(0x8E800000, 0x6000000)
    check(hp.dt_window() == 0x94000000, "Wileyfox tree (mpss@8e800000, 96 MiB) -> window 0x94000000")
    fake_dt(0x86800000, 0x6000000)
    check(hp.dt_window() == 0x8C000000, "LG tree (mpss@86800000, 96 MiB) -> window 0x8c000000")
    fake_dt(0x86800000, 0x4A00000)
    try:
        hp.dt_window()
        check(False, "a 74 MiB reservation: must give no window")
    except hp.WindowError as e:
        check("96 MiB" in str(e), "a 74 MiB reservation gives no window (the image would reach into it)")
    hp.DT_RESERVED = "/nonexistent"
    try:
        hp.dt_window()
        check(False, "no device tree: must give no window")
    except hp.WindowError:
        check(True, "no mpss node: no window")
    # an old manifest has the window address baked into its thread: it must match this board, else it is refused
    fake_dt(0x86800000, 0x6000000)
    old = os.path.join(tempfile.gettempdir(), "hotpatch_test", "old")
    new = os.path.join(tempfile.gettempdir(), "hotpatch_test", "new")
    for d, drop in ((old, False), (new, True)):
        os.makedirs(d, exist_ok=True)
        for f in ("ftm_thread.json", "ftm_thread_entry.bin", "ftm_thread_stub.bin", "ftm_trampoline.bin", "test_program.bin"):
            open(os.path.join(d, f), "wb").write(open(os.path.join(BUILD, f), "rb").read())
        j = json.load(open(os.path.join(d, "ftm_thread.json")))
        j["thread"]["map_va"] = j["thread"]["region_pa"] = "0x94000000"  # a Wileyfox-era manifest
        if drop:
            del j["thread"]["map_va"], j["thread"]["region_pa"]            # a manifest of the new format
        json.dump(j, open(os.path.join(d, "ftm_thread.json"), "w"))
    mo = hp.load_manifest(old)
    check("rebuild" in mo["thread"].get("window_error", ""),
          "an old manifest with 0x94000000 baked in is marked unusable on the LG, with the way out")
    # the regression found on the phone: an unusable manifest of ANOTHER firmware must not stop the selection of the right one
    oth = os.path.join(tempfile.gettempdir(), "hotpatch_test", "other")  # the manifest of ANOTHER firmware (old format)
    os.makedirs(oth, exist_ok=True)
    for f in ("ftm_thread.json", "ftm_thread_entry.bin", "ftm_thread_stub.bin", "ftm_trampoline.bin", "test_program.bin"):
        open(os.path.join(oth, f), "wb").write(open(os.path.join(old, f), "rb").read())
    jo = json.load(open(os.path.join(oth, "ftm_thread.json")))
    for k in ("ftm_common_get_thermistor_read", "ftm_common_get_aclr"):
        jo["resolved"][k]["orig32"] = "00" * 32          # other bytes at those addresses: not the firmware in memory
    json.dump(jo, open(os.path.join(oth, "ftm_thread.json"), "w"))
    sim.dirs = [oth, d1]
    sim.load_firmware()
    try:
        d, mm2, st = hp.select_manifest(None, BASE_PA)
        check(os.path.realpath(d) == os.path.realpath(d1), "an unusable manifest of another firmware does not block the selection")
    except SystemExit as e:
        check(False, "select_manifest exited because of another firmware's manifest: %s" % e)
    sim.dirs = [d1]
    # ... but when it IS the selected one, the tool refuses with that reason
    rc = run(sim, "--dir", old, "--check")
    check(rc != 0, "the selected manifest has the wrong window for this board: refused")
    mm = hp.load_manifest(new)
    check(mm["thread"]["region_pa"] == "0x8c000000" and mm["thread"]["map_va"] == "0x8c000000",
          "a new-format manifest gets the LG's window from the device tree")
    fake_dt(0x8E800000, 0x6000000)
    check(hp.load_manifest(old)["thread"]["region_pa"] == "0x94000000", "the same old manifest is fine on the Wileyfox")

    print("[10] --probe: a read-only report, with a verdict")
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = hp.probe()
    out = buf.getvalue()
    check("thread window" in out and "0x94000000..0x94800000" in out, "probe reports the derived window")
    check("verdict:" in out and rc in (0, 1), "probe ends with a verdict")
    check("TODO:" in out or rc == 0, "probe lists what is missing (here: the test env has no real board)")
    fake_dt(BASE_PA, 0x6000000)

    print("\n%s" % ("ALL PASSED" if not failures else "FAILED: %s" % failures))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
