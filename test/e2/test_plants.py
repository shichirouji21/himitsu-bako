"""Run E2 on each plant alone and require the rule named in its first line
(`-- expect: <rule>`); the conditional Cabal file must be refused too; the
product profile must accept a clean module."""

import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, "check.py")
PROFILE = os.path.join(HERE, "product-profile.json")
SECRET = os.path.join(HERE, "plants", "support", "Secret.hs")


def run(*args):
    p = subprocess.run([sys.executable, "-I", "-B", CHECK, PROFILE] + list(args), stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, env={})
    return p.returncode, p.stdout.decode()


def main():
    bad = 0
    plants = sorted(glob.glob(os.path.join(HERE, "plants", "*.hs")))
    for plant in plants:
        want = re.match(r"-- expect: (\S+)", open(plant).readline()).group(1)
        extra = [SECRET] if "secret" in os.path.basename(plant) else []
        code, out = run(plant, *extra)
        ok = code == 1 and ("] %s:" % want) in out
        bad += not ok
        print("%-4s %-42s expects %-20s exit %d" % ("ok" if ok else "FAIL", os.path.basename(plant), want, code))
        if not ok:
            print("     " + out.strip().replace("\n", "\n     "))
    code, out = run("--cabal", os.path.join(HERE, "plants", "conditional.cabal"), SECRET)
    ok = code == 1 and "[cabal] platform:" in out
    bad += not ok
    print("%-4s %-42s expects %-20s exit %d" % ("ok" if ok else "FAIL", "conditional.cabal", "platform", code))
    code, out = run(SECRET)
    ok = code == 0
    bad += not ok
    print("%-4s %-42s expects %-20s exit %d" % ("ok" if ok else "FAIL", "support/Secret.hs (clean)", "no violation", code))
    print("%d plants, %d not caught for their own rule" % (len(plants) + 2, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
