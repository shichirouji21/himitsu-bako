"""The command's lifetime under signals (C2, A7, W1, W2; Lead #30 PD-1, PD-2).

Invariant: from the installation of the handlers until the process is gone,
for any number of SIGINT/SIGTERM/SIGHUP at any instant, the command ends by
the first one caught, prints nothing after it, and leaves no child and no
.hb-* file; a signal after a commit's rename leaves the new record complete.
Witnesses: a signal while discovery runs beyond its bound; a second signal,
the same or another, while a child ignores SIGTERM; a signal while each other
kind of child is held; a seeded random series of saves and reveals over 24
records with one or two signals at random delays."""

import os
import random
import signal

from . import scenario
from ..core import Call, sha
from ..runner import Step
from .. import expect as E

PORT = ("port",)
SIGS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
NAMES = [b"s%02d" % i for i in range(24)]


def store24(ctx):
    ctx.make_store(ctx.ident.file_bytes)
    for i, n in enumerate(NAMES):
        ctx.secret(n, ctx.value(n), "Many%04d" % i)
    ctx.clipboard(ctx.canary + b"-new")


def leftovers_of_ours(ctx, o):
    """.hb-* files anywhere under the store (W1/W2 temporaries)."""
    return [p for p in o["tree"] if os.path.basename(p).startswith(b".hb-")]


def clean_end(ctx, o, sig, stderr_prefix=b""):
    E.status(ctx, o, "signal", int(sig))
    if o["stderr"] != stderr_prefix:
        ctx.fail("stderr %r, expected %r (nothing after the signal)" % (o["stderr"], stderr_prefix))
    E.stdout(ctx, o, b"")
    E.no_pending(ctx, o)
    if leftovers_of_ours(ctx, o):
        ctx.fail("temporary files left: %r" % leftovers_of_ours(ctx, o))


def expected_set(values):
    return frozenset((n, len(v), sha(v)) for n, v in values.items())


def recovered_set(o):
    return frozenset((bytes.fromhex(r["name_hex"]), r["value_len"], r["value_sha256"])
                     for r in o["recovered"].values() if "name_hex" in r)


def age_held(**kw):
    return {"age": {"steps": {"decrypt": {"default": kw}}}}


# ------------------------------------------------------------ PD-1: discovery beyond its bound

for sig in SIGS:
    def expect(ctx, obs, sig=sig):
        clean_end(ctx, obs[0], sig)
        E.unchanged(ctx, obs[0])

    scenario("lt-signal-during-discovery-24-%s" % sig.name.lower(), setup=store24,
             calls=[Call([b"--timeout=0", b"s23"], tools=age_held(hold="held"),
                         steps=[Step("wait_hold", "held", timeout=20), Step("sleep", 0.5), Step("signal", int(sig))])],
             expect=expect, sides=PORT, tags=("C2", "A7", "lifetime"))


# ------------------------------------------------------------ PD-2: a second signal during the cleanup

for first, second in ((signal.SIGTERM, signal.SIGTERM), (signal.SIGINT, signal.SIGHUP), (signal.SIGTERM, signal.SIGINT),
                      (signal.SIGHUP, signal.SIGTERM)):
    def setup(ctx):
        ctx.standard_store()

    def expect(ctx, obs, first=first):
        clean_end(ctx, obs[0], first)
        E.unchanged(ctx, obs[0])

    scenario("lt-second-signal-%s-then-%s" % (first.name.lower(), second.name.lower()), setup=setup,
             calls=[Call([b"--timeout=0", b"alpha"], tools=age_held(do="hang_ignore_term"),
                         steps=[Step("sleep", 1.0), Step("signal", int(first)), Step("sleep", 0.3),
                                Step("signal", int(second), optional=True)])],
             expect=expect, sides=PORT, tags=("C2", "A7", "lifetime"))


# ------------------------------------------------------------ a signal while each other kind of child is held

HELD = [
    # label, argv, stdin, the tool held, the output written before the hold
    ("fzf", [b"--timeout=0"], b"", "fzf", b""),
    ("reader", [b"-s"], b"gamma\n", "pbpaste", b"Secret name: "),
    ("writer", [b"--timeout=0", b"alpha"], b"", "pbcopy", b""),
]

for label, argv, stdin, tool, prefix in HELD:
    for sig in SIGS:
        def calls(ctx, argv=argv, stdin=stdin, tool=tool, sig=sig):
            action = {"hold": "held"}
            if tool == "fzf":
                action.update(do="select_name", name_hex=b"alpha".hex())
            return [Call(argv, stdin=stdin, tools={tool: {"default": action}},
                         steps=[Step("wait_hold", "held", timeout=20), Step("signal", int(sig))])]

        def expect(ctx, obs, sig=sig, prefix=prefix):
            clean_end(ctx, obs[0], sig, prefix)
            E.unchanged(ctx, obs[0])
            E.clipboard_writes(ctx, obs[0], [])

        scenario("lt-signal-%s-held-%s" % (label, sig.name.lower()),
                 setup=lambda ctx: (ctx.standard_store(), ctx.clipboard(ctx.canary + b"-new")),
                 calls=calls, expect=expect, sides=PORT, tags=("C2", "A7", "lifetime"))


# ------------------------------------------------------------ the seeded random series

SEED = 20261216
CASES = 32
COMMANDS = {
    # label: (argv, stdin, tools, normal stderr, records after a normal end (None: unchanged))
    "save-new": ([b"-s"], b"newname\n", {}, b'Secret name: Saved "newname".\n', b"newname"),
    "save-existing": ([b"-s"], b"s05\n", {}, b'Secret name: Saved "s05".\n', b"s05"),
    "reveal-name": ([b"--timeout=0", b"s17"], b"", {}, b"", None),
    "reveal-fzf": ([b"--timeout=0"], b"", {"fzf": {"default": {"do": "select_name", "name_hex": b"s11".hex()}}}, b"", None),
}


def random_case(i, label, sigs, delays):
    argv, stdin, tools, normal, saved = COMMANDS[label]

    def calls(ctx):
        steps = []
        for s, d in zip(sigs, delays):
            steps += [Step("sleep", d, optional=True), Step("signal", int(s), optional=True)]
        return [Call(argv, stdin=stdin, tools=tools, steps=steps, deadline=60)]

    def expect(ctx, obs):
        o = obs[0]
        before = {n: ctx.value(n) for n in NAMES}
        after = dict(before)
        if saved is not None:
            after[saved] = ctx.canary + b"-new"
        if o["status"] == ["exit", 0]:
            E.stderr(ctx, o, normal)
            E.records(ctx, o, after)
        elif o["status"] == ["signal", int(sigs[0])]:
            if not normal.startswith(o["stderr"]):
                ctx.fail("stderr %r is not a prefix of the normal output %r" % (o["stderr"], normal))
            # Before the commit's rename the old store; after it the new record, complete.
            got = recovered_set(o)
            if got not in (expected_set(before), expected_set(after)):
                ctx.fail("store after the signal is neither the old one nor the complete new one: %r" % sorted(got))
        else:
            ctx.fail("status %r: neither a normal end nor the first signal %s" % (o["status"], int(sigs[0])))
        E.stdout(ctx, o, b"")
        E.no_pending(ctx, o)
        if leftovers_of_ours(ctx, o):
            ctx.fail("temporary files left: %r" % leftovers_of_ours(ctx, o))

    scenario("lt-random-%03d" % i, setup=store24, calls=calls, expect=expect, sides=PORT,
             tags=("C2", "A7", "lifetime", "random"),
             note="%s, signals %s at %s s" % (label, [s.name for s in sigs], [round(d, 3) for d in delays]))


_rng = random.Random(SEED)
for _i in range(CASES):
    _label = _rng.choice(sorted(COMMANDS))
    _sigs = [_rng.choice(SIGS) for _ in range(_rng.choice((1, 2)))]
    _delays = [round(_rng.uniform(0.0, 1.2), 3)] + [round(_rng.uniform(0.0, 0.4), 3) for _ in _sigs[1:]]
    random_case(_i, _label, _sigs, _delays)


# ------------------------------------------------------------ D17: SIGINT or SIGHUP ignored on entry

def d17(sig):
    """Started with `sig` ignored. Call 0, at the save prompt the signal is
    sent: 1.1.0 keeps ignoring it and ends on end of input; the port ends by
    it with no further output and nothing left. Call 1, a reveal with the
    signal still ignored on entry: the clipboard writer's disposition for it,
    recorded on both sides (1.1.0 passes the ignore on; the port's tools get
    the default)."""
    def setup(ctx):
        ctx.standard_store()
        ctx.clipboard(ctx.canary + b"-new")

    def calls(ctx):
        return [Call([b"-s"], stdin=b"", keep_stdin_open=True, ignore_signals=(int(sig),),
                     steps=[Step("wait_stderr", rb"Secret\ name:\ $"), Step("signal", int(sig)),
                            Step("sleep", 0.3, optional=True), Step("close_stdin", optional=True)]),
                Call([b"--timeout=0", b"alpha"], ignore_signals=(int(sig),))]

    def expect(ctx, obs):
        o, r = obs
        if ctx.side == "baseline":
            E.exit_fail(ctx, o)
            E.stderr(ctx, o, b"Secret name: " + E.err(b"secret name must not be empty"))
        else:
            E.status(ctx, o, "signal", int(sig))
            E.stderr(ctx, o, b"Secret name: ")
            E.no_pending(ctx, o)
        E.unchanged(ctx, o)
        E.exit_ok(ctx, r, 1)
        E.clipboard(ctx, r, ctx.value(b"alpha"), 1)
        w = [c for c in r["children"] if c["tool"] == "pbcopy"]
        want = [int(sig)] if ctx.side == "baseline" else []
        got = [x for x in (w[0]["ignored"] if w else []) if int(x) == int(sig)]
        if len(w) != 1 or got != want:
            ctx.fail("call 1: pbcopy's ignored signals %r, expected %s for signal %d"
                     % ([c["ignored"] for c in w], want, int(sig)))

    scenario("d17-%s-ignored-on-entry" % sig.name.lower(), setup=setup, calls=calls, expect=expect,
             tags=("d-row", "D17"))


d17(signal.SIGINT)
d17(signal.SIGHUP)
