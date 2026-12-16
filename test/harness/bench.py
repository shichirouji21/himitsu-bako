"""Timing of the exact-name reveal at several store sizes (cp-baseline item 5).

  python3 -I -B bench.py --rec R --python P --age-dir A --binary [LABEL=]BIN [--binary ...] --work DIR
      --out FILE [--sizes 20,100,500] [--runs 15] [--warmup 1] [--keep] [--age-version v1.3.1]

Class S: one fresh run root per size (substitutes for the clipboard tools only,
an environment built from nothing), a synthetic store of N secrets made with
the pinned age, then `--timeout=0 <name>` through hbh.runner.run (SAFE-4 is
checked and every process of the run is accounted for), alternating
(a) the name stored under the highest file path and (b) a name that does not
exist. Every run's exit status, output, clipboard and children are checked;
any surprise stops the benchmark with exit status 1. Times are the runner's
`elapsed` (start of the binary to its observed exit; the runner polls every
10 ms). For (a), `to_writer` is the time from just before the start to the
start of the clipboard writer substitute, read from its record.

Several binaries (EV-12): all run on the same store in the same run, one
after the other within each round, so that both versions see the same store,
the same age and the same machine state. The pinned age is asserted: the age
that resolves on PATH is the given one and reports the given version.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import string
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hbh import core, fixtures, runner, sandbox, snapshot  # noqa: E402

MACHINE = "darwin" if sys.platform == "darwin" else "linux"
ALNUM = string.ascii_letters + string.digits
MISSING = b"bench-missing"


class BenchFailure(Exception):
    pass


def require(cond: bool, what: str, res: runner.Result | None = None) -> None:
    if not cond:
        detail = ""
        if res is not None:
            detail = " (status=%r stdout=%r stderr=%r pending=%r leftovers=%r pipes_held=%r)" % (
                res.status, res.stdout[:200], res.stderr[:300], [p["argv"] for p in res.pending],
                [p["argv"] for p in res.leftovers], res.pipes_held)
        raise BenchFailure(what + detail)


def reset_sub(root: sandbox.Root) -> None:
    for d in ("records", "calls", "holding", "release"):
        for n in os.listdir(os.path.join(root.sub, d)):
            os.remove(os.path.join(root.sub, d, n))
    for n in ("clipboard", "clipboard.log"):
        if os.path.exists(os.path.join(root.sub, n)):
            os.remove(os.path.join(root.sub, n))


def read_records(root: sandbox.Root) -> list[dict]:
    recdir = os.path.join(root.sub, "records")
    recs = [core.parse_record(os.path.join(recdir, n)) for n in sorted(os.listdir(recdir)) if n.endswith(".rec")]
    return sorted(recs, key=lambda r: r["time"])


def make_store(root: sandbox.Root, tools: sandbox.Tools, n: int, rng: random.SystemRandom):
    ident = fixtures.new_identity(tools)
    store = root.p("store")
    secrets = root.p("store", "secrets")
    os.makedirs(secrets, mode=0o700)
    os.chmod(store, 0o700)
    os.chmod(secrets, 0o700)
    for name, data in (("identity.txt", ident.file_bytes), ("recipient.txt", ident.recipient + b"\n")):
        with open(os.path.join(store, name), "wb") as f:
            f.write(data)
        os.chmod(os.path.join(store, name), 0o600)
    names = [b"bench-%04d" % (i + 1) for i in range(n)]
    values = {nm: b"bench-value-" + os.urandom(12).hex().encode() for nm in names}
    tokens: set[str] = set()
    while len(tokens) < n:
        tokens.add("".join(rng.choice(ALNUM) for _ in range(8)))
    paths = {nm: os.path.join(secrets, "secret.%s.age" % tok) for nm, tok in zip(names, sorted(tokens, key=lambda _: rng.random()))}

    def one(nm):
        ct = fixtures.encrypt(tools, ident.recipient, fixtures.payload(nm, values[nm]))
        with open(paths[nm], "wb") as f:
            f.write(ct)
        os.chmod(paths[nm], 0o600)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(one, names))
    # The independent reader confirms every file holds what was meant.
    rec = fixtures.recover_all(tools, ident.key_line, list(paths.values()))
    for nm, p in paths.items():
        got = rec[p]
        require(got.get("name_hex") == nm.hex() and got.get("value_sha256") == fixtures.digest(values[nm]),
                "store check: %s holds %r, expected %r" % (p, got, nm))
    by_path = {os.fsencode(p): nm for nm, p in paths.items()}
    highest = max(by_path)  # Go's sort.Strings order: byte-wise
    return ident, values, highest, by_path[highest]


def count_age(root: sandbox.Root) -> int:
    return sum(1 for n in os.listdir(root.p("store", "secrets")) if n.endswith(".age"))


def stats(samples: list[float]) -> dict:
    ms = [s * 1000 for s in samples]
    return {"runs": len(ms), "median_ms": round(statistics.median(ms), 2), "min_ms": round(min(ms), 2),
            "max_ms": round(max(ms), 2), "samples_ms": [round(x, 2) for x in ms]}


def bench_size(n: int, a, tools: sandbox.Tools, work: str, rng: random.SystemRandom) -> dict:
    load_before = os.getloadavg()
    root = sandbox.fresh_root(work, "bench-%04d" % n)
    # Instrument variants for ruling (c) of the cp-baseline review: recording
    # age substitutes in front of the pinned age, and substitute scripts
    # written anew before every run (as run_scenario does per call).
    names = tuple(sandbox.CLIPBOARD_TOOLS) + (("age", "age-keygen") if a.age_substitute else ())
    sandbox.install_substitutes(root, tools, names)
    sandbox.write_config(root, tools, {})
    env = sandbox.base_env(root, tools)
    cwd = root.p("cwd")
    ident, values, highest, target = make_store(root, tools, n, rng)
    files = count_age(root)
    require(files == n, "store has %d *.age files, expected %d" % (files, n))
    age_hit, rel = sandbox.look_path(b"age", env, os.fsencode(cwd))
    require(age_hit is not None and not rel, "age does not resolve on PATH")
    before = snapshot.tree(root.b)
    want_err_missing = b'Error: secret "' + MISSING + b'" was not found\n'

    samples = {lb: {"found": [], "missing": []} for lb, _ in a.binaries}
    to_writer: dict = {lb: [] for lb, _ in a.binaries}
    for i in range(a.warmup + a.runs):
        for case in ("found", "missing"):
          for label, binary in a.binaries:
            reset_sub(root)
            if a.fresh_substitutes:
                shutil.rmtree(root.bindir, ignore_errors=True)
                sandbox.install_substitutes(root, tools, names)
            name = target if case == "found" else MISSING
            inv = runner.Invocation(binary=binary, argv=[b"--timeout=0", name], env=env, cwd=cwd, deadline=60)
            t_wall = time.time()
            res = runner.run(inv, root, tools)
            what = "size %d %s %s run %d" % (n, label, case, i)
            require(not res.step_failures and not res.pending and not res.leftovers and not res.pipes_held,
                    what + ": processes or pipes outlived the binary", res)
            require(res.stdout == b"", what + ": stdout not empty", res)
            recs = [r for r in read_records(root) if r["tool"] not in (b"age", b"age-keygen")]
            clip = os.path.join(root.sub, "clipboard")
            if case == "found":
                require(res.status == ("exit", 0), what + ": status", res)
                require(res.stderr == b"", what + ": stderr not empty", res)
                require([r["tool"] for r in recs] == [b"pbcopy"], what + ": children %r" % [r["tool"] for r in recs])
                oc = recs[0].get("outcome", {})
                require(oc.get("in_sha256") == fixtures.digest(values[target]) and oc.get("exit") == 0,
                        what + ": writer outcome %r" % oc)
                with open(clip, "rb") as f:
                    require(f.read() == values[target], what + ": clipboard does not hold the value")
                if i >= a.warmup:
                    to_writer[label].append(recs[0]["time"] - t_wall)
            else:
                require(res.status == ("exit", 1), what + ": status", res)
                require(res.stderr == want_err_missing, what + ": stderr", res)
                require(recs == [], what + ": children %r" % [r["tool"] for r in recs])
                require(not os.path.exists(clip), what + ": clipboard written")
            if i >= a.warmup:
                samples[label][case].append(res.elapsed)

    after = snapshot.tree(root.b)
    d = snapshot.diff(before, after)
    require(not (d["added"] or d["removed"] or d["changed"]), "size %d: run root changed: %r" % (n, d))
    require(count_age(root) == n, "size %d: store size changed" % n)
    out = {
        "size": n,
        "store_files": files,
        "highest_path": os.fsdecode(highest[len(root.b) + 1:]),
        "target_name": target.decode(),
        "missing_name": MISSING.decode(),
        "age_on_path": os.fsdecode(age_hit),
        "age_realpath": os.path.realpath(os.fsdecode(age_hit)),
        "by_binary": {lb: {"found": stats(samples[lb]["found"]), "missing": stats(samples[lb]["missing"]),
                           "found_to_writer": stats(to_writer[lb])} for lb, _ in a.binaries},
        "loadavg_before": [round(x, 2) for x in load_before],
        "loadavg_after": [round(x, 2) for x in os.getloadavg()],
    }
    if not a.keep:
        sandbox.remove_tree(root.path)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rec", required=True)
    ap.add_argument("--python", required=True)
    ap.add_argument("--age-dir", required=True)
    ap.add_argument("--fzf-dir", help="unused; accepted for symmetry with main.py")
    ap.add_argument("--binary", required=True, action="append", help="[LABEL=]PATH; several run on one store")
    ap.add_argument("--age-version", default="v1.3.1", help="the pinned age's version, asserted before measuring")
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sizes", default="20,100,500")
    ap.add_argument("--runs", type=int, default=15)
    ap.add_argument("--warmup", type=int, default=1)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--age-substitute", action="store_true", help="recording age substitutes (instrument variant)")
    ap.add_argument("--fresh-substitutes", action="store_true", help="write the substitutes anew before each run")
    a = ap.parse_args()
    a.binaries = [tuple(b.split("=", 1)) if "=" in b else ("binary", b) for b in a.binary]
    if len({lb for lb, _ in a.binaries}) != len(a.binaries):
        print("each --binary needs its own label")
        return 2

    for _, binary in a.binaries:
        with open(binary, "rb") as f:
            if b"makeCWrapper" in f.read():
                # SAFE-5: a wrapped binary puts real tools ahead of every substitute.
                print("refusing %s: it is a wrapper, the benchmark runs unwrapped executables only" % binary)
                return 2
    tools = sandbox.Tools(rec=a.rec, python=a.python, age_dir=a.age_dir)
    # EV-12: the pinned age, asserted (its own version line, run with an environment built from nothing).
    age_path = os.path.join(a.age_dir, "age")
    got = subprocess.run([age_path, "--version"], stdin=subprocess.DEVNULL, capture_output=True, env={}, timeout=30)
    age_version = got.stdout.decode("utf-8", "replace").strip()
    if got.returncode != 0 or age_version != a.age_version:
        print("FAIL the age in %s reports %r (status %d), expected %r" % (a.age_dir, age_version, got.returncode,
                                                                        a.age_version))
        return 1
    os.makedirs(a.work, mode=0o700, exist_ok=True)
    work = sandbox.invocation_dir(a.work, 'bench')  # one work directory per invocation
    sizes = [int(s) for s in a.sizes.split(",") if s]
    rng = random.SystemRandom()
    summary = {"machine": MACHINE, "binaries": {lb: {"path": b, "realpath": os.path.realpath(b),
                                                     "sha256": core.sha(open(b, "rb").read())} for lb, b in a.binaries},
               "age_dir": a.age_dir, "age_version": age_version, "runs": a.runs, "warmup": a.warmup, "started": time.time(), "sizes": [],
               "age_substitute": a.age_substitute, "fresh_substitutes": a.fresh_substitutes}
    try:
        for n in sizes:
            summary["sizes"].append(bench_size(n, a, tools, work, rng))
    except BenchFailure as e:
        print("FAIL " + str(e))
        summary["failure"] = str(e)
        with open(a.out, "w") as f:
            json.dump(summary, f, indent=1)
        return 1
    summary["finished"] = time.time()
    with open(a.out, "w") as f:
        json.dump(summary, f, indent=1)

    print("machine %s, %d runs per case after %d warm-up, one store per size for %s; age %s" % (
        MACHINE, a.runs, a.warmup, ", ".join("%s %s" % (lb, summary["binaries"][lb]["realpath"]) for lb, _ in a.binaries),
        age_version))
    print("%6s %6s  %-9s %-8s %9s %9s %9s   %s" % ("size", "files", "binary", "case", "median", "min", "max",
                                                   "name / age on PATH"))
    for s in summary["sizes"]:
        for lb, _ in a.binaries:
            for case, label in (("found", "found"), ("missing", "missing"), ("found_to_writer", "to-writer")):
                c = s["by_binary"][lb][case]
                extra = {"found": s["target_name"] + " @ " + s["highest_path"], "missing": s["missing_name"],
                         "found_to_writer": "(found: start to pbcopy substitute start)"}[case]
                print("%6d %6d  %-9s %-8s %7.1fms %7.1fms %7.1fms   %s" % (
                    s["size"], s["store_files"], lb, label, c["median_ms"], c["min_ms"], c["max_ms"], extra))
        print("%6s %6s  age %s -> %s; load %s -> %s" % ("", "", s["age_on_path"], s["age_realpath"],
                                                       s["loadavg_before"], s["loadavg_after"]))
    print("summary written to %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
