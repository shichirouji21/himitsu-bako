"""Failures of the command's own channels and starts (Lead #30): a tool that
resolves but cannot be started (PD-5: Go's "fork/exec <path>: <cause>"), a
stdout or stderr whose reader is gone (PD-6, D12: a non-zero status and no
trace), recipient.txt that cannot be compared with identity.txt (PD-9: the
save refuses), and an environment entry without '=' (PD-10)."""

import os

from . import scenario
from ..core import Call
from .. import expect as E

PORT = ("port",)


def store_ab(ctx):
    ctx.standard_store()
    ctx.clipboard(ctx.canary + b"-new")


def tool_path(ctx, name):
    return os.fsencode(os.path.join(ctx.root.bindir, name))


def pick(name):
    return {"fzf": {"default": {"do": "select_name", "name_hex": name.hex()}}}


# ------------------------------------------------------------ PD-5: a start that fails

def cannot_start(label, argv, stdin, broken, message, sides=("baseline", "port"), tools=None):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        E.stdout(ctx, o, b"")
        E.stderr(ctx, o, message(ctx))
        E.unchanged(ctx, o)
        E.clipboard_writes(ctx, o, [])
        E.no_pending(ctx, o)

    scenario("start-fails-" + label, setup=store_ab,
             calls=[Call(argv, stdin=stdin, broken=broken, tools=tools or {})], expect=expect, sides=sides,
             tags=("C10", "A5", "INV-07"))


def fork_exec(ctx, name):
    return b"fork/exec " + tool_path(ctx, name) + b": no such file or directory"


cannot_start("writer", [b"--timeout=0", b"alpha"], b"", ("pbcopy",), lambda ctx: E.err(fork_exec(ctx, "pbcopy")))
cannot_start("reader", [b"-s"], b"gamma\n", ("pbpaste",), lambda ctx: b"Secret name: " + E.err(fork_exec(ctx, "pbpaste")))
# C9: any fzf failure is "no secret selected".
cannot_start("fzf", [b"--timeout=0"], b"", ("fzf",), lambda ctx: E.err(b"no secret selected"))
cannot_start("age", [b"--timeout=0", b"alpha"], b"", ("age",),
             lambda ctx: E.err(b"age failed: " + fork_exec(ctx, "age")), sides=PORT)
cannot_start("age-keygen", [b"-s"], b"gamma\n", ("age-keygen",),
             lambda ctx: E.err(b"age failed: " + fork_exec(ctx, "age-keygen")), sides=PORT)


# ------------------------------------------------------------ PD-6: stdout or stderr with no reader

def dead_channel(label, argv, stdin, dead, status, setup=store_ab, tools=None, changes=None):
    def calls(ctx):
        return [Call(argv, stdin=stdin, dead_stdout=(dead == "stdout"), dead_stderr=(dead == "stderr"), tools=tools or {})]

    def expect(ctx, obs):
        o = obs[0]
        E.status(ctx, o, "exit", status)
        # No trace: nothing reaches the other channel either.
        E.stdout(ctx, o, b"")
        E.stderr(ctx, o, b"")
        E.no_pending(ctx, o)
        if changes:
            changes(ctx, o)
        else:
            E.unchanged(ctx, o)
        if [p for p in o["tree"] if os.path.basename(p).startswith(b".hb-")]:
            ctx.fail("temporary files left")

    scenario("dead-%s-%s" % (dead, label), setup=setup, calls=calls, expect=expect, sides=PORT, tags=("D12", "INV-07"))


dead_channel("version", [b"--version"], b"", "stdout", 1)
dead_channel("help", [b"-h"], b"", "stderr", 1)
dead_channel("flag-error", [b"--bogus"], b"", "stderr", 1)
dead_channel("not-found", [b"--timeout=0", b"ghost"], b"", "stderr", 1)
dead_channel("save-prompt", [b"-s"], b"gamma\n", "stderr", 1)
dead_channel("first-save-notice", [b"-s"], b"gamma\n", "stderr", 1, setup=lambda ctx: ctx.clipboard(ctx.canary),
             # The directory step of C7 ran before the notice; nothing else was created.
             changes=lambda ctx, o: E.tree_changes(ctx, o, added=[rb"store", rb"store/secrets"]))
dead_channel("delete-notice", [b"-d"], b"", "stderr", 1, tools=pick(b"alpha"),
             changes=lambda ctx, o: E.tree_changes(ctx, o, removed=[rb"store/secrets/secret\.Fixt0001\.age"]))
# A reveal writes nothing of its own: a dead stdout changes nothing (the writer's stdout is the command's).
dead_channel("reveal-quiet", [b"--timeout=0", b"alpha"], b"", "stderr", 0,
             changes=lambda ctx, o: (E.unchanged(ctx, o), E.clipboard(ctx, o, ctx.value(b"alpha"))))


# ------------------------------------------------------------ PD-9: W3 cannot compare

def recipient_loop():
    """recipient.txt is a link to itself: the comparison with identity.txt
    fails (ELOOP), and the save refuses before writing (the baseline's open
    fails with the same cause; D8: the operation's name)."""
    def setup(ctx):
        store_ab(ctx)
        os.remove(ctx.path("store", "recipient.txt"))
        os.symlink("recipient.txt", ctx.path("store", "recipient.txt"))

    def expect(ctx, obs):
        o = obs[0]
        E.exit_fail(ctx, o)
        op = b"open" if ctx.side == "baseline" else b"stat"
        E.stderr(ctx, o, E.err(b"failed to write age recipient: " + op + b" " + ctx.root.pb("store", "recipient.txt")
                               + b": too many levels of symbolic links"))
        E.unchanged(ctx, o)
        E.children(ctx, o, [])

    scenario("w3-recipient-link-loop", setup=setup, calls=[Call([b"-s"], stdin=b"gamma\n")], expect=expect,
             tags=("W3", "D8"))


recipient_loop()


# ------------------------------------------------------------ PD-10: an environment entry without '='

def env_without_equals(label, argv, stdin, tools, expect_ok):
    def expect(ctx, obs):
        expect_ok(ctx, obs[0])

    scenario("env-entry-without-equals-" + label, setup=store_ab,
             calls=[Call(argv, stdin=stdin, tools=tools, raw_env=(b"HB_NO_EQUALS_SIGN",))], expect=expect,
             tags=("C6", "INV-07"))


env_without_equals("reveal", [b"--timeout=0", b"alpha"], b"", {},
                   lambda ctx, o: (E.exit_ok(ctx, o), E.stderr(ctx, o, b""), E.clipboard(ctx, o, ctx.value(b"alpha"))))
env_without_equals("save", [b"-s"], b"gamma\n", {},
                   lambda ctx, o: (E.exit_ok(ctx, o), E.stderr(ctx, o, b'Secret name: Saved "gamma".\n')))


# ------------------------------------------------------------ SIGCHLD ignored on entry (Lead #30, notes)

def sigchld_ignored(label, argv, stdin, tools, ok):
    """The binary inherits SIGCHLD as ignored (the kernel may then reap its
    children by itself): both binaries still run their tools and finish."""
    import signal as _signal
    scenario("sigchld-ignored-on-entry-" + label, setup=store_ab,
             calls=[Call(argv, stdin=stdin, tools=tools, ignore_signals=(int(_signal.SIGCHLD),))],
             expect=lambda ctx, obs: ok(ctx, obs[0]), tags=("A7",))


sigchld_ignored("reveal", [b"--timeout=0", b"alpha"], b"", {},
                lambda ctx, o: (E.exit_ok(ctx, o), E.stderr(ctx, o, b""), E.clipboard(ctx, o, ctx.value(b"alpha"))))
sigchld_ignored("save", [b"-s"], b"gamma\n", {},
                lambda ctx, o: (E.exit_ok(ctx, o), E.stderr(ctx, o, b'Secret name: Saved "gamma".\n'),
                                E.records(ctx, o, {b"alpha": ctx.value(b"alpha"), b"bravo": ctx.value(b"bravo"),
                                                   b"gamma": ctx.canary + b"-new"})))
sigchld_ignored("fzf", [b"--timeout=0"], b"", pick(b"bravo"),
                lambda ctx, o: (E.exit_ok(ctx, o), E.clipboard(ctx, o, ctx.value(b"bravo"))))
