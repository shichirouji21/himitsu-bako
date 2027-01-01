"""Command line of the black-box harness.

  python3 -I -B main.py --rec R --python P --age-dir A [--fzf-dir F]
      --work DIR [--baseline BIN] [--port BIN] [--substitute BIN] [--only REGEX]... [--jobs N]
      [--report FILE] [--keep] [--list]

Every run is class S (docs/contract.md, Test safety) unless a scenario says otherwise and the
harness runs inside an isolated build that passed SAFE-9.
"""

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Paths may hold any bytes: never let printing them end the run.
sys.stdout.reconfigure(errors="backslashreplace")
sys.stderr.reconfigure(errors="backslashreplace")

from hbh import compare, core, expect, fixtures, sandbox  # noqa: E402
from hbh.catalogue import load_all  # noqa: E402

MACHINE = "darwin" if sys.platform == "darwin" else "linux"


def jsonable(x):
    if isinstance(x, bytes):
        return x.decode("utf-8", "backslashreplace")
    if isinstance(x, dict):
        return {jsonable(k) if isinstance(k, bytes) else k: jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    return x


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rec", required=True)
    ap.add_argument("--python", required=True)
    ap.add_argument("--age-dir", required=True)
    ap.add_argument("--fzf-dir")
    ap.add_argument("--strace", help="strace, for traced scenarios (class I only)")
    ap.add_argument("--baseline")
    ap.add_argument("--port")
    ap.add_argument("--substitute", help="the macOS form with a stand-in for the Secure Enclave (nix/substitute.nix), never the product")
    ap.add_argument("--libc", choices=sorted(expect.ELOOP), default="system",
                    help="the C library of the --port binary, whose words for a system error it prints (D8)")
    ap.add_argument("--work", required=True)
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--skip", action="append", default=[])
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--report")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--class-i", action="store_true", help="isolated build: run SAFE-9 first and allow class-I scenarios")
    ap.add_argument("--compare", action="store_true",
                    help="E3: run baseline and port on each scenario at one root path and compare every field")
    ap.add_argument("--allowances", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "allowances.json"))
    a = ap.parse_args()

    if a.class_i:
        sandbox.safe9_check()
    expect.PORT_LIBC = a.libc

    scenarios = load_all()
    sel = [s for s in scenarios
           if (not a.only or any(re.search(p, s.name) for p in a.only))
           and not any(re.search(p, s.name) for p in a.skip)
           and MACHINE in s.machines
           and ("class_i" not in s.tags or a.class_i)
           and ("trace" not in s.tags or a.strace)]  # traced scenarios run where strace is given
    if a.list:
        for s in sel:
            print(s.name, ",".join(s.tags))
        return 0

    for b in (a.baseline, a.port, a.substitute):
        if b:  # noqa: SIM102
            with open(b, "rb") as f:
                if b"makeCWrapper" in f.read():
                    # SAFE-5: a wrapped binary puts real tools ahead of every substitute.
                    print("refusing %s: it is a wrapper, the harness runs unwrapped executables only" % b)
                    return 2
    for b, stand_in in ((a.port, False), (a.substitute, True)):
        # A result of the stand-in is never one of the product, nor the other way round.
        if b and (fixtures.STAND_IN in open(b, "rb").read()) != stand_in:
            print("refusing %s: it %s the stand-in for the Secure Enclave" % (b, "lacks" if stand_in else "has"))
            return 2
    tools = sandbox.Tools(rec=a.rec, python=a.python, age_dir=a.age_dir, fzf_dir=a.fzf_dir, strace=a.strace)
    os.makedirs(a.work, mode=0o700, exist_ok=True)
    work = sandbox.invocation_dir(a.work, 'main')  # one work directory per invocation
    ident = fixtures.new_identity(tools)
    other = fixtures.new_identity(tools)

    if a.compare:
        if not (a.baseline and a.port):
            print("--compare needs both --baseline and --port (E3 fails without the baseline)")
            return 1
        return run_compare(a, sel, tools, work, ident, other)

    sides = [(n, b) for n, b in (("baseline", a.baseline), ("port", a.port), ("protected", a.substitute)) if b]
    if a.baseline and a.port:
        # E4: scenarios that use both binaries, call by call.
        sides.append(("interop", {"baseline": a.baseline, "port": a.port}))
    jobs = [(s, n, b) for s in sel for n, b in sides if n in s.sides]
    # B1: a run in which nothing ran, or a selected scenario that no given binary can run, fails.
    unrunnable = [s.name for s in sel if not any(n in s.sides for n, _ in sides)]
    if not sel or not jobs:
        print("no scenario selected for the given binaries (%d selected, %d runnable)" % (len(sel), len(jobs)))
        return 1
    t0 = time.monotonic()

    def go(job):
        s, n, b = job
        return core.run_scenario(s, n, b, tools, os.path.join(work, n), ident, other, keep=a.keep)

    for n, _ in sides:
        os.makedirs(os.path.join(work, n), mode=0o700, exist_ok=True)
    serial = [j for j in jobs if "serial" in j[0].tags]
    parallel = [j for j in jobs if "serial" not in j[0].tags]
    results = []
    with ThreadPoolExecutor(max(1, a.jobs)) as pool:
        results.extend(pool.map(go, parallel))
    results.extend(map(go, serial))

    failed = 0
    for r in results:
        ok = not r.failures and not r.error
        failed += not ok
        print("%-4s %-8s %-60s %5.2fs" % ("ok" if ok else "FAIL", r.side, r.scenario, r.seconds))
        for f in r.failures:
            print("       - " + f)
        if r.error:
            print("       ! " + r.error.strip().replace("\n", "\n         "))
    for side_name, _ in sides:
        failed += c1_counts([r for r in results if r.side == side_name], a.only)
    cl4_report(results)
    sweeps = {r.scenario: r.observations[0]["exit_sweep"] for r in results
              if r.observations and "exit_sweep" in r.observations[0]}
    for name, c in sorted(sweeps.items()):
        print("exit sweep %-26s by the signal %3d, after the end %3d; still caught when sent: before the command's own end %3d, at it %3d, lost there %d (machine %s)"
              % (name, c["by-signal"], c["ended-before"], c["caught-before"], c["at-end"], len(c["lost"]), MACHINE))
        for x in c["lost"]:
            print("  lost at the command's own end (C2): %s %s" % (name, x))
    needed = {r.scenario: r.observations[0]["handoff_reveals"] for r in results
              if r.observations and "handoff_reveals" in r.observations[0]}
    if needed:
        print("handoff met: %d cases, %d at the first reveal%s (machine %s)" % (len(needed), sum(n == 1 for n in needed.values()),
              "".join("; %s needed %s" % x for x in sorted(needed.items()) if x[1] != 1), MACHINE))
    for r in results:
        if r.observations and "startup_outcomes" in r.observations[0]:
            c = r.observations[0]["startup_outcomes"]
            print("D18 witness %-30s ended by the signal %d, D18's outcome %d (machine %s)"
                  % (r.scenario, c["signal"], c["runtime-252"], MACHINE))
    failed += l4_spread(results)
    for name in unrunnable:
        if a.only:
            # Explicitly requested, and no binary given for any of its sides.
            print("FAIL %-8s %-60s no binary given for its sides" % ("-", name))
            failed += 1
        else:
            print("not selected %-60s (no binary given for its sides)" % name)
    print("%d scenario runs, %d failed, %.1fs, machine %s" % (len(results), failed, time.monotonic() - t0, MACHINE))
    if a.report:
        with open(a.report, "w") as f:
            json.dump(jsonable([{
                "scenario": r.scenario, "side": r.side, "ok": not r.failures and not r.error,
                "failures": r.failures, "error": r.error, "seconds": r.seconds,
                "observations": [{k: v for k, v in o.items() if k != "tree"} for o in r.observations],
            } for r in results]), f, indent=1)
    return 1 if failed else 0


def l4_spread(outcomes) -> int:
    """The random series' spread over the stages, classified from each
    case's own observation; with the whole series run, a stage never hit fails."""
    from hbh.catalogue import lifetime
    rows = [(r.scenario, o["l4_stage"], o.get("l4_aim", "")) for r in outcomes for o in r.observations if "l4_stage" in o]
    if not rows:
        return 0
    counts = {s: 0 for s in lifetime.STAGES}
    for _, stage, _ in rows:
        counts[stage] = counts.get(stage, 0) + 1
    for name, stage, aim in sorted(rows):
        print("series %-16s %-18s %s" % (name, stage, aim))
    print("series spread: " + ", ".join("%s %d" % (s, n) for s, n in counts.items()) + " (machine %s)" % MACHINE)
    late = sorted("%s (%s)" % (r.scenario, o["lost_at_own_end"]) for r in outcomes for o in r.observations if o.get("lost_at_own_end"))
    print(("series: %d signals lost at the command's own end (C2) %s" % (len(late), "; ".join(late))).rstrip())
    cut = sorted(r.scenario for r in outcomes for o in r.observations if o.get("d18_cut_short"))
    print(("series: %d of D18's exits ended by the second signal %s" % (len(cut), " ".join(cut))).rstrip())
    by_second = sorted(r.scenario for r in outcomes for o in r.observations if o.get("by_second"))
    print(("series: %d commands ended by the second of two signals, the first still pending %s" % (len(by_second), " ".join(by_second))).rstrip())
    whole = len({r.scenario for r in outcomes if r.scenario.startswith("lt-random-")}) == lifetime.CASES
    missing = [s for s in lifetime.STAGES if counts[s] == 0]
    if whole and (missing or counts.get("unclassified")):
        print("FAIL series: stages never hit: %s; unclassified: %d" % (missing, counts.get("unclassified", 0)))
        return 1
    return 0


def cl4_report(outcomes):
    """E8: CL4's measured times from a cleaner's deadline to its end, and the worst."""
    rows = [(r.scenario, o["cl4_after_deadline"]) for r in outcomes for o in r.observations if "cl4_after_deadline" in o]
    if rows:
        for name, t in sorted(rows):
            print("CL4 measured %-40s %6.3f s after the deadline" % (name, t))
        print("CL4 worst case %.3f s (ceiling 10 s), machine %s" % (max(t for _, t in rows), MACHINE))


def c1_counts(outcomes, only) -> int:
    """E3's generator report: generated cases per C1 class (from the side's
    own classification); in a full run a class with no case fails it."""
    from hbh.catalogue import c1gen
    counts = {c: 0 for c in c1gen.CLASSES}
    seen = False
    for r in outcomes:
        for o in r.observations:
            if "c1_class" in o:
                seen = True
                counts[o["c1_class"] or "unclassified"] = counts.get(o["c1_class"] or "unclassified", 0) + 1
    if not seen:
        return 0
    print("C1 generator (%s): %s" % (outcomes[0].side if outcomes else "-",
                                     ", ".join("%s %d" % kv for kv in counts.items())))
    empty = [c for c in c1gen.CLASSES if counts[c] == 0]
    if empty and not only:
        print("FAIL C1 generator: no case reached %s" % ", ".join(empty))
        return 1
    return 0


def run_compare(a, sel, tools, work, ident, other):
    """E3: each scenario on both binaries, one after the other at the same root
    path and from the same fixture bytes; every recorded field compared;
    allowed differences come from the allowances file (data). A side that does
    not run, or fails its own expectations, fails the comparison."""
    import hashlib
    allowances = compare.load_allowances(a.allowances, MACHINE)
    fixtures.MEMO = {}
    used = set()
    cmp_sel = [s for s in sel if "baseline" in s.sides and "port" in s.sides]
    root_work = os.path.join(work, "cmp")
    os.makedirs(root_work, mode=0o700, exist_ok=True)
    ids = {}
    for side, b in (("baseline", a.baseline), ("port", a.port)):
        with open(b, "rb") as f:
            ids[side] = hashlib.sha256(f.read()).hexdigest()
    print("binary identities: baseline sha256 %s, port sha256 %s" % (ids["baseline"], ids["port"]))
    t0 = time.monotonic()

    def go(sc):
        rb = core.run_scenario(sc, "baseline", a.baseline, tools, root_work, ident, other, keep=False)
        rp = core.run_scenario(sc, "port", a.port, tools, root_work, ident, other, keep=False)
        diffs, problems, hits = [], [], set()
        if rb.error or rp.error:
            problems.append("a side did not run: %s" % ((rb.error or rp.error).strip().splitlines()[-1]))
        elif len(rb.observations) != len(rp.observations) or not rb.observations:
            problems.append("observation lists differ: %d vs %d" % (len(rb.observations), len(rp.observations)))
        else:
            carried = set()
            for i, (ob, op) in enumerate(zip(rb.observations, rp.observations)):
                if "refused" in ob or "refused" in op:
                    if ob.get("refused_clause") != op.get("refused_clause"):
                        diffs.append((i, "refused", ob.get("refused_clause"), op.get("refused_clause"), None))
                    continue
                rewritten = []
                found, u = compare.compare(ob, op, compare.applicable(allowances, sc.name, i), frozenset(carried),
                                           rewritten=rewritten)
                hits |= u
                diffs += [(i,) + d for d in found]
                # Narrow allowances leave no difference behind: keep both texts for the ledger.
                diffs += [(i, field, before, after, k) for field, before, after, k in rewritten]
                carried |= compare.fresh_paths(ob) | compare.fresh_paths(op)
        return sc, rb, rp, diffs, problems, hits

    with ThreadPoolExecutor(max(1, a.jobs)) as pool:
        results = list(pool.map(go, [s for s in cmp_sel if "serial" not in s.tags]))
    results += [go(s) for s in cmp_sel if "serial" in s.tags]

    failed = 0
    report = []
    for sc, rb, rp, diffs, problems, hits in results:
        used |= hits
        unallowed = [d for d in diffs if d[4] is None]
        own = ["baseline: " + f for f in rb.failures] + ["port: " + f for f in rp.failures]
        ok = not unallowed and not problems and not own
        failed += not ok
        print("%-4s %-62s %5.2fs" % ("ok" if ok else "FAIL", sc.name, rb.seconds + rp.seconds))
        for p in problems + own:
            print("       ! " + p)
        for (i, field, vb, vp, _) in unallowed:
            print("       - call %d %s: baseline %s | port %s" % (i, field, compare.short(vb), compare.short(vp)))
        report.append({"scenario": sc.name, "ok": ok, "problems": problems, "own_failures": own,
                       "differences": [[i, f, compare.short(vb, 2000), compare.short(vp, 2000),
                                        None if k is None else allowances[k]["row"]] for i, f, vb, vp, k in diffs],
                       "allowances_used": sorted(hits)})
    failed += c1_counts([rb for _, rb, _, _, _, _ in results], a.only)
    failed += c1_counts([rp for _, _, rp, _, _, _ in results], a.only)
    # An allowance whose pattern matches no scenario of the catalogue at all is wrong data.
    every = [sc.name for sc in load_all()]
    for k, e in enumerate(allowances):
        if not any(re.search(e["scenario"], n) for n in every):
            print("FAIL allowance %d (%s) matches no scenario of the catalogue: %s" % (k, e["row"], e["scenario"]))
            failed += 1
    # Stale: an allowance that covers a selected scenario and was never used.
    stale = [k for k in range(len(allowances)) if k not in used
             and any(re.search(allowances[k]["scenario"], s.name) for s in cmp_sel)]
    if not a.only:
        # A full run must use every allowance: an unused one hides nothing and is removed.
        for k in stale:
            print("FAIL allowance %d (%s) was not used: %s" % (k, allowances[k]["row"], allowances[k]["scenario"]))
        failed += len(stale)
    print("%d scenarios compared, %d failed, %.1fs, machine %s" % (len(results), failed, time.monotonic() - t0, MACHINE))
    if a.report:
        with open(a.report, "w", errors="backslashreplace") as f:
            json.dump(jsonable({"binaries": ids, "results": report, "stale_allowances": stale}), f, indent=1)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
