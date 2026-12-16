"""Runs of the throwaway spikes of Q5 and Q7 (side "spike", main.py --spike)."""

import os
from concurrent.futures import ThreadPoolExecutor

from . import scenario
from ..core import Call
from .. import core, expect as E


def q5(n, runs=11, mode=b"q5"):
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda i: ctx.secret(b"bench-%04d" % i, ctx.value(b"bench-%04d" % i), "S%07d" % i), range(1, n + 1)))

    def calls(ctx):
        found = [Call([mode, ctx.root.pb("store"), b"bench-%04d" % n]) for _ in range(runs)]
        missing = [Call([mode, ctx.root.pb("store"), b"bench-missing"]) for _ in range(runs)]
        return found + missing

    def expect(ctx, obs):
        for i, o in enumerate(obs):
            if i < runs:
                E.exit_ok(ctx, o, i)
                E.clipboard(ctx, o, ctx.value(b"bench-%04d" % n), i)
            else:
                E.exit_fail(ctx, o, i)
                if not o["stderr"].endswith(b'Error: secret "bench-missing" was not found\n'):
                    ctx.fail("call %d: stderr %r" % (i, o["stderr"]))
            E.no_pending(ctx, o, i)
            got = len([f for f in os.listdir(ctx.secrets) if f.endswith(".age")])
            if got != n:
                ctx.fail("store holds %d records, expected %d" % (got, n))

    scenario("spike-%s-%d" % (mode.decode(), n), setup=setup, calls=calls, expect=expect, sides=("spike",),
             tags=("spike", "serial"))


for n in (20, 100, 500):
    q5(n)
    q5(n, mode=b"q5nocf")
    q5(n, mode=b"q5cx")


def q5_fds(mode):
    """Which descriptors each concurrently started age inherits (A7), seen
    through a recording age substitute in front of the real one."""
    n = 40

    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda i: ctx.secret(b"bench-%04d" % i, ctx.value(b"bench-%04d" % i), "S%07d" % i), range(1, n + 1)))

    def calls(ctx):
        return [Call([mode, ctx.root.pb("store"), b"bench-%04d" % n], subst=("pbcopy", "age"))]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        ages = [c for c in o["children"] if c["tool"] == "age"]
        if len(ages) != n + 1:
            ctx.fail("expected %d age runs, got %d" % (n + 1, len(ages)))
        bad = [(c["stdin"], c["stdout"], c["stderr"], c["extra_fds"]) for c in ages
               if c["extra_fds"] or c["stdin"] != "fifo" or c["stdout"] != "fifo" or c["stderr"] != "fifo"]
        if mode == b"q5nocf" and core.MACHINE == "linux":
            # The deliberate red case (B4): without close_fds and without the
            # close-on-exec pass, every age child on Linux inherits the GHC
            # runtime's two pipe ends. Asserted, so that the gate is green
            # when the control behaves as intended.
            leak = [c for c in ages if c["extra_fds"] == ["fifo", "fifo"]]
            if len(leak) != len(ages) or not ages:
                ctx.fail("expected every age child to inherit 2 extra pipe ends, got %r" % [c["extra_fds"] for c in ages[:3]])
        elif bad:
            ctx.fail("age children with unexpected descriptors (%d): %r" % (len(bad), bad[:3]))
        sig = sorted({(tuple(c["ignored"]), tuple(c["blocked"])) for c in o["children"]})
        if sig != [((), ())]:
            ctx.fail("signal state of children: %r" % sig)

    scenario("spike-%s-fds" % mode.decode(), setup=setup, calls=calls, expect=expect, sides=("spike",), tags=("spike",))


q5_fds(b"q5")
q5_fds(b"q5nocf")
q5_fds(b"q5cx")


def q7():
    def setup(ctx):
        pass

    def calls(ctx):
        return [Call([b"q7", b"parent", ctx.root.pb("sub", "bin", "pbcopy"), b"500"], settle=6)]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        if o["pipes_held"]:
            ctx.fail("the cleaner (or a child) kept the parent's stdout or stderr")
        err = o["stderr"]
        for needle in (b"q7: missing executable -> ", b"q7: non-executable file -> ", b"q7: handoff complete"):
            if needle not in err:
                ctx.fail("stderr lacks %r: %r" % (needle, err))
        if b"STARTED" in err:
            ctx.fail("a failed start went unnoticed: %r" % err)
        if len(o["pending"]) != 1:
            ctx.fail("expected one pending cleaner, got %d" % len(o["pending"]))
        else:
            c = o["pending"][0]
            if c["sid"] != c["pid"]:
                ctx.fail("cleaner not in its own session: %r" % c)
            fds = {fd: (kind, path) for fd, kind, path in c["fds"]}
            if fds.get(1, ("", ""))[1] != "/dev/null" or fds.get(2, ("", ""))[1] != "/dev/null":
                ctx.fail("cleaner stdout/stderr not the null device: %r" % fds)
        kids = o["children"]
        if [k["tool"] for k in kids] != ["pbcopy", "pbcopy"]:
            ctx.fail("children %r" % [k["tool"] for k in kids])
        elif not kids[0]["parent_is_binary"] or kids[1]["parent_is_binary"]:
            ctx.fail("unexpected parents %r" % [k["parent_is_binary"] for k in kids])

    scenario("spike-q7-cleaner-spawn", setup=setup, calls=calls, expect=expect, sides=("spike",), tags=("spike",))


q7()


def q5_diag():
    """One found call, to read the substitutes' start times (diagnosis of the
    found path's cost)."""

    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        for i in range(1, 21):
            ctx.secret(b"bench-%04d" % i, ctx.value(b"bench-%04d" % i), "S%07d" % i)

    for mode in (b"q5cx", b"q5cxp"):
        scenario("spike-%s-diag" % mode.decode(), setup=setup,
                 calls=lambda ctx, mode=mode: [Call([mode, ctx.root.pb("store"), b"bench-0020"]) for _ in range(5)],
                 expect=lambda ctx, obs: [E.exit_ok(ctx, o, i) for i, o in enumerate(obs)], sides=("spike",), tags=("spike",))


q5_diag()
