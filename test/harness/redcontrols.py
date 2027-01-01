#!/usr/bin/env python3
"""Red controls: run each mutant build on the scenarios that must catch it.

    redcontrols.py --rec ... --python ... --age-dir ... [--fzf-dir ...] --work W
                   --mutant NAME=PATH [--mutant ...] [--class-i]

Every listed scenario must fail on its mutant with a failure matching the
entry's pattern; a mutant given without entries for this machine, or an entry
that stays green, fails the run. Same sandbox and accounting as main.py."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(errors="backslashreplace")

from hbh import core, fixtures, sandbox  # noqa: E402
from hbh.catalogue import load_all  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    for name in ("--rec", "--python", "--age-dir", "--work"):
        ap.add_argument(name, required=True)
    ap.add_argument("--fzf-dir")
    ap.add_argument("--strace", help="strace, for traced scenarios (class I only)")
    ap.add_argument("--mutant", action="append", default=[], help="NAME=PATH of a mutant executable")
    ap.add_argument("--table", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "redcontrols.json"))
    ap.add_argument("--class-i", action="store_true")
    a = ap.parse_args()
    if a.class_i:
        sandbox.safe9_check()
    table = json.load(open(a.table))
    tools = sandbox.Tools(rec=a.rec, python=a.python, age_dir=a.age_dir, fzf_dir=a.fzf_dir, strace=a.strace)
    os.makedirs(a.work, mode=0o700, exist_ok=True)
    work = sandbox.invocation_dir(a.work, 'red')  # one work directory per invocation
    ident, other = fixtures.new_identity(tools), fixtures.new_identity(tools)
    cat = {s.name: s for s in load_all()}
    green = 0
    ran = 0
    for spec in a.mutant:
        name, _, path = spec.partition("=")
        with open(path, "rb") as f:
            if b"makeCWrapper" in f.read():
                print("refusing %s: a wrapper" % path)
                return 2
        listed = [e for e in table.get(name, []) if core.MACHINE in e.get("machines", [core.MACHINE])]
        entries = [e for e in listed if a.class_i or not e.get("class_i")]
        if listed and not entries:
            print("     %-28s class I only: its controls run in the isolated build" % name)
            continue
        if not entries:
            print("FAIL %-28s no red-control entry for this machine" % name)
            green += 1
            continue
        for e in entries:
            sc = cat[e["scenario"]]
            r = core.run_scenario(sc, "protected" if name.startswith("pi-") else "port", path, tools, work, ident, other, name_suffix="-" + name)
            ran += 1
            msgs = r.failures + ([r.error] if r.error else [])
            hit = [m for m in msgs if re.search(e["failure"], m)]
            first = r.observations[0] if r.observations else {}
            reveal = " [failed on reveal %s of %s]" % (first["handoff_failed_on"], first["handoff_reveals"]) if "handoff_reveals" in first else ""
            red = bool(hit)
            green += not red
            print("%-4s %-28s %-48s %s" % ("red" if red else "FAIL", name, sc.name,
                                          (hit[0] if hit else ("stayed green" if not msgs else "other failure: %r" % msgs[:2]))[:160]) + reveal)
    print("%d red-control runs, %d did not turn red, machine %s" % (ran, green, core.MACHINE))
    return 1 if green or not ran else 0


if __name__ == "__main__":
    sys.exit(main())
