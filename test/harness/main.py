"""Command line of the black-box harness.

  python3 -I -B main.py --rec R --python P --age-dir A [--fzf-dir F]
      --work DIR [--baseline BIN] [--port BIN] [--only REGEX]... [--jobs N]
      [--report FILE] [--keep] [--list]

Every run is class S (plan section 8) unless a scenario says otherwise and the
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

from hbh import core, fixtures, sandbox  # noqa: E402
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
    ap.add_argument("--baseline")
    ap.add_argument("--port")
    ap.add_argument("--spike", help="the throwaway spike program (scenarios tagged spike)")
    ap.add_argument("--work", required=True)
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--skip", action="append", default=[])
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--report")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--class-i", action="store_true", help="isolated build: run SAFE-9 first and allow class-I scenarios")
    a = ap.parse_args()

    if a.class_i:
        sandbox.safe9_check()

    scenarios = load_all()
    sel = [s for s in scenarios
           if (not a.only or any(re.search(p, s.name) for p in a.only))
           and not any(re.search(p, s.name) for p in a.skip)
           and MACHINE in s.machines
           and ("class_i" not in s.tags or a.class_i)]
    if a.list:
        for s in sel:
            print(s.name, ",".join(s.tags))
        return 0

    for b in (a.baseline, a.port, a.spike):
        if b:
            with open(b, "rb") as f:
                if b"makeCWrapper" in f.read():
                    # SAFE-5: a wrapped binary puts real tools ahead of every substitute.
                    print("refusing %s: it is a wrapper, the harness runs unwrapped executables only" % b)
                    return 2
    tools = sandbox.Tools(rec=a.rec, python=a.python, age_dir=a.age_dir, fzf_dir=a.fzf_dir)
    os.makedirs(a.work, mode=0o700, exist_ok=True)
    work = os.path.realpath(a.work)
    ident = fixtures.new_identity(tools)
    other = fixtures.new_identity(tools)

    sides = [(n, b) for n, b in (("baseline", a.baseline), ("port", a.port), ("spike", a.spike)) if b]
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


if __name__ == "__main__":
    sys.exit(main())
