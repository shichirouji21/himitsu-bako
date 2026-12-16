#!/usr/bin/env python3
"""Ruling (c) of the cp-baseline review: where do ~105 ms before the writer
substitute's first instruction go on the Mac? Class S, harness only: this
probe starts nothing but the harness's own substitute front and the pinned
age, by absolute path, with an environment built from nothing.

    execprobe.py --rec R --python P --age-dir A --work W [--runs 20]

Modes, each measured from just before the start:
  script-reused   the same substitute script file every time (first instruction = recorder timestamp)
  script-fresh    the substitute script written anew before every start
  native-reused   the pinned age binary, `age --version`, to its exit
  native-fresh    a fresh copy of the pinned age binary every time, to its exit
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hbh import sandbox  # noqa: E402


def records(root):
    d = os.path.join(root.sub, "records")
    out = []
    for n in sorted(os.listdir(d)):
        if n.endswith(".rec"):
            with open(os.path.join(d, n), "rb") as f:
                for line in f.read().split(b"\n"):
                    if line.startswith(b"time "):
                        out.append(float(line.split()[1]))
    return out


def main():
    ap = argparse.ArgumentParser()
    for n in ("--rec", "--python", "--age-dir", "--work"):
        ap.add_argument(n, required=True)
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--out")
    a = ap.parse_args()
    tools = sandbox.Tools(rec=a.rec, python=a.python, age_dir=a.age_dir)
    os.makedirs(a.work, mode=0o700, exist_ok=True)
    root = sandbox.fresh_root(sandbox.invocation_dir(a.work, "probe"), "execprobe")
    sandbox.write_config(root, tools, {})
    env = sandbox.base_env(root, tools)
    result = {}
    try:
        for mode in ("script-reused", "script-fresh", "native-reused", "native-fresh"):
            samples = []
            if mode == "script-reused":
                sandbox.install_substitutes(root, tools, ("pbcopy",))
            for i in range(a.runs + 1):
                if mode == "script-fresh":
                    shutil.rmtree(root.bindir, ignore_errors=True)
                    sandbox.install_substitutes(root, tools, ("pbcopy",))
                if mode.startswith("script"):
                    for d in ("records", "calls"):
                        for n in os.listdir(os.path.join(root.sub, d)):
                            os.remove(os.path.join(root.sub, d, n))
                    exe, argv = os.path.join(root.bindir, "pbcopy"), []
                elif mode == "native-reused":
                    exe, argv = tools.real_age(), ["--version"]
                else:
                    exe = root.p("sub", "fresh-age-%d" % i)
                    shutil.copyfile(tools.real_age(), exe)
                    os.chmod(exe, 0o700)
                    argv = ["--version"]
                t0 = time.time()
                p = subprocess.Popen([exe] + argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, env=env, cwd=root.p("cwd"), close_fds=True)
                p.communicate(b"x")
                t_exit = time.time()
                if mode.startswith("script"):
                    ts = records(root)
                    if len(ts) != 1 or p.returncode != 0:
                        raise SystemExit("%s run %d: %d records, status %s" % (mode, i, len(ts), p.returncode))
                    dt = ts[0] - t0
                else:
                    if p.returncode != 0:
                        raise SystemExit("%s run %d: status %s" % (mode, i, p.returncode))
                    dt = t_exit - t0
                if i > 0:  # the first run of each mode is a warm-up
                    samples.append(dt * 1000)
            result[mode] = {"median_ms": round(statistics.median(samples), 2), "max_ms": round(max(samples), 2),
                            "min_ms": round(min(samples), 2), "runs": len(samples)}
            print("%-14s median %7.2f ms  min %7.2f  max %7.2f  (%s)" % (
                mode, result[mode]["median_ms"], result[mode]["min_ms"], result[mode]["max_ms"],
                "start to first instruction" if mode.startswith("script") else "start to exit"))
    finally:
        sandbox.remove_tree(root.path)
    if a.out:
        with open(a.out, "w") as f:
            json.dump(result, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
