"""Harness self-test: controls that must fail for the reason they target.

  python3 -I -B selftest.py --rec R --python P --age-dir A --baseline BIN --work DIR

Prints one line per control and exits non-zero if any control does not hold.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hbh import compare, core, expect as E, fixtures, sandbox  # noqa: E402
from hbh.catalogue import load_all  # noqa: E402
from hbh.core import Call, Scenario  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    for a in ("--rec", "--python", "--age-dir", "--baseline", "--work"):
        ap.add_argument(a, required=True)
    ap.add_argument("--fzf-dir")
    a = ap.parse_args()
    tools = sandbox.Tools(rec=a.rec, python=a.python, age_dir=a.age_dir, fzf_dir=a.fzf_dir)
    os.makedirs(a.work, mode=0o700, exist_ok=True)
    work = os.path.realpath(a.work)
    ident, other = fixtures.new_identity(tools), fixtures.new_identity(tools)
    cat = {s.name: s for s in load_all()}
    results = []

    def control(name, holds, detail=""):
        results.append(holds)
        print("%-4s %s%s" % ("ok" if holds else "FAIL", name, (" - " + detail) if detail else ""))

    def run(sc, suffix=""):
        return core.run_scenario(sc, "baseline", a.baseline, tools, work, ident, other, name_suffix=suffix)

    # 1. Two runs of the same scenarios give identical observations.
    names = ["smoke-save-new-store", "smoke-reveal-by-name", "save-overwrite", "save-duplicates-removed",
             "reveal-fzf-order-and-facts", "unreadable-armored-fzf", "delete-basic", "rename-basic",
             "identity-invalid-save", "c12-clears-after-timeout", "backend-xclip-over-xsel", "tools-reader-exit-3",
             "c2-sigterm-at-save-prompt", "q11-unlistable-0300-save", "c6-env-store-relative", "cli-undefined-flag"]
    # Both runs use the same root path, one after the other, as E3 does for the two binaries.
    first = {n: run(cat[n], "-det") for n in names}
    second = {n: run(cat[n], "-det") for n in names}
    same = True
    for n in names:
        for i, (x, y) in enumerate(zip(first[n].observations, second[n].observations)):
            d = compare.compare(x, y)
            if d:
                same = False
                print("     %s call %d differs in %s" % (n, i, [k for k, _, _ in d]))
    control("two runs give identical observations (%d scenarios)" % len(names), same)

    # 2. A planted difference is detected, in each kind of field.
    base = first["smoke-reveal-by-name"].observations[0]
    plants = {
        "stderr": lambda o: o.update(stderr=o["stderr"] + b"x"),
        "status": lambda o: o.update(status=["exit", 1]),
        "clipboard": lambda o: o.update(clipboard={"sha256": "0" * 64, "len": 1}),
        "children": lambda o: o["children"][0].update(args=["--extra"]),
        "recovered": lambda o: next(iter(o["recovered"].values())).update(value_sha256="0" * 64),
        "tree": lambda o: o["tree"].update({b"store/recipient.txt": dict(o["tree"][b"store/recipient.txt"], mode="0644")}),
    }
    import copy
    for field, plant in plants.items():
        planted = copy.deepcopy(base)
        plant(planted)
        d = compare.compare(base, planted)
        control("planted difference in %s is detected" % field, any(k.split(":")[0] == field for k, _, _ in d))

    # 3. A scenario that hangs is reported as a failure, not as a missing result.
    def setup(ctx):
        ctx.standard_store()

    def expect_ok(ctx, obs):
        E.exit_ok(ctx, obs[0])

    hang = Scenario("selftest-writer-hangs", setup, lambda ctx: [Call([b"--timeout=0", b"alpha"], deadline=3,
                    tools={"pbcopy": {"default": {"do": "hang"}}})], expect_ok)
    r = run(hang)
    control("a hanging scenario is reported as a failure", bool(r.failures) and r.observations[0]["status"] == ["timeout", None],
            repr(r.failures[:1]))

    # 4. A wrong expectation fails.
    def expect_wrong(ctx, obs):
        E.clipboard(ctx, obs[0], b"not the secret")

    wrong = Scenario("selftest-wrong-expectation", setup, lambda ctx: [Call([b"--timeout=0", b"alpha"])], expect_wrong)
    r = run(wrong)
    control("a wrong expectation fails", bool(r.failures) and not r.error, repr(r.failures[:1]))

    # 5. SAFE-9 refuses outside an isolated build (this machine is not one).
    try:
        sandbox.safe9_check()
        control("SAFE-9 refuses outside an isolated build", False, "no refusal")
    except sandbox.Refusal as e:
        control("SAFE-9 refuses outside an isolated build", True, str(e))
    # ... and refuses an extra path that exists.
    try:
        sandbox.safe9_check(extra=(work,))
        control("SAFE-9 refuses an extra reachable path", False)
    except sandbox.Refusal:
        control("SAFE-9 refuses an extra reachable path", True)

    # 6. The catalogue's own controls hold: SAFE-4 refusals, the leak detector
    #    red on the baseline's temp file, the never-offered fzf line.
    for n in sorted(k for k, s in cat.items() if "control" in s.tags):
        r = run(cat[n])
        control("catalogue control " + n, not r.failures and not r.error, repr((r.failures or [r.error])[:1]))

    # 7. A leftover process is reported (the e7 control kills the cleaner it left).
    r = run(cat["e7-control-baseline-tmpfile"], "-leftover")
    control("a process left behind is detected", bool(r.observations[0]["leftovers"]), "")
    print("%d controls, %d failed" % (len(results), results.count(False)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
