"""Run the release's black-box suite (test/harness) against a packaged program.

Usage: python3 -I -B blackbox.py --harness DIR --work DIR [main.py options...]

The whole suite runs once, as the repository runs it. Signal-timing
scenarios (tag "lifetime") aim a signal at a moment drawn against this
machine's timing; on a small, shared CI machine a signal can land while a
harness substitute is between fork and exec of the real tool, and that
substitute's own child then outlives the program by a moment. Such a
scenario, and only such a one, is run again alone, up to twice; at most
three may be retried. Every other failure fails at once. Both the first
failure and the reruns are printed.
"""

import argparse
import json
import os
import subprocess
import sys

RETRY_TAG = "lifetime"
MAX_RETRIED = 3
ATTEMPTS = 2


def run(harness, args, work, report, only=None, jobs=None):
    cmd = [sys.executable, "-I", "-B", "main.py"] + args + ["--work", work, "--report", report]
    if only:
        cmd += ["--only", "^%s$" % only]
    if jobs:
        cmd += ["--jobs", str(jobs)]
    return subprocess.run(cmd, cwd=harness).returncode


def failures(report):
    with open(report) as f:
        return [r for r in json.load(f) if not r.get("ok")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--harness", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--jobs", type=int, required=True)
    a, rest = ap.parse_known_args()

    report = os.path.join(a.work, "harness-report.json")
    rc = run(a.harness, rest + ["--jobs", str(a.jobs)], os.path.join(a.work, "harness"), report)
    if not os.path.exists(report):
        print("blackbox: the suite wrote no report (exit status %d)" % rc)
        return 1
    failed = failures(report)
    if rc == 0 and not failed:
        return 0
    if rc != 0 and not failed:
        print("blackbox: the suite failed (exit status %d) without a failed scenario" % rc)
        return 1

    listing = subprocess.run([sys.executable, "-I", "-B", "main.py", "--list"] + rest +
                             ["--work", os.path.join(a.work, "list")],
                             cwd=a.harness, stdout=subprocess.PIPE, text=True, check=True).stdout
    tags = {}
    for line in listing.splitlines():
        name, _, t = line.partition(" ")
        tags[name] = set(t.split(","))
    names = sorted({r["scenario"] for r in failed})
    print("blackbox: %d scenario(s) failed in the full run: %s" % (len(names), ", ".join(names)))
    for r in failed:
        for f in r.get("failures") or [r.get("error")]:
            print("blackbox:   %s (%s): %s" % (r["scenario"], r.get("side"), str(f)[:600]))
    other = [n for n in names if RETRY_TAG not in tags.get(n, set())]
    if other:
        print("blackbox: not timing scenarios, no rerun: %s" % ", ".join(other))
        return 1
    if len(names) > MAX_RETRIED:
        print("blackbox: more than %d timing scenarios failed, no rerun" % MAX_RETRIED)
        return 1

    ok = True
    for n in names:
        passed = False
        for attempt in range(1, ATTEMPTS + 1):
            rep = os.path.join(a.work, "rerun-%s-%d.json" % (n, attempt))
            run(a.harness, rest, os.path.join(a.work, "rerun-%s-%d" % (n, attempt)), rep, only=n, jobs=1)
            again = failures(rep) if os.path.exists(rep) else [{"scenario": n, "failures": ["no report"]}]
            print("blackbox: rerun %d of %s alone: %s" % (attempt, n, "passed" if not again else "FAILED"))
            for r in again:
                for f in r.get("failures") or [r.get("error")]:
                    print("blackbox:   %s: %s" % (n, str(f)[:600]))
            if not again:
                passed = True
                break
        ok = ok and passed
    print("blackbox: %s" % ("every failed timing scenario passed when run alone" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
