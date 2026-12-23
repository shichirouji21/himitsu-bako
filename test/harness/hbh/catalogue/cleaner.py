"""E8: the clipboard cleaner (INV-05, CL1-CL8).

Process tests through the port's hidden entry: the harness is the parent and
writes the handoff itself, with sub-second delays; outcomes are polled under a
deadline, never waited for by a fixed sleep. Every "did not clear" case has a
sibling that clears (cl3-clears). CL4's "exits in time" is measured against a
reader that hangs, a writer that hangs and tools that ignore SIGTERM; each
measurement is recorded in the observation ("cl4_after_deadline") and printed
by the run's summary. End-to-end: the parent's stdout a pipe, a terminal that
hangs up (a pseudo-terminal), overlapping cleaners (CL7), and the instants
of a cleaner's start (docs/contract.md, CL6): t0 (no cleaner once the command ends), t1 (the
start fails), t2 (a signal or the parent's death during the handoff, a
cleaner that dies during it) and t4 (a signal after the notice)."""

import os
import signal
import time

from . import scenario
from ..core import Call, run_aside
from ..runner import Step
from .. import expect as E
from .. import procs

PORT = ("port",)
ARG = b"--internal-clipboard-cleaner"
CL4_CEILING = 10.0
SIGS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def handoff(delay_ms: int, secret: bytes, length: int | None = None) -> bytes:
    n = len(secret) if length is None else length
    return b"HBC1 %d %d\n" % (delay_ms, n) + secret


def entry(stdin: bytes, **kw) -> Call:
    """The cleaner itself, started by the harness through the hidden entry."""
    kw.setdefault("with_age", False)
    return Call([ARG], stdin=stdin, **kw)


def clip_store(value_of):
    """No store is needed by the cleaner; the clipboard holds what value_of gives."""
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        v = value_of(ctx)
        if v is not None:
            ctx.clipboard(v)
    return setup


def clear_time_from_start(o) -> float | None:
    """When the clearing write happened, counted from the cleaner's start."""
    t = o["clipboard_write_times"]
    return None if not t else round(o["elapsed"] + t[-1], 3)


# ------------------------------------------------------------------ CL3: the decision, each with its sibling

def decision(name, *, clip, secret, delay_ms=200, clears, children=None, tools=None, subst=None, stdin=None, note="",
             max_elapsed=None):
    def calls(ctx):
        s = secret(ctx)
        return [entry(stdin(ctx) if stdin else handoff(delay_ms, s), tools=tools or {}, subst=subst)]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stdout(ctx, o, b"")
        E.stderr(ctx, o, b"")
        E.clipboard_writes(ctx, o, [b""] if clears else [])
        want = children if children is not None else (["pbpaste", "pbcopy"] if clears else ["pbpaste"])
        E.children(ctx, o, want)
        E.no_pending(ctx, o)
        if max_elapsed is not None and o["elapsed"] > max_elapsed:
            ctx.fail("the cleaner lived %.3f s, more than %.1f s" % (o["elapsed"], max_elapsed))
        if clears:
            t = clear_time_from_start(o)
            # The delay is waited in full before the clipboard is touched.
            if t is None or t < delay_ms / 1000.0:
                ctx.fail("cleared %r s after the start, before the delay of %d ms" % (t, delay_ms))
        for c in o["children"]:
            # As a tool started by the cleaner sees it: the cleaner leads its own
            # session, no terminal, its own stderr (here the harness's; the null
            # device when a reveal starts it, see cl2-*), nothing extra.
            tool_view_ok(ctx, c, "binary-stderr")

    scenario(name, setup=clip_store(clip), calls=calls, expect=expect, sides=PORT, tags=("E8", "CL3"), note=note)


def tool_view_ok(ctx, c, stderr):
    want_in, want_out = ("null", "fifo") if c["tool"] == "pbpaste" else ("fifo", stderr.replace("stderr", "stdout"))
    got = {k: c[k] for k in ("parent_leads_session", "tty", "stdin", "stdout", "stderr", "extra_fds")}
    if got != {"parent_leads_session": True, "tty": False, "stdin": want_in, "stdout": want_out, "stderr": stderr,
               "extra_fds": []}:
        ctx.fail("tool %s started by the cleaner: %r" % (c["tool"], got))


SECRET = lambda ctx: ctx.value(b"alpha")
decision("cl3-clears", clip=SECRET, secret=SECRET, clears=True, note="the sibling of every no-clear case")
decision("cl3-changed-kept", clip=lambda ctx: b"something else", secret=SECRET, clears=False)
decision("cl3-prefix-kept", clip=lambda ctx: ctx.value(b"alpha")[:-1], secret=SECRET, clears=False)
decision("cl3-longer-kept", clip=lambda ctx: ctx.value(b"alpha") + b"\n", secret=SECRET, clears=False)
# The same length with one byte flipped (a comparison by length would clear).
decision("cl3-one-byte-flipped-kept", clip=lambda ctx: ctx.value(b"alpha")[:-1] + bytes([ctx.value(b"alpha")[-1] ^ 1]),
         secret=SECRET, clears=False)
# The reader prints exactly the secret but exits non-zero: the read did not succeed.
decision("cl3-reader-prints-secret-then-fails-kept", clip=SECRET, secret=SECRET, clears=False,
         tools={"pbpaste": {"default": {"do": "output_exit", "code": 1}}})
decision("cl3-empty-clipboard-kept", clip=lambda ctx: b"", secret=SECRET, clears=False)
# C-1: given an empty secret the cleaner ends at once, before its (here 12 s) delay.
decision("cl3-empty-secret-ends-at-once", clip=lambda ctx: b"", secret=lambda ctx: b"", clears=False, children=[],
         delay_ms=12000, max_elapsed=5.0)
decision("cl3-reader-fails-kept", clip=SECRET, secret=SECRET, clears=False,
         tools={"pbpaste": {"default": {"do": "exit", "code": 1}}})
decision("cl3-reader-missing-kept", clip=SECRET, secret=SECRET, clears=False, children=[], subst=("pbcopy",))
decision("cl3-writer-missing-kept", clip=SECRET, secret=SECRET, clears=False, subst=("pbpaste",))
decision("cl3-writer-fails", clip=SECRET, secret=SECRET, clears=False, children=["pbpaste", "pbcopy"],
         tools={"pbcopy": {"default": {"do": "exit", "code": 1}}})
decision("cl3-binary-secret-clears", clip=lambda ctx: bytes(range(256)) * 4 + ctx.canary,
         secret=lambda ctx: bytes(range(256)) * 4 + ctx.canary, clears=True)
decision("cl3-big-secret-clears", clip=lambda ctx: ctx.canary * ((1 << 20) // len(ctx.canary) + 1),
         secret=lambda ctx: ctx.canary * ((1 << 20) // len(ctx.canary) + 1), clears=True, note="above a pipe buffer")
decision("cl3-big-secret-one-byte-short-kept", clip=lambda ctx: ctx.canary * ((1 << 20) // len(ctx.canary) + 1),
         secret=lambda ctx: ctx.canary * ((1 << 20) // len(ctx.canary) + 1) + b"x", clears=False)

# An incomplete handoff ends the cleaner at once (no wait, no tool, CL3): it
# announces 20 s and must be gone well before (10 s leaves room for a slow
# start on a loaded machine).
for label, data in (
        ("short", lambda ctx: handoff(20000, ctx.value(b"alpha"), len(ctx.value(b"alpha")) + 1)),
        ("long", lambda ctx: handoff(20000, ctx.value(b"alpha"), len(ctx.value(b"alpha")) - 1)),
        ("empty-input", lambda ctx: b""),
        ("no-newline", lambda ctx: b"HBC1 20000 5"),
        ("bad-magic", lambda ctx: b"HBC2 20000 5\nalpha"),
        ("bad-delay", lambda ctx: b"HBC1 -5 5\nalpha"),
        ("bad-length", lambda ctx: b"HBC1 20000 +5\nalpha"),
        ("extra-field", lambda ctx: b"HBC1 20000 5 0\nalpha")):
    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b"")
        E.no_children(ctx, o)
        E.clipboard_writes(ctx, o, [])
        E.no_pending(ctx, o)
        if o["elapsed"] > 10.0:
            ctx.fail("an incomplete handoff took %.3f s to end (no wait expected)" % o["elapsed"])

    scenario("cl3-incomplete-handoff-%s" % label, setup=clip_store(SECRET),
             calls=lambda ctx, data=data: [entry(data(ctx))], expect=expect, sides=PORT, tags=("E8", "CL3"))


# ------------------------------------------------------------------ CL4: bounded lifetime, measured

def bounded(name, tools, clears_attempted, note, tags=()):
    delay_ms = 300

    def calls(ctx):
        return [entry(handoff(delay_ms, ctx.value(b"alpha")), tools=tools, deadline=40)]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.clipboard_writes(ctx, o, [])
        E.children(ctx, o, ["pbpaste", "pbcopy"] if clears_attempted else ["pbpaste"])
        # The hung tool was ended and reaped: nothing of the run is left.
        E.no_pending(ctx, o)
        after = round(o["elapsed"] - delay_ms / 1000.0, 3)
        o["cl4_after_deadline"] = after
        if after > CL4_CEILING:
            ctx.fail("the cleaner ended %.3f s after its deadline, above CL4's %.0f s" % (after, CL4_CEILING))

    # Serial: these measure the cleaner, not the harness's own parallel load.
    scenario(name, setup=clip_store(SECRET), calls=calls, expect=expect, sides=PORT,
             tags=("E8", "CL4", "serial") + tuple(tags), note=note)


bounded("cl4-reader-hangs", {"pbpaste": {"default": {"do": "hang"}}}, False, "reader hangs")
bounded("cl4-reader-ignores-term", {"pbpaste": {"default": {"do": "hang_ignore_term"}}}, False, "reader ignores SIGTERM")
bounded("cl4-writer-hangs", {"pbcopy": {"default": {"do": "hang"}}}, True, "writer hangs")
bounded("cl4-writer-ignores-term", {"pbcopy": {"default": {"do": "hang_ignore_term"}}}, True, "writer ignores SIGTERM")
# The reader (3 s) stays well inside its 4.5 s bound, and the shared 6 s
# budget, not the reader, sets the worst case: the writer that ignores
# SIGTERM is stopped when the budget runs out, then killed a second later.
bounded("cl4-worst-case", {"pbpaste": {"default": {"delay_ms": 3000}}, "pbcopy": {"default": {"do": "hang_ignore_term"}}},
        True, "a slow reader inside its bound, then a writer that ignores SIGTERM")


# ------------------------------------------------------------------ CL5: cancellation during the wait and during a tool

def signal_now(ctx, sig):
    """A step: send the signal, noting when."""
    def fn(pid):
        ctx.notes["sig_wall"] = time.time()
        os.kill(pid, int(sig))
    return fn


for sig in SIGS:
    def expect(ctx, obs, sig=sig):
        o = obs[0]
        E.status(ctx, o, "signal", int(sig))
        E.no_children(ctx, o)
        E.clipboard_writes(ctx, o, [])
        E.no_pending(ctx, o)
        # Promptly: ended within 0.5 s of the signal, long before the 20 s deadline.
        after = o["started_wall"] + o["elapsed"] - ctx.notes.get("sig_wall", 0)
        o["cl5_end_after_signal"] = round(after, 3)
        if after > 0.5:
            ctx.fail("the cleaner ended %.3f s after the signal" % after)

    # The signal goes only once the cleaner has read its whole handoff (it is then in its wait),
    # never after a fixed sleep.
    scenario("cl5-signal-during-wait-%s" % sig.name.lower(), setup=clip_store(SECRET),
             calls=lambda ctx, sig=sig: [entry(handoff(20000, ctx.value(b"alpha")),
                                               steps=[Step("stdin_drained", timeout=30),
                                                      Step("call_pid", signal_now(ctx, sig))])],
             expect=expect, sides=PORT, tags=("E8", "CL5"))

    def expect_tool(ctx, obs, sig=sig):
        o = obs[0]
        E.status(ctx, o, "signal", int(sig))
        E.children(ctx, o, ["pbpaste"])
        E.clipboard_writes(ctx, o, [])
        E.no_pending(ctx, o)

    scenario("cl5-signal-while-reader-runs-%s" % sig.name.lower(), setup=clip_store(SECRET),
             calls=lambda ctx, sig=sig: [entry(handoff(100, ctx.value(b"alpha")),
                                               tools={"pbpaste": {"default": {"hold": "held"}}},
                                               steps=[Step("wait_hold", "held"), Step("signal", int(sig))])],
             expect=expect_tool, sides=PORT, tags=("E8", "CL5"))


def pending_cleaner_signalled(sig):
    """CL5 as a user meets it: the reveal has ended (its notice says the
    handoff is complete), its cleaner waits; the signal ends it promptly and
    the clipboard keeps the secret past the deadline."""
    def after(ctx):
        def fn():
            found = [p for p in (procs.info(pid) for pid in procs.all_pids()) if p is not None
                     and p.argv[1:] == [ARG] and p.exe and p.exe.startswith(ctx.root.b + b"/")]
            ctx.notes["found"] = len(found)
            if len(found) != 1:
                return
            pid = found[0].pid
            t = time.monotonic()
            os.kill(pid, int(sig))
            while procs.alive(pid) and time.monotonic() - t < 3:
                time.sleep(0.005)
            ctx.notes["gone_after"] = round(time.monotonic() - t, 3)
        return fn

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr(ctx, o, b"Clipboard will be cleared in 2s.\n")
        if ctx.notes.get("found") != 1:
            ctx.fail("expected one pending cleaner, found %r" % ctx.notes.get("found"))
        gone = ctx.notes.get("gone_after")
        o["cl5_pending_gone_after"] = gone
        if gone is None or gone > 0.5:
            ctx.fail("the signalled cleaner took %r s to end" % gone)
        # Past the deadline (settle), the clipboard still holds the secret.
        E.clipboard_writes(ctx, o, [ctx.value(b"alpha")])
        E.clipboard(ctx, o, ctx.value(b"alpha"))

    scenario("cl5-pending-cleaner-signalled-%s" % sig.name.lower(), setup=lambda ctx: ctx.standard_store(names=(b"alpha",)),
             calls=lambda ctx: [Call([b"--timeout=2", b"alpha"], after_exit=after(ctx), settle=4)],
             expect=expect, tags=("E8", "CL5"), sides=PORT)


for sig in SIGS:
    pending_cleaner_signalled(sig)


# ------------------------------------------------------------------ CL7: overlapping cleaners

def overlap(name, first_ms, second_secret, second_timeout, *, a_clears, writes, settle):
    """Cleaner A (the hidden entry, for alpha) is started first and handed its
    handoff only after a reveal of second_secret with --timeout=second_timeout
    (cleaner B) has finished, so A's deadline (first_ms after that) and B's
    keep their order however long the reveal takes on a loaded machine."""
    def setup(ctx):
        ctx.standard_store(names=(b"alpha", b"beta"))
        ctx.clipboard(ctx.value(b"alpha"))

    def calls(ctx):
        call = entry(b"", keep_stdin_open=True, settle=settle, with_age=True)

        def reveal():
            ctx.notes["aside"] = run_aside(ctx, call, [b"--timeout=%d" % second_timeout, second_secret])

        call.steps = [Step("call", reveal), Step("send_stdin", handoff(first_ms, ctx.value(b"alpha"))),
                      Step("close_stdin")]
        return [call]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        aside = ctx.notes.get("aside") or {}
        if aside.get("status") != ["exit", 0] or aside.get("stderr") != b"Clipboard will be cleared in %ds.\n" % second_timeout:
            ctx.fail("the second reveal: %r" % aside)
        E.clipboard_writes(ctx, o, [w(ctx) for w in writes])
        own = sorted(c["tool"] for c in o["children"] if c["parent_is_binary"])
        if own != (["pbcopy", "pbpaste"] if a_clears else ["pbpaste"]):
            ctx.fail("cleaner A ran %r" % own)
        E.no_pending(ctx, o) if not settle else None

    scenario(name, setup=setup, calls=calls, expect=expect, sides=PORT, tags=("E8", "CL7"))


EMPTY = lambda ctx: b""
# A's delay counts from the end of the second reveal: B (1 s) clears 3 s before
# A reads; or A (1 s) reads 4 s before B (5 s) reads.
overlap("cl7-different-secrets-b-first", 4000, b"beta", 1, a_clears=False, settle=2,
        writes=[lambda ctx: ctx.value(b"beta"), EMPTY])
overlap("cl7-different-secrets-a-first", 1000, b"beta", 5, a_clears=False, settle=16,
        writes=[lambda ctx: ctx.value(b"beta"), EMPTY])
overlap("cl7-same-secret-earlier-clears", 1000, b"alpha", 5, a_clears=True, settle=16,
        writes=[lambda ctx: ctx.value(b"alpha"), EMPTY])


# ------------------------------------------------------------------ end to end (CL2, CL6)

def e2e_clears(name, *, tty=False, timeout=1, tags=()):
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        if not tty:
            E.stderr(ctx, o, b"Clipboard will be cleared in %ds.\n" % timeout)
            # CL2: the cleaner never holds the parent's stdout or stderr.
            if o["pipes_held"]:
                ctx.fail("the command's stdout or stderr stayed open after it ended")
        E.clipboard_writes(ctx, o, [ctx.value(b"alpha"), b""])
        E.children(ctx, o, ["pbcopy", "pbpaste", "pbcopy"])
        # CL2 as the tools the pending cleaner started record it: its own
        # session, no terminal, the null device for its stdout and stderr.
        late = [c for c in o["children"] if not c["parent_is_binary"]]
        if len(late) != 2:
            ctx.fail("expected the cleaner's reader and writer, got %r" % [c["tool"] for c in late])
        for c in late:
            tool_view_ok(ctx, c, "null")

    scenario(name, setup=setup, calls=[Call([b"--timeout=%d" % timeout, b"alpha"], tty=tty, settle=timeout + 12)],
             expect=expect, tags=("E8",) + tuple(tags))


e2e_clears("cl2-parent-stdout-pipe")
# The terminal hangs up after the command ended (the runner closes the
# pseudo-terminal's master before settling): the cleaner, in a session of its
# own, still clears. A cleaner left in the command's session is signalled
# when the command, which leads that session, ends.
e2e_clears("cl2-terminal-hangup-still-clears", tty=True, tags=("pty",))


def c10_failed_write():
    """C10: a signal while the writer is held ends the writer, the write fails,
    and no cleaner is ever scheduled: the start of a cleaner is never reached
    (unlike t0, where the start is reached and refused)."""
    for sig in SIGS:
        def expect(ctx, obs, sig=sig):
            o = obs[0]
            E.status(ctx, o, "signal", int(sig))
            E.stderr(ctx, o, b"")
            E.no_pending(ctx, o)
            E.clipboard_writes(ctx, o, [])

        scenario("c10-no-cleaner-after-failed-write-%s" % sig.name.lower(),
                 setup=lambda ctx: ctx.standard_store(names=(b"alpha",)),
                 calls=[Call([b"--timeout=5", b"alpha"], tools={"pbcopy": {"default": {"hold": "held"}}},
                             steps=[Step("wait_hold", "held"), Step("signal", int(sig))])],
                 expect=expect, sides=PORT, tags=("E8", "C10"))


c10_failed_write()


def t0(runs=10):
    """t0: no start once the spawner is closed (a start already under way completes, is detached and
    survives: t4). The writer is held;
    SIGTERM to the command; the cleanup asks the writer to stop, and it waits
    300 ms and then reports success, so the main thread goes on to start the
    cleaner after the spawner was closed: the start is refused, nothing is
    printed, the command ends by the signal, no cleaner exists. A build whose
    spawner never closes starts one (l1-spawner-never-closes)."""
    def expect(ctx, obs):
        for i, o in enumerate(obs):
            E.status(ctx, o, "signal", int(signal.SIGTERM), i)
            E.stderr(ctx, o, b"", i)
            E.no_pending(ctx, o, i)
            E.clipboard_writes(ctx, o, [], i)

    scenario("cl6-t0-closed-spawner-refuses-cleaner", setup=lambda ctx: ctx.standard_store(names=(b"alpha",)),
             calls=[Call([b"--timeout=5", b"alpha"],
                         tools={"pbcopy": {"default": {"hold": "held", "term_exit": {"code": 0, "after_ms": 300}}}},
                         steps=[Step("wait_hold", "held"), Step("signal", int(signal.SIGTERM))], settle=1)
                    for _ in range(runs)],
             expect=expect, sides=PORT, tags=("E8", "CL6"))


t0()


def t1():
    """t1: the cleaner cannot be started (the staged executable lost its
    execute permission while the writer was held): the baseline's warning,
    status 0, no notice, no cleaner."""
    def calls(ctx):
        def unexecutable():
            for n in os.listdir(ctx.path("sub", "exe")):
                p = ctx.path("sub", "exe", n)
                if os.path.isfile(p):
                    os.chmod(p, 0o400)
        return [Call([b"--timeout=5", b"alpha"], tools={"pbcopy": {"default": {"hold": "held"}}},
                     steps=[Step("wait_hold", "held"), Step("call", unexecutable), Step("release", "held")], settle=1)]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        exe = [n for n in os.listdir(ctx.path("sub", "exe")) if os.path.isfile(ctx.path("sub", "exe", n))]
        path = os.fsencode(ctx.path("sub", "exe", exe[0])) if exe else b"?"
        E.stderr(ctx, o, b"Warning: could not schedule clipboard clear: fork/exec " + path + b": permission denied\n")
        E.clipboard(ctx, o, ctx.value(b"alpha"))
        E.no_pending(ctx, o)

    scenario("cl6-t1-start-fails", setup=lambda ctx: ctx.standard_store(names=(b"alpha",)), calls=calls,
             expect=expect, tags=("E8", "CL6"))


t1()


def t1_removed():
    """t1 with the executable removed (an upgrade replaced it meanwhile): the
    cleaner cannot start, whether the path cannot be read (macOS) or the
    start fails (Linux): CL6's warning, status 0, no notice, no cleaner. Port
    only: the cause text is each runtime's own."""
    def calls(ctx):
        def remove():
            for n in os.listdir(ctx.path("sub", "exe")):
                p = ctx.path("sub", "exe", n)
                if os.path.isfile(p):
                    os.remove(p)
        return [Call([b"--timeout=5", b"alpha"], tools={"pbcopy": {"default": {"hold": "held"}}},
                     steps=[Step("wait_hold", "held"), Step("call", remove), Step("release", "held")], settle=1)]

    def expect(ctx, obs):
        o = obs[0]
        E.exit_ok(ctx, o)
        E.stderr_re(ctx, o, rb"\AWarning: could not schedule clipboard clear: [^\n]+\n\Z")
        E.clipboard(ctx, o, ctx.value(b"alpha"))
        E.no_pending(ctx, o)

    scenario("cl6-t1-executable-removed", setup=lambda ctx: ctx.standard_store(names=(b"alpha",)), calls=calls,
             expect=expect, sides=PORT, tags=("E8", "CL6"))


t1_removed()

BIG = 16 << 20  # far above any pipe buffer: the parent blocks in the handoff while the cleaner is stopped


def big_store(ctx):
    ctx.make_store(ctx.ident.file_bytes)
    ctx.secret(b"big", big_value(ctx), "Fixt0001")


def big_value(ctx):
    return (ctx.canary * (BIG // len(ctx.canary) + 1))[:BIG]


# The handoff can only be met by looking for it: the cleaner is the program itself, so nothing can stand
# in for it, and it must be found and stopped in the milliseconds that the handoff takes. A harness that
# is not scheduled then misses it. So a case reveals up to this many times, until it has met the handoff.
HANDOFF_REVEALS = 5
NOTICE = b"Clipboard will be cleared in 30s.\n"


def stop_cleaner(ctx, timeout=30.0, proof=1.0):
    """A step, with the clipboard writer held: release the writer, whose end starts the cleaner, and
    poll the binary's children in a tight loop until the cleaner has exec'd; then stop it (SIGSTOP).
    The handoff is met when the binary cannot end after that and the cleaner has unread bytes: the
    binary is blocked writing to a cleaner that does not read. One that had finished the handoff ends
    within milliseconds, so one that ends in the `proof` seconds was met too late, or not at all; its
    cleaner is continued afterwards. One that cannot end while the cleaner has nothing to read is not in
    the handoff; that cleaner is continued at once. This is a guard for a state that was not met here in
    123,555 stops: a cleaner stopped before its exec is complete would keep the binary in the start of it,
    where it handles no signal."""
    def fn(binary_pid):
        with open(ctx.path("sub", "release", "held"), "wb"):
            pass
        end = time.monotonic() + timeout
        while ctx.notes["found"] is None and time.monotonic() < end:
            for c in procs.children(binary_pid):
                p = procs.info(c)
                if p is not None and p.argv[1:] == [ARG]:
                    os.kill(c, signal.SIGSTOP)
                    ctx.notes["found"] = c
                    break
            else:
                if not procs.alive(binary_pid):
                    return
        end = time.monotonic() + proof
        while time.monotonic() < end:
            if not procs.alive(binary_pid):
                return
            time.sleep(0.005)
        # Unread bytes stay there: a cleaner that was stopped inside a read can still be given what the pipe
        # holds, but the binary has the rest of the 16 MiB behind it and fills the pipe again.
        if procs.unread_stdin(ctx.notes["found"]):
            ctx.notes["stopped"] = ctx.notes["found"]
        else:
            os.kill(ctx.notes["found"], signal.SIGCONT)
    return fn


def handoff_reveals(ctx, action):
    """The calls of a case that needs the cleaner stopped during the handoff: reveals of the big secret,
    until one in which that was met. `action`: the steps after that; the others end without them."""
    for n in range(HANDOFF_REVEALS):
        ctx.notes.update(found=None, stopped=None, left=None, reveals=n + 1)
        yield Call([b"--timeout=30", b"big"], tools={"pbcopy": {"default": {"hold": "held"}}},
                   steps=[Step("wait_hold", "held", timeout=30), Step("call_pid", stop_cleaner(ctx), timeout=40)] + action(),
                   after_exit=resume_cleaner(ctx), settle=45, deadline=90)
        if ctx.notes["stopped"]:
            return


def judge_handoff(ctx, obs, value, judge):
    """`judge` for the reveal in which the handoff was met, the last one. Every other reveal was an
    ordinary one and is judged as that, completely; a wrong one fails the case. Notes how many reveals
    there were, and on which the first failure was."""
    met, failed_on = bool(ctx.notes.get("stopped")), None
    for n, o in enumerate(obs):
        before = len(ctx.failures)
        if met and n == len(obs) - 1:
            judge(o)
        else:
            E.exit_ok(ctx, o, n)
            E.stdout(ctx, o, b"", n)
            E.stderr(ctx, o, NOTICE, n)
            E.unchanged(ctx, o, n)
            E.clipboard_writes(ctx, o, [value, b""], n)
            if [p["argv"][1:] for p in o["pending"]] != [["--internal-clipboard-cleaner"]] or o["leftovers"]:
                ctx.fail("call %d: an ordinary reveal leaves its cleaner and nothing else, and that ends: pending %r, left %r"
                         % (n, [p["argv"] for p in o["pending"]], [p["argv"] for p in o["leftovers"]]))
        if failed_on is None and len(ctx.failures) > before:
            failed_on = n + 1
    if not met:
        ctx.fail("the cleaner was never seen, so the stage was not reached (%d reveals)" % len(obs))
    if obs:
        obs[0].update(handoff_reveals=len(obs), handoff_failed_on=failed_on)


def resume_cleaner(ctx):
    """After the binary ended: continue the stopped cleaner if it still exists
    (checked by its argv, so that no other process is signalled)."""
    def fn():
        pid = ctx.notes.get("found")
        p = procs.info(pid) if pid else None
        ctx.notes["alive_before_resume"] = p is not None and p.argv[1:] == [ARG]
        if ctx.notes["alive_before_resume"]:
            os.kill(pid, signal.SIGCONT)
            ctx.notes["resumed"] = True
            # Its handoff was cut short, so it ends at once (CL3), long before the 30 s of its delay.
            end = time.monotonic() + 4
            while ctx.notes.get("stopped") and procs.alive(pid) and time.monotonic() < end:
                time.sleep(0.005)
            ctx.notes["left"] = bool(ctx.notes.get("stopped")) and procs.alive(pid)
    return fn


def t2(name, action, expect_status, expect_stderr_re, note, gone_before_resume=True):
    def calls(ctx):
        return handoff_reveals(ctx, lambda: action(ctx))

    def expect(ctx, obs):
        judge_handoff(ctx, obs, big_value(ctx), lambda o: judge(ctx, o))

    def judge(ctx, o):
        E.status(ctx, o, *expect_status)
        E.stderr_re(ctx, o, expect_stderr_re)
        # The reveal's write only. That no clear comes later rests on the cleaner having ended (below),
        # not on the time watched, which is shorter than its delay.
        E.clipboard_writes(ctx, o, [big_value(ctx)])
        if ctx.notes.get("left") or o["leftovers"]:
            ctx.fail("a cleaner was left: it had not ended 4 s after the harness continued it (%r), left at the end %r"
                     % (ctx.notes.get("left"), [p["argv"] for p in o["leftovers"]]))
        # When the parent's cleanup ends the stopped cleaner, it is gone before the harness
        # would continue it; when the parent is killed outright, it is still there, stopped.
        if ctx.notes.get("alive_before_resume") == gone_before_resume:
            ctx.fail("the stopped cleaner was %s before the harness continued it"
                     % ("still there" if gone_before_resume else "already gone"))

    scenario(name, setup=big_store, calls=calls, expect=expect, sides=PORT, tags=("E8", "CL6", "serial"), note=note)


def kill_stopped(ctx):
    def fn():
        pid = ctx.notes.get("stopped")
        p = procs.info(pid) if pid else None
        if p is not None and p.argv[1:] == [ARG]:
            os.kill(pid, signal.SIGKILL)
    return [Step("sleep", 0.2, optional=True), Step("call", fn, optional=True)]


for sig in SIGS:
    # t2: a caught signal during the handoff: stopAll ends the stopped cleaner
    # (SIGKILL after the bound: a stopped process does not act on SIGTERM).
    t2("cl6-t2-signal-during-handoff-%s" % sig.name.lower(),
       lambda ctx, sig=sig: [Step("sleep", 0.2, optional=True), Step("signal", int(sig), optional=True)],
       ("signal", int(sig)), rb"\A\Z", "a caught signal while the parent is blocked writing the handoff")
# The parent killed outright during the handoff: the cleaner, continued, sees
# fewer bytes than announced and ends without a clipboard write (CL3).
t2("cl6-t2-parent-killed-during-handoff", lambda ctx: [Step("sleep", 0.2, optional=True), Step("signal", int(signal.SIGKILL), optional=True)],
   ("signal", int(signal.SIGKILL)), rb"\A\Z", "SIGKILL to the parent during the handoff", gone_before_resume=False)
# The cleaner dies during the handoff: the write fails; the warning, status 0, no notice (CL6).
t2("cl6-t2-cleaner-dies-during-handoff", kill_stopped, ("exit", 0),
   rb"\AWarning: could not schedule clipboard clear: [^\n]+\n\Z", "the cleaner killed while the parent writes")


def cleaner_started(ctx):
    """An until-step: the binary's cleaner exists (a child running the hidden entry)."""
    def fn(binary_pid):
        for c in procs.children(binary_pid):
            p = procs.info(c)
            if p is not None and p.argv[1:] == [ARG]:
                ctx.notes["cleaner"] = c
                return True
        return False
    return fn


def t4():
    """t4: the signal lands while the parent, already detached from its
    cleaner, is alive: its stderr pipe is full before the start, so its notice
    blocks. Once the cleaner exists the handoff (a few bytes) is complete
    within a moment, and the parent stays blocked. Outcome: the command ends by
    the signal and prints nothing; the cleaner survives and clears at its
    deadline. A build that does not detach the cleaner loses it to the
    cleanup (cl6-no-detach)."""
    for sig in SIGS:
        def expect(ctx, obs, sig=sig):
            o = obs[0]
            E.status(ctx, o, "signal", int(sig))
            E.stderr(ctx, o, b"")
            if len(o["pending"]) != 1 or o["pending"][0]["argv"][1:] != ["--internal-clipboard-cleaner"]:
                ctx.fail("expected the detached cleaner pending, got %r" % [p["argv"] for p in o["pending"]])
            E.clipboard_writes(ctx, o, [ctx.value(b"alpha"), b""])

        scenario("cl6-t4-signal-to-detached-parent-%s" % sig.name.lower(),
                 setup=lambda ctx: ctx.standard_store(names=(b"alpha",)),
                 calls=lambda ctx, sig=sig: [Call([b"--timeout=2", b"alpha"], full_stderr=True, settle=14,
                                                  steps=[Step("until", cleaner_started(ctx), timeout=30),
                                                         Step("sleep", 0.3), Step("signal", int(sig))])],
                 expect=expect, sides=PORT, tags=("E8", "CL6"))


t4()
