"""The command's lifetime under signals (C2, A7, W1, W2).

Invariant: from the installation of the handlers until the process is gone,
for any number of SIGINT/SIGTERM/SIGHUP at any instant, the command ends by
the first one caught, prints nothing after it, and leaves no child and no
.hb-* file; a signal after a commit's rename leaves the new record complete.
Witnesses: a signal while discovery runs beyond its bound; a second signal,
the same or another, while a child ignores SIGTERM; a signal while each other
kind of child is held; a seeded random series of saves and reveals over 24
records with one or two signals at random delays."""

import contextlib
import json
import os
import random
import re
import signal
import subprocess
import time

from . import scenario
from .. import core
from .. import procs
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


def age_noted(ctx, key):
    """An until-step: an age stand-in of this call has noted `key` in its outcome."""
    def fn(pid):
        d = ctx.path("sub", "records")
        for n in os.listdir(d):
            if n.endswith("-age.rec.out"):
                try:
                    with open(os.path.join(d, n)) as f:
                        if json.load(f).get(key):
                            return True
                except (OSError, ValueError):
                    pass
        return False
    return fn


@contextlib.contextmanager
def halted(pid, limit=10.0):
    """The command stopped, for reading it and signalling it: between a reading and a send to a running
    process the harness can lose the CPU for longer than the command's last wait, while a stopped one
    cannot change. Gives "stopped"; "ended" for a process that is exiting or has ended, which does not stop
    any more; "running" when it did neither within `limit` seconds. It is continued whatever happens, and
    what it was sent takes effect then."""
    os.kill(pid, signal.SIGSTOP)
    try:
        end = time.monotonic() + limit
        state = procs.halted(pid)
        while state == "running" and time.monotonic() < end:
            state = procs.halted(pid)
        yield state
    finally:
        os.kill(pid, signal.SIGCONT)


def at_own_end(ctx, pid, text, final_text):
    """Whether nothing is left to the stopped command but its own end (C2): its final text, given as a
    pattern, is out (for a reveal without a notice, which prints none: its clipboard writer has finished),
    and it has no child left, not even an ended one it has yet to collect, but a cleaner it handed over to."""
    if not re.fullmatch(final_text, text) or (not text and not writer_done(ctx.path("sub", "records"))):
        return False
    return all(b"--internal-clipboard-cleaner" in (p.argv if (p := procs.info(c)) else ()) for c in procs.children(pid))


def send_noted(ctx, pid, said, sig, final_text=None, childless=False):
    """Send the signal to the command while it is stopped, and note what was read of it (note_and_send).
    With `childless` nothing is sent while the stopped command still has a child: it is continued for a
    moment and stopped again, for 10 s at most."""
    end = time.monotonic() + 10
    while True:
        with halted(pid) as state:
            if not (childless and state == "stopped" and procs.children(pid)) or time.monotonic() > end:
                return note_and_send(ctx, pid, said, sig, final_text, state)
        run_until = time.monotonic() + 0.00005  # stopped again at once, it would not get to run at all
        while time.monotonic() < run_until:
            pass


def uncaught(pid, sig):
    """The signal ends the process by its default action, at once or when it is no longer blocked."""
    return procs.disposition(pid, int(sig)) in ("default", "blocked")


def note_and_send(ctx, pid, said, sig, final_text, state):
    """Note what is read of the command, and send it the signal if it is stopped: `sent_to` (its state, as
    halted gives it), the signal's `disposition`, the `text` it has written so far, and whether it was
    `starting` or `at_own_end`. One that has ended or could not be stopped is sent nothing."""
    ctx.notes["sent_to"] = state
    ctx.notes["disposition"] = procs.disposition(pid, int(sig)) if state == "stopped" else None
    # GHC's runtime catches SIGINT while it starts, and only SIGINT; the program then catches all three (D18).
    ctx.notes["starting"] = (state == "stopped" and procs.disposition(pid, int(signal.SIGINT)) == "caught"
                             and uncaught(pid, signal.SIGTERM) and uncaught(pid, signal.SIGHUP))
    ctx.notes["text"] = text = said()
    ctx.notes["at_own_end"] = state == "stopped" and final_text is not None and at_own_end(ctx, pid, text, final_text)
    ctx.notes["sig_wall"] = time.time()
    if state == "stopped":
        os.kill(pid, int(sig))


def reading(ctx):
    return "%s, %s" % (ctx.notes.get("disposition") or "disposition not read",
                       "at the command's own end" if ctx.notes.get("at_own_end") else "before the command's own end")


def age_held(**kw):
    return {"age": {"steps": {"decrypt": {"default": kw}}}}


# ------------------------------------------------------------ a signal during discovery beyond its bound

for sig in SIGS:
    def expect(ctx, obs, sig=sig):
        clean_end(ctx, obs[0], sig)
        E.unchanged(ctx, obs[0])

    scenario("lt-signal-during-discovery-24-%s" % sig.name.lower(), setup=store24,
             calls=[Call([b"--timeout=0", b"s23"], tools=age_held(hold="held"),
                         steps=[Step("wait_hold", "held", timeout=20), Step("sleep", 0.5), Step("signal", int(sig))])],
             expect=expect, sides=PORT, tags=("C2", "A7", "lifetime"))


# ------------------------------------------------------------ a second signal during the cleanup

for first, second in ((signal.SIGTERM, signal.SIGTERM), (signal.SIGINT, signal.SIGHUP), (signal.SIGTERM, signal.SIGINT),
                      (signal.SIGHUP, signal.SIGTERM)):
    def setup(ctx):
        ctx.standard_store()

    def expect(ctx, obs, first=first):
        clean_end(ctx, obs[0], first)
        E.unchanged(ctx, obs[0])
        if ctx.notes.get("at_second") != "stopped":
            ctx.fail("the second signal did not meet the cleanup: the command was %s" % ctx.notes.get("at_second"))

    def send_second(ctx, second):
        def fn(pid):
            with halted(pid) as state:
                ctx.notes["at_second"] = state
                if state == "stopped":
                    os.kill(pid, int(second))
        return fn

    scenario("lt-second-signal-%s-then-%s" % (first.name.lower(), second.name.lower()), setup=setup,
             calls=lambda ctx, first=first, second=second, send_second=send_second: [Call(
                 [b"--timeout=0", b"alpha"], tools=age_held(do="hang_ignore_term"),
                 # The first signal once an age child hangs that SIGTERM does not end, so that the cleanup
                 # takes a second; the second one once that child has received the cleanup's SIGTERM.
                 steps=[Step("until", age_noted(ctx, "hanging"), timeout=30), Step("signal", int(first)),
                        Step("until", age_noted(ctx, "got_term"), timeout=30), Step("call_pid", send_second(ctx, second))])],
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


# ------------------------------------------------------------ a signal while the real tool runs behind its substitute

# The process the program started must be the tool itself, not a parent of it: the program ends its
# children by process id, and a tool that was a grandchild would outlive it. The tool is held alive (a
# script takes its place, which ends by itself after 20 s), so that nothing depends on the machine's speed.
HELD_TOOL = """import os, signal, time
%s
open(os.path.join(%r, "real.%%d" %% os.getpid()), "w").close()
time.sleep(20)
"""


def real_age_held(label, prelude):
    def calls(ctx):
        holding = ctx.path("sub", "holding")
        tool = ctx.script("held-age", HELD_TOOL % (prelude, holding))

        def all_held(pid):
            return len([n for n in os.listdir(holding) if n.startswith("real.")]) == 2

        def parents(pid):
            held = [int(n[5:]) for n in os.listdir(holding) if n.startswith("real.")]
            ctx.notes["held"] = sorted(held)
            ctx.notes["children"] = sorted(procs.children(pid))

        return [Call([b"--timeout=0", b"alpha"], tools=age_held(real=tool),
                     steps=[Step("until", all_held, timeout=20), Step("call_pid", parents), Step("signal", int(signal.SIGTERM))])]

    def expect(ctx, obs):
        clean_end(ctx, obs[0], signal.SIGTERM)
        E.unchanged(ctx, obs[0])
        if not ctx.notes.get("held") or ctx.notes["held"] != ctx.notes["children"]:
            ctx.fail("the tools at work %r are not the program's children %r" % (ctx.notes.get("held"), ctx.notes.get("children")))

    scenario("lt-signal-real-age-held-%s" % label, setup=lambda ctx: ctx.standard_store(), calls=calls, expect=expect,
             sides=PORT, tags=("C2", "A7", "lifetime"))


real_age_held("ends-on-sigterm", "")
real_age_held("needs-sigkill", "signal.signal(signal.SIGTERM, signal.SIG_IGN)")


# ------------------------------------------------------------ a signal at the very start

# D18: a SIGINT while GHC's runtime is still
# starting, before the command has read a file or started a program, ends the
# port with status 252 and the runtime's one line instead of by the signal.
# Accepted only as core.d18_outcome states it (nothing else happened). Port
# only, like the other lifetime witnesses: how far each binary gets before a
# signal is timing, not behaviour (1.1.0, signalled 0.175 ms after launch, can
# still write the clipboard before its handler ends it), so the two are not
# compared; the ledger reports both outcomes.


def at_start(sig, runs, step_s):
    """The signal sent during start-up, call k at k * step_s after the launch
    (before the runtime, while it starts, before and after the program's
    handlers, before any child). Each run ends by the signal with nothing on
    either stream, or, for SIGINT only, takes D18's outcome; in both cases
    nothing was changed and nothing is left. The delay is only aimed: a signal
    can come later than that, when age already runs, so nothing is judged by
    it and an age child is allowed. The run reports how many runs took each
    outcome; it need not meet the window to pass."""
    def kill_after(delay):
        def fn(pid):
            end = time.monotonic() + delay
            while time.monotonic() < end:
                pass
            os.kill(pid, int(sig))
        return fn

    def expect(ctx, obs):
        counts = {"signal": 0, "runtime-252": 0}
        for i, o in enumerate(obs):
            if o["status"] == ["signal", int(sig)] and o["stderr"] == b"" and o["stdout"] == b"":
                E.no_children(ctx, o, i)
                E.unchanged(ctx, o, i)
                E.no_pending(ctx, o, i)
                counts["signal"] += 1
            elif sig == signal.SIGINT and core.d18_outcome(o):
                counts["runtime-252"] += 1
            else:
                ctx.fail("call %d: status %r, stdout %r, stderr %r, children %r: neither the end by the signal nor D18"
                         % (i, o["status"], o["stdout"], o["stderr"], [c["tool"] for c in o["children"]]))
        ctx.notes["startup_outcomes"] = counts
        if obs:
            obs[0]["startup_outcomes"] = counts

    tags = ("C2", "lifetime", "serial") + (("d18-line", "d-row", "D18") if sig == signal.SIGINT else ())
    scenario("lt-signal-at-start-%s" % sig.name.lower(), setup=lambda ctx: ctx.standard_store(),
             calls=[Call([b"--timeout=0", b"alpha"], steps=[Step("call_pid", kill_after(k * step_s))]) for k in range(runs)],
             expect=expect, sides=PORT, tags=tags)


# SIGINT densely (160 runs, every 25 us over the first 4 ms, before any child
# starts); SIGTERM and SIGHUP every 0.1 ms over the same 4 ms.
at_start(signal.SIGINT, 160, 0.000025)
at_start(signal.SIGTERM, 40, 0.0001)
at_start(signal.SIGHUP, 40, 0.0001)


# ------------------------------------------------------------ a signal at the command's own end

EXIT_SWEEP_RUNS = 200
EXIT_SWEEP_LEAST = 25  # sends at the command's own end that still found the signal caught
EXIT_SWEEP_LOST = 10  # at most one in so many of them may be lost (docs/maintainer.md, the command's own end)


def writer_done(records):
    for n in os.listdir(records):
        if n.endswith("-pbcopy.rec.out"):
            try:
                with open(os.path.join(records, n)) as f:
                    if "exit" in json.load(f):
                        return True
            except (OSError, ValueError):
                pass
    return False


def exit_sweep(sig, runs=EXIT_SWEEP_RUNS):
    """The signal sent at the command's own end. The writer is held; once it is released and the command has
    no child left, only that end remains: the cleanup, the instant in which the command gives the signals
    back, its final wait and its exit. No signal is sent before: while the stopped command still has a child,
    it is let run for a moment and stopped again.

    Some calls spread over 20 ms, well past the exit. The others are steered to the instant in which the
    signals are given back: a call that still found the signal caught moves the next one a little later, any
    other a little earlier. The time only aims; what is read of the stopped command says what a send met.
    SIGKILL has no such instant and is only spread.

    A command that has not ended ends by the signal. C2 allows one loss: a signal that was still caught, at
    the command's own end, whose handler does not get to run within the final wait. A command that drops what
    it caught there looks the same in every reading, but it drops most of them, so these sends are judged by
    their rate. A sweep with too few of them has not reached its state and fails. Any other loss fails."""
    spread = runs if sig == signal.SIGKILL else runs * 3 // 10

    def release_then_signal(ctx, k):
        def fn(pid, said):
            with open(ctx.path("sub", "release", "held"), "wb"):
                pass
            # The writer has finished: its outcome records an exit status (it is
            # also written earlier, while the writer holds, without one).
            outs = ctx.path("sub", "records")
            end = time.monotonic() + 10
            while time.monotonic() < end and not writer_done(outs):
                pass
            wait = k * 0.02 / spread if k < spread else ctx.notes.setdefault("steered", 0.0)
            t = time.monotonic() + wait
            while time.monotonic() < t:
                pass
            send_noted(ctx, pid, said, sig, final_text=b"", childless=True)
            sent = dict(to=ctx.notes["sent_to"], caught=ctx.notes["disposition"] == "caught", at_end=ctx.notes["at_own_end"],
                        reading="%s, aimed at %.2f ms" % (reading(ctx), wait * 1000))
            ctx.notes.setdefault("sends", {})[k] = sent
            if k >= spread:
                ctx.notes["steered"] = max(0.0, wait + (0.00004 if sent["caught"] else -0.00003))
        return fn

    def calls(ctx):
        return [Call([b"--timeout=0", b"alpha"], tools={"pbcopy": {"default": {"hold": "held"}}},
                     steps=[Step("wait_hold", "held"), Step("call_said", release_then_signal(ctx, k))])
                for k in range(runs)]

    def expect(ctx, obs):
        counts = {"by-signal": 0, "ended-before": 0, "caught-before": 0, "at-end": 0}
        lost, allowed = [], []
        for k, o in enumerate(obs):
            sent = ctx.notes.get("sends", {}).get(k, {"to": None})
            at_end = sent["to"] == "stopped" and sent["caught"] and sent["at_end"]
            if sent["to"] == "stopped" and o["status"] == ["signal", int(sig)] and o["stderr"] == b"":
                counts["by-signal"] += 1
            elif sent["to"] == "ended" and o["status"] == ["exit", 0] and o["stderr"] == b"":
                counts["ended-before"] += 1
            elif sent["to"] == "stopped" and o["status"] == ["exit", 0]:
                # One that was never handed over leaves the output of the normal end.
                (allowed if at_end and o["stderr"] == b"" else lost).append("call %d: %s%s" % (k, sent["reading"], ", then printed %r" % o["stderr"] if o["stderr"] else ""))
            else:
                ctx.fail("call %d: the command was %s when it was signalled, status %r, stderr %r" % (k, sent["to"], o["status"], o["stderr"]))
            counts["caught-before"] += sent["to"] == "stopped" and sent["caught"] and not sent["at_end"]
            counts["at-end"] += at_end
            E.no_pending(ctx, o, k)
            E.clipboard(ctx, o, ctx.value(b"alpha"), k)
        counts["lost"] = allowed
        if counts["by-signal"] == 0 or counts["ended-before"] == 0:
            ctx.fail("the sweep did not reach both sides of the exit: %r" % counts)
        if lost:
            ctx.fail("signals lost before the exit: %d that C2 does not allow: %s" % (len(lost), "; ".join(lost[:12])))
        if sig != signal.SIGKILL and counts["at-end"] < EXIT_SWEEP_LEAST:
            ctx.fail("the sweep reached its state too rarely: %d sends at the command's own end found the signal caught, at least %d are needed"
                     % (counts["at-end"], EXIT_SWEEP_LEAST))
        if len(allowed) * EXIT_SWEEP_LOST > counts["at-end"]:
            ctx.fail("signals lost before the exit: %d of the %d still caught at the command's own end, more than one in %d: %s"
                     % (len(allowed), counts["at-end"], EXIT_SWEEP_LOST, "; ".join(allowed[:12])))
        obs[0]["exit_sweep"] = counts

    scenario("lt-exit-sweep-%s" % sig.name.lower(), setup=lambda ctx: ctx.standard_store(), calls=calls,
             expect=expect, sides=PORT, tags=("C2", "lifetime", "serial"))


for sig in SIGS + (signal.SIGKILL,):
    exit_sweep(sig)


# ------------------------------------------------------------ reading a signal's disposition

def disposition_reading():
    """procs.disposition against this process's own known states, procs.pending against a child that
    blocks a signal, procs.halted against that child running, stopped and continued, against one that has
    ended and, on Linux, against one in a disk wait, and procs.unread_stdin against a child that never reads,
    on the machine that relies on them. An exiting process in a disk wait cannot be held still:
    for it the judgement is shown on written-down threads."""
    blocks = ("import signal, sys; signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGUSR2]); "
              "print('ready', flush=True); sys.stdin.read()")
    # The parent of a vfork waits as for the disk (state D) until its child ends: here, at the end of the input.
    waits = ("import ctypes, os, signal, sys; call = {'x86_64': 56, 'aarch64': 220}[os.uname().machine]; "
             "pid = ctypes.CDLL(None).syscall(call, 0x4000 | signal.SIGCHLD, 0, 0, 0, 0)\n"  # clone, CLONE_VFORK
             "if pid == 0: print('ready', flush=True); sys.stdin.read(); os._exit(0)\n"
             "os.waitpid(pid, 0)")

    def disk_wait(ctx):
        """The readings of a process in a disk wait: before a SIGSTOP, and after one, which it has not acted on."""
        child = procs.start([ctx.tools.python, "-I", "-c", waits], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            child.stdout.readline()
            with open("/proc/%d/stat" % child.pid) as f:
                state = f.read().rpartition(")")[2].split()[0]
            os.kill(child.pid, signal.SIGSTOP)
            return [("D", state), ("stopped", procs.halted(child.pid))]
        finally:
            os.kill(child.pid, signal.SIGCONT)
            child.stdin.close()
            child.wait(timeout=30)
            child.stdout.close()

    judged = [("stopped", [("T", False)] * 3), ("stopped", [("T", False), ("D", False)]), ("running", [("T", False), ("S", False)]),
              ("ended", [("Z", False)]), ("ended", [("Z", True), ("X", True)]), ("running", [("D", True)]), ("running", [("D", True), ("Z", True)]),
              ("running", [("R", True)]), ("running", [("T", False), ("D", True)]),
              ("running", [("Z", False), ("D", False)]), ("stopped", [("T", False), ("X", False)]), ("running", [("R", False)])]

    def expect(ctx, obs):
        sig, seen = signal.SIGUSR2, [(want, procs.halted_threads(threads)) for want, threads in judged]
        if not procs.IS_DARWIN:
            seen += disk_wait(ctx)
        states = [("default", signal.SIG_DFL), ("caught", lambda *a: None), ("ignored", signal.SIG_IGN), ("default", signal.SIG_DFL)]
        old = signal.getsignal(sig)
        try:
            for want, how in states:
                signal.signal(sig, how)
                seen.append((want, procs.disposition(os.getpid(), int(sig))))
            if not procs.IS_DARWIN:  # macOS does not tell a thread's mask
                signal.pthread_sigmask(signal.SIG_BLOCK, [sig])
                seen.append(("blocked", procs.disposition(os.getpid(), int(sig))))
                signal.pthread_sigmask(signal.SIG_UNBLOCK, [sig])
        finally:
            signal.signal(sig, old)
        seen.append((None, procs.disposition(1 << 23, int(sig))))  # above every system's highest process id
        ended = procs.start([ctx.tools.python, "-I", "-c", ""])  # ended, not yet collected
        limit = time.monotonic() + 30
        while procs.alive(ended.pid) and time.monotonic() < limit:
            time.sleep(0.005)
        seen.append(("ended", procs.halted(ended.pid)))
        if procs.IS_DARWIN:
            seen.append(("exiting", procs.disposition(ended.pid, int(sig))))
        ended.wait(timeout=30)
        child = procs.start([ctx.tools.python, "-I", "-c", blocks], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            child.stdout.readline()
            for want in ((None, None) if procs.IS_DARWIN else (False, True)):  # macOS does not tell
                seen.append((want, procs.pending(child.pid, int(sig))))
                os.kill(child.pid, sig)
            for send, want in ((None, "running"), (signal.SIGSTOP, "stopped"), (signal.SIGCONT, "running")):
                if send:
                    os.kill(child.pid, send)
                limit = time.monotonic() + 10
                while procs.halted(child.pid) != want and time.monotonic() < limit:
                    time.sleep(0.001)
                seen.append((want, procs.halted(child.pid)))
        finally:
            os.kill(child.pid, signal.SIGCONT)
            child.stdin.close()
            child.wait(timeout=30)
            child.stdout.close()
        # A child that never reads its input. (One that is stopped inside a read can still be given bytes.)
        child = procs.start([ctx.tools.python, "-I", "-c", "import time; print('ready', flush=True); time.sleep(60)"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            child.stdout.readline()
            seen.append((0, procs.unread_stdin(child.pid)))
            child.stdin.write(b"12345")
            child.stdin.flush()
            seen.append((5, procs.unread_stdin(child.pid)))
        finally:
            child.kill()
            child.wait(timeout=30)
            child.stdin.close()
            child.stdout.close()
        if any(want != got for want, got in seen):
            ctx.fail("signal states read wrong (known, read): %r" % seen)

    # Serial: it changes this process's own handlers, which only the main thread may.
    scenario("lt-disposition-reading", calls=[], expect=expect, sides=PORT, tags=("C2", "lifetime", "serial"))


disposition_reading()


# ------------------------------------------------------------ the seeded random series
#
# Delays are drawn against this machine's own timing: a "timeline" case first
# runs its command twice without a signal (a warm-up, since the first run of a
# freshly staged executable is slower on macOS, then the reference) and draws the signal's
# moment inside one of the windows that run shows: before the first child,
# while children start, after the last child started, after the end. The
# cleaner's short instants are reached from hold points instead, with a
# random offset: t1 (its start fails), t2 (the handoff, the cleaner stopped
# as soon as it exists), t4 (the notice seen). Each case's stage is
# classified from what that run observed (its own children's start times and
# the moment the signal was sent), not from the window aimed at; the run's
# summary prints the spread per stage, and a full series in which a stage was
# never hit fails.
# Every case aimed at a window can miss it: the machine's timing moves between the
# reference and the aimed run, and a SIGINT before the first child can take D18's
# outcome. So each stage also has a case that reaches it from a fact, not from a
# clock (certain_case; t2 and t4 have only such cases), and that fails by itself when
# it is classified elsewhere.

SEED = 20261216
CASES = 41
STAGES = ("before-children", "children", "after-last-child", "normal-end",
          "t1-start-failed", "t2-handoff", "t4-after-detach")
TIMELINE = {
    # label: (reference argv, reference stdin, argv, stdin, tools, normal stderr, saved name or None, timeout)
    "save-new": ([b"-s"], b"refname\n", [b"-s"], b"newname\n", {}, b'Secret name: Saved "newname".\n', b"newname", 0),
    # (the warm-up of save-new saves "warmname")
    "save-existing": ([b"-s"], b"s05\n", [b"-s"], b"s05\n", {}, b'Secret name: Saved "s05".\n', b"s05", 0),
    "reveal-name": ([b"--timeout=0", b"s17"], b"", [b"--timeout=0", b"s17"], b"", {}, b"", None, 0),
    "reveal-fzf": ([b"--timeout=0"], b"", [b"--timeout=0"], b"",
                   {"fzf": {"default": {"do": "select_name", "name_hex": b"s11".hex()}}}, b"", None, 0),
    "reveal-cleaner": ([b"--timeout=2", b"s17"], b"", [b"--timeout=2", b"s17"], b"", {},
                       b"Clipboard will be cleared in 2s.\n", None, 2),
}
NOTICE2 = b"Clipboard will be cleared in 2s.\n"
NOT_SCHEDULED = b"Warning: could not schedule clipboard clear: "
NOT_STARTED_LINE = re.compile(re.escape(NOT_SCHEDULED) + rb"fork/exec [^\n]*\n")  # the whole line after a failed start


def send_at(ctx, delay, sigs, gap, final_text):
    """The first step (one step, so that no round of the runner's loop comes
    between): note the launch, wait `delay`, send the first signal (noting
    when), and after `gap` the second one if any."""
    def fn(pid, said):
        ctx.notes["t_launch"] = time.monotonic()
        ctx.notes["launch_wall"] = time.time()
        t_end = ctx.notes["t_launch"] + delay
        nap = t_end - time.monotonic() - 0.002  # read once: a second reading can already be later
        if nap > 0:
            time.sleep(nap)
        while time.monotonic() < t_end:
            pass
        send_noted(ctx, pid, said, sigs[0], final_text)
        if len(sigs) > 1:
            time.sleep(gap)
            with halted(pid) as state:
                ctx.notes["second_sent_to"] = state
                if state == "stopped":
                    pending = procs.pending(pid, int(sigs[0]))
                    if pending is not None:
                        ctx.notes["first_pending_at_second"] = pending
                    ctx.notes["second"] = int(sigs[1])
                    # A SIGINT that met the starting runtime, then a signal nothing catches: it ends the
                    # command at once, wherever the runtime is on its way out.
                    if sigs[0] == signal.SIGINT and ctx.notes["starting"] and uncaught(pid, sigs[1]):
                        ctx.notes["d18_second"] = int(sigs[1])
                    os.kill(pid, int(sigs[1]))
    return fn


def mark_and_signal(ctx, sig, final_text=None):
    """A step: note the state of the process, then signal it."""
    return lambda pid, said: send_noted(ctx, pid, said, sig, final_text)


def own_children(o):
    return [(t, tool) for t, tool, ours in o["t_children"] if ours]


def classify(ctx, o, ref):
    """The stage a timeline case reached, from its own observation."""
    if o.get("d18"):
        return "d18"  # D18's outcome: counted apart, not a stage
    if o["status"] == ["exit", 0]:
        return "normal-end"
    if o["status"] == ["signal", ctx.notes["first"]] and o["pending"] and NOTICE2 not in o["stderr"]:
        return "t4-after-detach"
    t_sig = ctx.notes.get("sig_wall", 0) - o["started_wall"]
    mine = [t for t, _ in own_children(o) if t <= t_sig]
    if not mine:
        return "before-children"
    if len(mine) >= len(own_children(ref)):
        return "after-last-child"
    return "children"


def common_checks(ctx, o, normal, before, after, warning_ok=False):
    if ctx.notes["first"] == int(signal.SIGINT) and core.d18_outcome(o, ctx.notes.get("d18_second")):
        o["d18"] = True  # the runtime's start-up window (D18): nothing happened
        o["d18_cut_short"] = o["status"][0] == "signal"  # by the second signal, during the runtime's exit
        return
    # A command that had not ended when it was signalled ends by that signal. No exception is needed for the
    # instant of its exit, which not even SIGKILL can interrupt: a process that is exiting does not stop, so
    # it counts as ended (docs/maintainer.md). The one loss C2 allows, a caught signal at the command's own
    # end, is counted and printed; how often it may happen is judged by the exit sweeps.
    sent_to = ctx.notes.get("sent_to")
    if "running" in (sent_to, ctx.notes.get("second_sent_to")):
        ctx.fail("the command could not be stopped, so it was not sent %s" % ("the signal" if sent_to == "running" else "the second signal"))
    if sent_to == "stopped" and o["status"] == ["exit", 0]:
        # One that was never handed over leaves the output of the normal end: nothing after the send.
        if ctx.notes["disposition"] == "caught" and ctx.notes["at_own_end"] and o["stderr"] == ctx.notes["text"]:
            o["lost_at_own_end"] = reading(ctx)
        else:
            ctx.fail("the command had not ended when the signal was sent, yet it ended with status 0 (a swallowed signal; %s)" % reading(ctx))
    if sent_to == "ended" and o["status"] != ["exit", 0]:
        ctx.fail("the command had already ended when the signal was to be sent, yet its status is %r" % o["status"])
    E.stdout(ctx, o, b"")
    # Two different signals pending at the same time (C2): the kernel hands both over together, and the
    # command can end by the second. Counted apart, and only when the command caught the first signal when
    # it was sent and the kernel still listed it as pending when the second was sent. A first signal that
    # was blocked or ignored, or any missing reading (macOS tells nothing pending), leaves this a failure.
    second = ctx.notes.get("second")
    if (second != ctx.notes["first"] and o["status"] == ["signal", second]
            and ctx.notes.get("disposition") == "caught" and ctx.notes.get("first_pending_at_second") is True):
        o["by_second"] = True
    elif o["status"] not in (["exit", 0], ["signal", ctx.notes["first"]]):
        ctx.fail("status %r: neither a normal end nor the first signal %s (%s when it was sent; still pending when the second was sent: %s)"
                 % (o["status"], ctx.notes["first"], ctx.notes.get("disposition") or "state not read",
                    ctx.notes.get("first_pending_at_second", "no reading")))
    if not normal.startswith(o["stderr"]) and not (warning_ok and o["stderr"].startswith(NOT_SCHEDULED)):
        ctx.fail("stderr %r is not a prefix of the normal output %r" % (o["stderr"], normal))
    got = recovered_set(o)
    if got not in (expected_set(before), expected_set(after)):
        ctx.fail("store after the signal is neither the old one nor the complete new one: %r" % sorted(got))
    if leftovers_of_ours(ctx, o):
        ctx.fail("temporary files left: %r" % leftovers_of_ours(ctx, o))
    cleaner = [p for p in o["pending"] if p["argv"][1:] == ["--internal-clipboard-cleaner"]]
    if o["stderr"] == NOTICE2 or cleaner:
        # The cleaner was detached (the notice printed, or the signal came between the
        # detachment and the notice): it survives and clears (CL2).
        if not o["clipboard_writes"] or o["clipboard_writes"][-1]["len"] != 0:
            ctx.fail("the cleaner was detached but the clipboard was not cleared: %r" % o["clipboard_writes"])
        if [p for p in o["pending"] if p not in cleaner]:
            ctx.fail("processes other than the cleaner pending: %r" % [p["argv"] for p in o["pending"] if p not in cleaner])
    else:
        E.no_pending(ctx, o)


def timeline_case(i, label, sigs, window, frac, gap):
    ref_argv, ref_stdin, argv, stdin, tools, normal, saved, timeout = TIMELINE[label]

    def calls(ctx):
        ctx.notes["first"] = int(sigs[0])
        warm_stdin = b"warmname\n" if label == "save-new" else ref_stdin
        yield Call(ref_argv, stdin=warm_stdin, tools=tools, deadline=60, settle=timeout + 12 if timeout else 0)
        yield Call(ref_argv, stdin=ref_stdin, tools=tools, deadline=60, settle=timeout + 12 if timeout else 0)
        ref = ctx.observations[-1]
        kids = [t for t, _ in own_children(ref)]
        e = ref["elapsed"]
        c1, cn = (kids[0], kids[-1]) if kids else (e, e)
        # Window 2 is aimed at its first 70%: its late part often falls after the end on a slow machine.
        lo, hi = [(0.0, c1), (c1, cn), (cn, cn + 0.7 * (e - cn)), (e, 1.25 * e)][window]
        delay = lo + frac * max(0.0, hi - lo)
        ctx.notes["delay"] = round(delay, 4)
        yield Call(argv, stdin=stdin, tools=tools, deadline=60, settle=timeout + 12 if timeout else 0,
                   steps=[Step("call_said", send_at(ctx, delay, sigs, gap, re.escape(normal)), optional=True)])

    def expect(ctx, obs):
        warm, ref, o = obs
        E.exit_ok(ctx, warm, 0)
        E.exit_ok(ctx, ref, 1)
        before = {n: ctx.value(n) for n in NAMES}
        if label == "save-new":
            before[b"refname"] = ctx.canary + b"-new"
            before[b"warmname"] = ctx.canary + b"-new"
        if label == "save-existing":
            before[b"s05"] = ctx.canary + b"-new"
        after = dict(before)
        if saved is not None:
            after[saved] = ctx.canary + b"-new"
        common_checks(ctx, o, normal, before, after)
        o["l4_stage"] = classify(ctx, o, ref)
        kids = own_children(o)
        o["l4_aim"] = ("window %d of %s, delay %.4f s after launch (launch at +%.4f, signal at +%.4f, first child %s)"
                       " of a %.4f s reference (first child +%s)" % (
                           window, label, ctx.notes["delay"], ctx.notes.get("launch_wall", 0) - o["started_wall"],
                           ctx.notes.get("sig_wall", 0) - o["started_wall"], kids[0][0] if kids else "-",
                           ref["elapsed"], own_children(ref)[0][0] if own_children(ref) else "-"))

    # Serial: the delays are drawn against this machine's timing, which parallel scenarios would distort.
    scenario("lt-random-%03d" % i, setup=store24, calls=calls, expect=expect, sides=PORT,
             tags=("C2", "A7", "lifetime", "random", "serial", "d18-line"),
             note="%s, window %d, signals %s" % (label, window, [s.name for s in sigs]))


def store24_big(ctx):
    store24(ctx)
    ctx.secret(b"big", big24(ctx), "Many0099")


def big24(ctx):
    return (ctx.canary * ((16 << 20) // len(ctx.canary) + 1))[:16 << 20]


def certain_case(i, stage, sig, offset):
    """One stage, reached from a fact: a child that is held, an event that was seen, or the end of
    the process; the signal follows it at a random offset where that cannot change the stage. The
    one clock left is before the first child, where nothing can be held: a SIGTERM (D18 is about
    SIGINT only) at once after the launch, milliseconds before the first child of the reference
    run; a child that was faster than that is seen by the classification, and the case fails."""
    timeout, normal = (2, NOTICE2) if stage == "t1-start-failed" else (0, b"")
    argv = [b"--timeout=%d" % timeout, b"s17"]
    def signal_now(ctx, after_end=False):
        def fn(pid, said):
            # The runner reaps the process between steps; within this one an ended process stays a zombie.
            limit = time.monotonic() + 30
            while after_end and procs.alive(pid) and time.monotonic() < limit:
                time.sleep(0.001)
            send_noted(ctx, pid, said, sig, NOT_STARTED_LINE if stage == "t1-start-failed" else re.escape(normal))
        return fn

    def calls(ctx):
        ctx.notes["first"] = int(sig)
        yield Call(argv, deadline=60, settle=timeout + 12 if timeout else 0)
        held_writer = {"pbcopy": {"default": {"hold": "held"}}}
        tools, steps = {
            "before-children": ({}, []),
            "children": (age_held(hold="held"), [Step("wait_hold", "held", timeout=20), Step("sleep", offset)]),
            "after-last-child": (held_writer, [Step("wait_hold", "held", timeout=20), Step("sleep", offset)]),
            "normal-end": ({}, []),
            "t1-start-failed": (held_writer, [Step("wait_hold", "held", timeout=20), Step("call", unexecutable(ctx)),
                                              Step("release", "held"), Step("wait_stderr", NOT_STARTED_LINE)]),
        }[stage]
        yield Call(argv, tools=tools, deadline=60, settle=3 if timeout else 0,
                   steps=steps + [Step("call_said", signal_now(ctx, after_end=stage == "normal-end"), timeout=40,
                                      optional=stage == "t1-start-failed")])

    def expect(ctx, obs):
        ref, o = obs
        E.exit_ok(ctx, ref)
        before = {n: ctx.value(n) for n in NAMES}
        common_checks(ctx, o, normal, before, before, warning_ok=(stage == "t1-start-failed"))
        E.no_pending(ctx, o)
        if stage == "t1-start-failed":
            o["l4_stage"] = stage if NOT_STARTED_LINE.fullmatch(o["stderr"]) else "unclassified"
        else:
            o["l4_stage"] = classify(ctx, o, ref)
        if o["l4_stage"] != stage:
            ctx.fail("this case reaches the stage %s for certain, but it was classified %s (status %r, children %r, stderr %r)"
                     % (stage, o["l4_stage"], o["status"], [t for _, t in own_children(o)], o["stderr"]))
        sent = ctx.notes.get("sig_wall", 0) - o["started_wall"]
        o["l4_aim"] = "certain: %s at +%.4f s; the reference's first child at +%.4f s" % (sig.name, sent, own_children(ref)[0][0])

    # Serial like the rest of the series.
    scenario("lt-random-%03d" % i, setup=store24, calls=calls, expect=expect, sides=PORT,
             tags=("C2", "A7", "lifetime", "random", "serial"), note="%s for certain, %s" % (stage, sig.name))


def unexecutable(ctx):
    """A step: the staged program can no longer be started, so that a cleaner's start fails."""
    def fn():
        for n in os.listdir(ctx.path("sub", "exe")):
            if os.path.isfile(ctx.path("sub", "exe", n)):
                os.chmod(ctx.path("sub", "exe", n), 0o400)
    return fn


def cleaner_case(i, kind, sig, offset):
    """t1, t2 and t4 from their hold points, with a random offset."""
    def calls(ctx):
        ctx.notes["first"] = int(sig)
        if kind == "t2-handoff":
            from .cleaner import handoff_reveals
            return handoff_reveals(ctx, lambda: [Step("sleep", offset, optional=True), Step("signal", int(sig), optional=True)])
        if kind == "t4-after-detach":
            # The notice blocks in a full stderr pipe, so the parent stays alive, detached.
            from .cleaner import cleaner_started
            return [Call([b"--timeout=2", b"s17"], deadline=60, settle=14, full_stderr=True,
                         steps=[Step("until", cleaner_started(ctx), timeout=30), Step("sleep", 0.3 + offset),
                                Step("call_said", mark_and_signal(ctx, sig))])]

        return [Call([b"--timeout=2", b"s17"], deadline=60, settle=3, tools={"pbcopy": {"default": {"hold": "held"}}},
                     steps=[Step("wait_hold", "held"), Step("call", unexecutable(ctx)), Step("release", "held"),
                            Step("sleep", offset), Step("call_said", mark_and_signal(ctx, sig, NOT_STARTED_LINE), optional=True)])]

    def expect(ctx, obs):
        if kind != "t2-handoff":
            return judge(ctx, obs[0])
        from .cleaner import judge_handoff
        judge_handoff(ctx, obs, big24(ctx), lambda o: judge(ctx, o))
        if not ctx.notes["stopped"]:
            obs[0].update(l4_stage="unclassified", l4_aim="%s, never met" % kind)

    def judge(ctx, o):
        before = {n: ctx.value(n) for n in NAMES}
        if kind == "t2-handoff":
            before[b"big"] = big24(ctx)
        normal = NOTICE2 if kind != "t2-handoff" else b"Clipboard will be cleared in 30s.\n"
        common_checks(ctx, o, normal, before, before, warning_ok=(kind == "t1-start-failed"))
        stage = None
        if kind == "t2-handoff":
            E.status(ctx, o, "signal", int(sig))
            E.stderr(ctx, o, b"")
            if o["leftovers"]:
                ctx.fail("a cleaner was left: %r" % [p["argv"] for p in o["leftovers"]])
            stage = "t2-handoff" if ctx.notes.get("stopped") and o["status"] == ["signal", int(sig)] else None
        elif kind == "t4-after-detach":
            E.status(ctx, o, "signal", int(sig))
            E.stderr(ctx, o, b"")
            if o["pending"] and o["clipboard_writes"] and o["clipboard_writes"][-1]["len"] == 0:
                stage = "t4-after-detach"
        else:
            if o["stderr"].startswith(b"Warning: could not schedule clipboard clear: fork/exec "):
                stage = "t1-start-failed"
            elif o["status"] == ["signal", int(sig)] and o["stderr"] == b"":
                # The signal came before the start was attempted: the writer had run, nothing more.
                stage = "after-last-child"
            E.no_pending(ctx, o)
            if o["stderr"] == NOTICE2:
                ctx.fail("a notice although the cleaner could not start")
        o["l4_stage"] = stage or "unclassified"
        o["l4_aim"] = "%s, offset %.4f s" % (kind, offset)

    scenario("lt-random-%03d" % i, setup=store24_big if kind == "t2-handoff" else store24, calls=calls,
             expect=expect, sides=PORT, tags=("C2", "A7", "lifetime", "random", "serial"),
             note="%s, %s at +%.4f s" % (kind, sig.name, offset))


_rng = random.Random(SEED)
_i = 0
for _k in range(24):
    _label = _rng.choice(sorted(TIMELINE))
    _sigs = [_rng.choice(SIGS) for _ in range(_rng.choice((1, 2)))]
    # Half the cases aim at window 2 (after the last child started), the shortest
    # stage on the slower machine; windows 0, 1 and 3 one case in six each.
    timeline_case(_i, _label, _sigs, (0, 1, 2, 3, 2, 2)[_k % 6], _rng.random(), round(_rng.uniform(0.0, 0.2), 3))
    _i += 1
for _kind, _n, _span in (("t1-start-failed", 4, 0.02), ("t2-handoff", 4, 0.3), ("t4-after-detach", 4, 0.2)):
    for _ in range(_n):
        cleaner_case(_i, _kind, _rng.choice(SIGS), round(_rng.uniform(0.0, _span), 4))
        _i += 1
for _stage, _sig in (("before-children", signal.SIGTERM), ("children", signal.SIGINT), ("after-last-child", signal.SIGHUP),
                     ("normal-end", signal.SIGINT), ("t1-start-failed", signal.SIGTERM)):
    certain_case(_i, _stage, _sig, round(_rng.uniform(0.0, 0.2), 4))
    _i += 1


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
