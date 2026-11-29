// FindCaveAll.java - find dead code in ANY analyzed firmware image (run with Ghidra headless, -postScript, after the
// analysis; see ../README.md, "The cave"). A Ghidra script for the Hexagon: the candidates it prints must still pass
// verify_cave.py (next to this file) before anything is written into them.
//
// Candidates of >= minSize contiguous bytes, per executable block:
//   (A) UNCALLED FUNCTION: a defined function with 0 callers and no reference (any type) to its entry or body from
//       outside the body;
//   (B) INTER-FUNCTION GAP: a run of addresses covered by no function body and with no reference into it (may be data
//       in code: literal pools, tables - not code at all; (A) is the kind to prefer).
// Args: [minSize hex, default 0xc00 = the thread's entry (1 KiB) plus the programs' scratch (2 KiB)].
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressSet;
import ghidra.program.model.address.AddressSpace;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionManager;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.symbol.Reference;
import ghidra.program.model.symbol.ReferenceManager;
import java.util.ArrayList;
import java.util.List;

public class FindCaveAll extends GhidraScript {
    AddressSpace space;
    ReferenceManager refmgr;

    boolean hasExternalRef(long lo, long hi) {
        for (long x = lo; x < hi; x++) {
            for (Reference r : refmgr.getReferencesTo(space.getAddress(x))) {
                long f = r.getFromAddress().getOffset() & 0xffffffffL;
                if (f < lo || f >= hi) return true;
            }
        }
        return false;
    }

    @Override
    public void run() throws Exception {
        String[] a = getScriptArgs();
        long minSize = a.length > 0 ? Long.decode(a[0]) : 0xc00L;
        space = currentProgram.getAddressFactory().getDefaultAddressSpace();
        refmgr = currentProgram.getReferenceManager();
        FunctionManager fm = currentProgram.getFunctionManager();
        for (MemoryBlock b : currentProgram.getMemory().getBlocks()) {
            if (!b.isExecute()) continue;
            long segLo = b.getStart().getOffset() & 0xffffffffL, segHi = (b.getEnd().getOffset() & 0xffffffffL) + 1;
            println(String.format("=== block %s %08x..%08x (%d B) ===", b.getName(), segLo, segHi, segHi - segLo));
            List<long[]> uncalled = new ArrayList<>();
            for (Function f : fm.getFunctions(true)) {
                long e = f.getEntryPoint().getOffset() & 0xffffffffL;
                if (e < segLo || e >= segHi) continue;
                long bodyLo = f.getBody().getMinAddress().getOffset() & 0xffffffffL;
                long bodyHi = (f.getBody().getMaxAddress().getOffset() & 0xffffffffL) + 1;
                if (bodyHi - bodyLo < minSize) continue;
                if (f.getCallingFunctions(monitor).size() != 0) continue;
                if (hasExternalRef(bodyLo, bodyHi)) continue;
                uncalled.add(new long[]{bodyLo, bodyHi, bodyHi - bodyLo});
            }
            uncalled.sort((x, y) -> Long.compare(y[2], x[2]));
            for (int i = 0; i < uncalled.size() && i < 20; i++) {
                long[] u = uncalled.get(i);
                println(String.format("  UNCALLED  %08x..%08x  %d B", u[0], u[1], u[2]));
            }
            println("=== uncalled candidates: " + uncalled.size() + " ===");
            AddressSet covered = new AddressSet();
            for (Function f : fm.getFunctions(true)) {
                long e = f.getEntryPoint().getOffset() & 0xffffffffL;
                if (e >= segLo && e < segHi) covered.add(f.getBody());
            }
            List<long[]> gaps = new ArrayList<>();
            long cur = segLo;
            while (cur < segHi) {
                if (covered.contains(space.getAddress(cur))) { cur++; continue; }
                long start = cur;
                while (cur < segHi && !covered.contains(space.getAddress(cur))) cur++;
                if (cur - start >= minSize && !hasExternalRef(start, cur)) gaps.add(new long[]{start, cur, cur - start});
            }
            gaps.sort((x, y) -> Long.compare(y[2], x[2]));
            for (int i = 0; i < gaps.size() && i < 20; i++) {
                long[] g = gaps.get(i);
                println(String.format("  GAP       %08x..%08x  %d B", g[0], g[1], g[2]));
            }
            println("=== gap candidates: " + gaps.size() + " ===");
        }
        println("=== DONE ===");
    }
}
