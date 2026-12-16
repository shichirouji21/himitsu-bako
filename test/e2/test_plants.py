"""Run E2 on each plant and require the rule named in its first line
(`-- expect: <rule>`); the conditional Cabal file must be refused too; the
product profile must accept the clean support modules (a core module per
secret seed, the platform module, a unit-test module); E2 given no module
must fail, and so must this script when it finds no plant.

Each plant is checked with the support modules that declare the secret seeds
(support/Secret.hs, support/Identity.hs), unless its second line names others
(`-- support: Identity.hs`, names in support/, none after the colon for
none). Checks run inside plants/ (the clean run inside plants/support/) with
relative paths, so plants/tests/*.hs and support/tests/*.hs are classified as
the repository's tests/*.hs are."""

import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, "check.py")
PROFILE = os.path.join(HERE, "product-profile.json")
PLANTS = os.path.join(HERE, "plants")
SUPPORT = os.path.join(PLANTS, "support")
SEEDS = ["support/Secret.hs", "support/Identity.hs"]


def run(cwd, *args):
    p = subprocess.run([sys.executable, "-I", "-B", CHECK, PROFILE] + list(args), cwd=cwd,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={})
    return p.returncode, p.stdout.decode()


def report(ok, name, want, code, out):
    print("%-4s %-42s expects %-20s exit %d" % ("ok" if ok else "FAIL", name, want, code))
    if not ok:
        print("     " + out.strip().replace("\n", "\n     "))
    return not ok


def main():
    bad = 0
    plants = sorted(os.path.relpath(p, PLANTS) for p in
                    glob.glob(os.path.join(PLANTS, "*.hs")) + glob.glob(os.path.join(PLANTS, "tests", "*.hs")))
    if not plants:
        print("FAIL no plant found in %s" % PLANTS)
        return 1
    for plant in plants:
        with open(os.path.join(PLANTS, plant)) as f:
            first, second = f.readline(), f.readline()
        em = re.match(r"-- expect: (\S+)", first)
        if not em:
            bad += report(False, plant, "?", -1, "no `-- expect: <rule>` first line")
            continue
        want = em.group(1)
        sm = re.match(r"-- support:(.*)", second)
        support = ["support/" + s for s in sm.group(1).split()] if sm else SEEDS
        code, out = run(PLANTS, plant, *support)
        bad += report(code == 1 and ("] %s:" % want) in out, plant, want, code, out)
    code, out = run(PLANTS, "--cabal", "conditional.cabal", *SEEDS)
    bad += report(code == 1 and "[cabal] platform:" in out, "conditional.cabal", "platform", code, out)
    code, out = run(PLANTS, "--cabal", "foreign-sources.cabal", *SEEDS)
    bad += report(code == 1 and "[cabal] foreign:" in out, "foreign-sources.cabal", "foreign", code, out)
    clean = sorted(os.path.relpath(p, SUPPORT) for p in
                   glob.glob(os.path.join(SUPPORT, "*.hs")) + glob.glob(os.path.join(SUPPORT, "tests", "*.hs")))
    code, out = run(SUPPORT, *clean)
    bad += report(code == 0 and "tests/Unit.hs" in clean and "Platform.hs" in clean,
                  "support/ (%d clean modules)" % len(clean), "no violation", code, out)
    code, out = run(PLANTS)
    bad += report(code not in (0, 1) and "no module" in out, "(no module given)", "refusal", code, out)
    print("%d plants, %d not caught for their own rule" % (len(plants) + 4, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
