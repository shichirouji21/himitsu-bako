"""Harness self-test: controls that must fail for the reason they target.

  python3 -I -B selftest.py --rec R --python P --age-dir A --baseline BIN --work DIR

Prints one line per control and exits non-zero if any control does not hold.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Paths may hold any bytes: never let printing them end the run.
sys.stdout.reconfigure(errors="backslashreplace")
sys.stderr.reconfigure(errors="backslashreplace")

from hbh import compare, core, expect as E, fixtures, procs, sandbox  # noqa: E402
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
    work = sandbox.invocation_dir(a.work, 'self')  # one work directory per invocation
    ident, other = fixtures.new_identity(tools), fixtures.new_identity(tools)
    fixtures.MEMO = {}  # as in E3: both runs of a scenario get the same fixture bytes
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
             "c2-sigterm-at-save-prompt", "c8-secrets-unlistable-0300-save", "c6-env-store-relative", "cli-undefined-flag"]
    # Both runs use the same root path, one after the other, as E3 does for the two binaries.
    first = {n: run(cat[n], "-det") for n in names}
    second = {n: run(cat[n], "-det") for n in names}
    same = True
    for n in names:
        r1, r2 = first[n], second[n]
        if r1.error or r2.error or r1.failures or r2.failures:
            same = False
            print("     %s did not run cleanly: %r" % (n, (r1.error or r2.error or r1.failures or r2.failures)))
            continue
        if not r1.observations or len(r1.observations) != len(r2.observations):
            same = False
            print("     %s observation lists differ in length: %d vs %d" % (n, len(r1.observations), len(r2.observations)))
            continue
        carried = set()
        for i, (x, y) in enumerate(zip(r1.observations, r2.observations)):
            d, _ = compare.compare(x, y, (), frozenset(carried))
            carried |= compare.fresh_paths(x) | compare.fresh_paths(y)
            if d:
                same = False
                print("     %s call %d differs in %s" % (n, i, [k for k, _, _, _ in d]))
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
        d, _ = compare.compare(base, planted)
        control("planted difference in %s is detected" % field, any(k.split(":")[0] == field for k, _, _, _ in d))

    # 2b. Allowances let through exactly their own difference (E3).
    def entry(**kw):
        return dict({"row": "control-row", "scenario": ".", "why": "control"}, **kw)
    rw = entry(rewrite={"field": "stderr", "from": "AAA", "to": "BBB"})
    a_obs, b_obs = copy.deepcopy(base), copy.deepcopy(base)
    a_obs["stderr"], b_obs["stderr"] = b"x AAA y", b"x BBB y"
    d, used = compare.compare(a_obs, b_obs, [(0, rw)])
    control("a rewrite allowance covers its exact text", not d and used == {0}, repr(d))
    b_obs["stderr"] = b"x BBB y!"
    d, _ = compare.compare(a_obs, b_obs, [(0, rw)])
    control("a rewrite allowance leaves any other change in the field", [k for k, _, _, c in d] == ["stderr"], repr(d))
    d, used = compare.compare(base, base, [(0, rw)])
    control("a rewrite allowance that changes nothing is not used", not d and not used, repr(used))
    ch = entry(child={"tool": base["children"][0]["tool"], "key": "env_delta", "baseline": [], "port": ["~TMPDIR"]})
    b_obs = copy.deepcopy(base)
    b_obs["children"][0]["env_delta"] = ["~TMPDIR"]
    d, used = compare.compare(base, b_obs, [(0, ch)])
    control("a child allowance covers its exact value", not d and used == {0}, repr(d))
    b_obs["children"][0]["env_delta"] = ["~TMPDIR", "~HOME"]
    d, _ = compare.compare(base, b_obs, [(0, ch)])
    control("a child allowance leaves another value", [k for k, _, _, c in d] == ["children"], repr(d))
    fl = entry(fields="status")
    b_obs = copy.deepcopy(base)
    b_obs["status"], b_obs["stderr"] = ["exit", 1], base["stderr"] + b"x"
    d, used = compare.compare(base, b_obs, [(0, fl)])
    control("a fields allowance covers only its fields",
            sorted((k, c) for k, _, _, c in d) == [("status", 0), ("stderr", None)] and used == {0}, repr(d))
    # 2c. Universal observations of the port (planted counter-cases).
    control("GHC exception text is detected (INV-07)",
            bool(core.ghc_exception_text(b"himitsu-bako: /s/identity.txt: openFile: does not exist (No such file or directory)\n"))
            and not core.ghc_exception_text(b"Error: open /s/identity.txt: no such file or directory\n"))
    # A remembered pid that is not (or no longer) the run's is never signalled.
    import subprocess as _sp, time as _t
    from hbh import runner as _runner, procs as _procs
    stranger = _sp.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"], start_new_session=True, env={})
    try:
        _t.sleep(0.2)
        root0 = sandbox.fresh_root(work, "s1-control")
        confirmed, unconfirmed = _runner.confirm_ours(root0, -1, [stranger.pid], {stranger.pid: [b"remembered"]})
        control("a remembered process that is not the run's is reported, not confirmed",
                not confirmed and len(unconfirmed) == 1 and unconfirmed[0]["unconfirmed"] == "no longer the run's",
                repr(unconfirmed))
        control("and it was not signalled", _procs.alive(stranger.pid))
        sandbox.remove_tree(root0.path)
    finally:
        stranger.kill()
        stranger.wait()
    d18 = dict(copy.deepcopy(base), status=["exit", 252], stderr=b"himitsu-bako: interrupted\n", stdout=b"",
               children=[], pending=[], diff={"added": [], "removed": [], "changed": []})
    control("D18's outcome is accepted exactly as the row states it", core.d18_outcome(d18))
    control("D18: a different line is not accepted",
            not core.d18_outcome(dict(d18, stderr=b"himitsu-bako: internal error\n"))
            and not core.d18_outcome(dict(d18, stderr=b"himitsu-bako: interrupted\nmore\n")))
    control("D18: the same line after a child started is not accepted",
            not core.d18_outcome(dict(d18, children=[{"tool": "age"}])))
    control("D18: the same line with a change in the store is not accepted",
            not core.d18_outcome(dict(d18, diff={"added": [b"store/secrets/x"], "removed": [], "changed": []})))
    control("D18: the same line with another status is not accepted",
            not core.d18_outcome(dict(d18, status=["exit", 1])) and not core.d18_outcome(dict(d18, status=["signal", 2])))
    cut = dict(d18, status=["signal", 15])
    control("D18, ended by a SIGTERM that followed: accepted with the line, a part of it or none",
            all(core.d18_outcome(dict(cut, stderr=x), 15) for x in (d18["stderr"], d18["stderr"][:-1], b"")))
    control("D18, ended by a signal that followed: another signal, another text, a child or no second signal is not accepted",
            not any((core.d18_outcome(cut, 1), core.d18_outcome(dict(cut, stderr=b"himitsu-bako: error"), 15),
                     core.d18_outcome(dict(cut, children=[{"tool": "age"}]), 15), core.d18_outcome(cut))))
    control("D18: status 252 needs the whole line", not core.d18_outcome(dict(d18, stderr=b""), 15))
    planted = copy.deepcopy(base)
    planted["diff"] = dict(planted["diff"], changed=[b"store/identity.txt"])
    control("a changed identity.txt is detected (W2, E6)",
            bool(core.identity_touched(planted)) and not core.identity_touched(base))
    try:
        import json as _json
        bad = os.path.join(work, "bad-allowances.json")
        with open(bad, "w") as f:
            _json.dump([{"scenario": ".", "why": "no row", "fields": "status"}], f)
        compare.load_allowances(bad, core.MACHINE)
        control("an allowance without a D-row is rejected", False)
    except ValueError:
        control("an allowance without a D-row is rejected", True)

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
    then = r.observations[0]["at_deadline"] or {}
    control("and what the command was doing at its deadline is in the report",
            [c["state"] for c in then.get("children", [])] == ["running"] and bool(then.get("threads")) and "not read" not in then["threads"],
            repr(then)[:300])

    # 4. A wrong expectation fails.
    def expect_wrong(ctx, obs):
        E.clipboard(ctx, obs[0], b"not the secret")

    wrong = Scenario("selftest-wrong-expectation", setup, lambda ctx: [Call([b"--timeout=0", b"alpha"])], expect_wrong)
    r = run(wrong)
    control("a wrong expectation fails", bool(r.failures) and not r.error, repr(r.failures[:1]))

    # 5. SAFE-9: refuses outside an isolated build, naming the first reachable host path.
    first_reachable = next((p for p in sandbox.HOST_PATHS if os.path.lexists(p)), None)
    try:
        sandbox.safe9_check()
        control("SAFE-9 refuses outside an isolated build", False, "no refusal")
    except sandbox.Refusal as e:
        control("SAFE-9 refuses outside an isolated build, naming %s" % first_reachable,
                e.clause == "safe9-reachable" and first_reachable is not None and (" %s " % first_reachable) in str(e), str(e))
    for label, kw, clause in (("an empty list", dict(paths=()), "safe9-list"),
                              ("a list without /run/user", dict(paths=tuple(p for p in sandbox.HOST_PATHS if p != "/run/user")), "safe9-list")):
        try:
            sandbox.safe9_check(**kw)
            control("SAFE-9 refuses " + label, False, "no refusal")
        except sandbox.Refusal as e:
            control("SAFE-9 refuses " + label, e.clause == clause, str(e))
    control("no SAFE-9 pass is recorded in this process", not sandbox.safe9_passed())
    # Class-I scenarios, runs without SAFE-4 and scenarios for another machine are refused here.
    ci = Scenario("selftest-class-i", setup, lambda ctx: [Call([b"--version"], skip_safe4=True)], expect_ok,
                  tags=("class_i", "stub"))
    try:
        run(ci)
        control("a class-I scenario is refused without SAFE-9", False, ci.name)
    except sandbox.Refusal as e:
        control("a class-I scenario is refused without SAFE-9", e.clause == "class-i", str(e))
    nosafe = Scenario("selftest-skip-safe4", setup, lambda ctx: [Call([b"--version"], skip_safe4=True)], expect_ok,
                      tags=("stub",))
    r = run(nosafe)
    control("a run without SAFE-4 is refused without SAFE-9", bool(r.error) and "[class-i]" in r.error, (r.error or "")[-120:])
    other = "linux" if core.MACHINE == "darwin" else "darwin"
    wrong_machine = Scenario("selftest-other-machine", setup, lambda ctx: [Call([b"--version"])], expect_ok,
                             machines=(other,), tags=("stub",))
    try:
        run(wrong_machine)
        control("a scenario for another machine is refused", False)
    except sandbox.Refusal as e:
        control("a scenario for another machine is refused", e.clause == "machine", str(e))

    # 5b. A scenario without expectations is rejected; an empty selection fails.
    from hbh import catalogue as catmod
    try:
        catmod.scenario("selftest-no-expectations", calls=[Call([b"--version"])])
        control("a scenario without expectations is rejected", False)
    except ValueError:
        control("a scenario without expectations is rejected", True)
    import subprocess
    here = os.path.dirname(os.path.abspath(__file__))
    p = subprocess.run([sys.executable, "-I", "-B", os.path.join(here, "main.py"), "--rec", a.rec, "--python", a.python,
                        "--age-dir", a.age_dir, "--baseline", a.baseline, "--work", os.path.join(work, "empty-run"),
                        "--only", "no-such-scenario-xyz"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={})
    control("a run in which no scenario ran exits non-zero", p.returncode != 0, p.stdout.decode().strip()[-80:])

    # 5c. A start waits for the lock that the writers of executables and the other starts hold (procs.NO_FORK),
    #     and the harness starts its processes in one place. The stand-ins (subst.py) fork by design, and
    #     portonly.py's one call is in a script it writes.
    import re
    import threading
    started = []
    with procs.NO_FORK:
        t = threading.Thread(target=lambda: started.append(procs.start([a.python, "-I", "-c", ""], env={})))
        t.start()
        t.join(0.5)
        waited = not started
    t.join()
    control("no process is started while an executable is written", waited and started[0].wait(timeout=30) == 0)
    word = re.compile(r"\b(subprocess\.(?:Popen|run|call|check_call|check_output|getoutput|getstatusoutput)|os\.(?:fork|forkpty|posix_spawnp?|spawn\w+|system|popen)"
                      r"|pty\.(?:fork|spawn)|multiprocessing|ProcessPoolExecutor)\b|^\s*from (?:subprocess|os|pty) import")
    calls = set()
    for d, _, files in os.walk(os.path.join(here, "hbh")):
        for n in sorted(files):
            if n.endswith(".py"):
                with open(os.path.join(d, n)) as f:
                    calls |= {(n, m[1]) for line in f for m in [word.search(line.split("#")[0])] if m and '"""' not in line and "->" not in line}
    control("the harness starts its processes in one place",
            calls == {("portonly.py", "subprocess.run"), ("procs.py", "subprocess.Popen"), ("subst.py", "os.fork")}, repr(sorted(calls, key=repr)))
    planted = ["p = subprocess.Popen(x)", "pid = os.fork()", "os.posix_spawn(a, b, c)", "os.system(x)", "pid, fd = pty.fork()", "from os import fork"]
    control("the words it looks for find a planted start", all(word.search(x) for x in planted) and not word.search("p = procs.start(x)"))

    # 6. The catalogue's own controls hold: SAFE-4 refusals, the leak detector
    #    red on the baseline's temp file, the never-offered fzf line.
    # Class-I controls (traces) run in the isolated build, baseline-side
    # controls here; port-side controls need the port and run with it.
    for n in sorted(k for k, s in cat.items() if "control" in s.tags and "class_i" not in s.tags
                    and "baseline" in s.sides):
        r = run(cat[n])
        control("catalogue control " + n, not r.failures and not r.error, repr((r.failures or [r.error])[:1]))

    # 6b. Each refusal control fails when its own clause is switched off.
    for n in sorted(k for k, sc in cat.items() if "expect_refusal" in sc.tags):
        clause = next(t.split(":", 1)[1] for t in cat[n].tags if t.startswith("clause:"))
        sandbox.DISABLED_CLAUSES.add(clause)
        try:
            r = run(cat[n], "-mut")
        finally:
            sandbox.DISABLED_CLAUSES.discard(clause)
        ran_stub = any("refused" not in o for o in r.observations)
        control("%s fails without clause %s" % (n, clause), bool(r.failures) and ran_stub, repr(r.failures[:1]))

    # 7. Processes and secrets the scenario did not declare are failures.
    r = run(cat["e7-control-baseline-tmpfile"], "-leftover")
    control("a process left behind is detected", bool(r.observations[0]["leftovers"]), "")
    untagged = Scenario("selftest-untagged-leftover", setup,
                        lambda ctx: [Call([b"--timeout=0", b"alpha"], tools={"pbcopy": {"default": {"do": "fork_keep", "seconds": 20}}})],
                        expect_ok)
    r = run(untagged)
    control("an untagged leftover process fails the scenario", any("processes left behind" in f for f in r.failures), repr(r.failures[:1]))
    clean = Scenario("selftest-clean-env-child", setup,
                     lambda ctx: [Call([b"--timeout=0", b"alpha"], tools={"pbcopy": {"default": {"do": "fork_clean_env", "seconds": 20}}})],
                     expect_ok)
    r = run(clean)
    found = r.observations[0]["leftovers"] if r.observations else []
    control("a child without the run's environment markers is still accounted for (by session)",
            any("time.sleep" in " ".join(l["argv"]) for l in found) and not r.observations[0]["survivors"],
            repr([l["argv"] for l in found]))
    secret = Scenario("selftest-untagged-secret-hit", setup,
                      lambda ctx: [Call([b"--timeout=30", b"alpha"], settle=0.3)], expect_ok)
    r = run(secret)
    control("an untagged secret hit fails the scenario", any("secret material found" in f for f in r.failures), repr(r.failures[:1]))
    print("%d controls, %d failed" % (len(results), results.count(False)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
