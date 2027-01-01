"""Run one invocation of a binary under a deadline and account for every
process it causes (SAFE-7).

The binary runs as the leader of a new session, so on a deadline the harness
can end it and its process group. Processes that leave the group (a detached
cleaner, a forking clipboard tool) are found by their environment: every
process of a run carries the run root's HOME or TMPDIR.
"""

from __future__ import annotations

import errno
import fcntl
import glob
import os
import re
import selectors
import signal
import struct
import subprocess
import termios
import time
from dataclasses import dataclass, field

from . import procs, trace
from .sandbox import Root, Tools, require_class_i, safe4_check


@dataclass
class Step:
    kind: str  # wait_stderr | wait_tty | send_tty | send_stdin | close_stdin | signal | wait_hold | release | call | call_pid | call_said | until | sleep
    arg: object = None
    timeout: float = 10.0
    optional: bool = False  # may be left unreached when the binary ends first (random signal series)


@dataclass
class Invocation:
    binary: str
    argv: list[bytes]
    env: dict[bytes, bytes]
    cwd: str
    argv0: bytes = b"himitsu-bako"
    stdin: bytes | None = b""  # None: the null device
    stdin_path: str | None = None  # a file (or directory) opened read-only as stdin
    keep_stdin_open: bool = False
    umask: int = 0o022
    tty: bool = False
    ctty: bool = False  # a controlling terminal, and the stdin given above all the same
    steps: list[Step] = field(default_factory=list)
    deadline: float = 30.0
    drain_after_exit: float = 1.0
    allow_fzf: bool = False  # pinned fzf on PATH (pty tests)
    skip_safe4: bool = False  # class I only, after SAFE-9 passed in this process
    trace: str | None = None  # write a system-call trace here (class I only)
    trace_calls: tuple = ()  # further system calls to trace, with times
    raw_env: tuple = ()  # extra environment entries passed verbatim (an entry without '=')
    ignore_signals: tuple = ()  # signals ignored on entry (inherited SIG_IGN), e.g. SIGCHLD
    dead_stdout: bool = False  # the read end of stdout is closed before the start (D12)
    dead_stderr: bool = False
    full_stderr: bool = False  # stderr's pipe is full before the start: the first write blocks until drained


@dataclass
class Result:
    status: tuple  # ("exit", n) | ("signal", n) | ("timeout", None)
    stdout: bytes
    stderr: bytes
    tty: bytes
    pid: int
    elapsed: float
    ended_wall: float  # wall-clock time at which the binary's end was seen
    pipes_held: bool  # stdout/stderr still open after exit (a child kept them)
    step_failures: list[str]
    pending: list[dict]  # processes of the run alive right after the binary ended
    leftovers: list[dict]  # processes still alive after the settle time, then killed
    survivors: list[dict]  # processes still alive after the final kill
    stdio_ids: dict  # (dev, ino) of the pipes and terminal the binary was given
    lost: list = field(default_factory=list)  # (seconds, pid, argv): alive, but missing from the run's listing
    echo: bool | None = None  # whether the terminal echoes after the end
    at_deadline: dict | None = None  # what the kernel said of a binary that had not ended at its deadline (procs.stuck)


class StepFailed(Exception):
    pass


def run(inv: Invocation, root: Root, tools: Tools, *, settle: float = 0.0, after_exit=None,
        pending_grace: float = 0.0) -> Result:
    if inv.skip_safe4:
        require_class_i("a run without the SAFE-4 check")
    else:
        safe4_check(root, tools, inv.env, os.fsencode(inv.cwd), allow_fzf=inv.allow_fzf)

    master = slave = None
    if inv.tty or inv.ctty:
        master, slave = os.openpty()
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))

    def child_setup():
        if inv.tty or inv.ctty:
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
        for s in inv.ignore_signals:
            signal.signal(s, signal.SIG_IGN)

    # Pipes made here, so that the child-side ends can be identified: on macOS
    # the two ends of a pipe have different inode numbers.
    in_r = in_w = None
    if inv.tty:
        stdin_arg = slave
    elif inv.stdin_path is not None:
        in_r = os.open(inv.stdin_path, os.O_RDONLY)
        stdin_arg = in_r
    elif inv.stdin is None:
        stdin_arg = subprocess.DEVNULL
    else:
        in_r, in_w = os.pipe()
        stdin_arg = in_r
    out_r, out_w = os.pipe()
    err_r, err_w = os.pipe()
    prefill = 0
    if inv.full_stderr:
        # Fill the pipe, then give the child a blocking end (the flag is the
        # open file's): its first write to stderr blocks until a drain_stderr
        # step (or the end) starts reading. The filler is stripped below.
        os.set_blocking(err_w, False)
        try:
            while True:
                prefill += os.write(err_w, b"#" * 4096)
        except BlockingIOError:
            pass
        os.set_blocking(err_w, True)
    # A duplicate of stdin's read end, kept only to ask how much of what was
    # sent has not been read yet (step stdin_drained); never read from.
    probe = os.dup(in_r) if in_r is not None and in_w is not None else None
    # D12: a stdout or stderr whose reader is gone before the start (writes fail with EPIPE).
    if inv.dead_stdout:
        os.close(out_r)
    if inv.dead_stderr:
        os.close(err_r)
    stdio_ids = {}
    for label, fd in (("stdin", in_r), ("stdout", out_w), ("stderr", err_w), ("tty", slave)):
        if fd is not None:
            st = os.fstat(fd)
            stdio_ids[(st.st_dev, st.st_ino)] = "binary-" + label
    argv, executable = [inv.argv0] + inv.argv, inv.binary
    popen_env = inv.env
    if inv.raw_env:
        # hb-envexec builds the environment verbatim: the checked entries and the raw extras.
        entries = [k + b"=" + v for k, v in inv.env.items()] + list(inv.raw_env)
        argv = [tools.envexec] + [x for e in entries for x in (b"-e", e)] + [b"--", inv.binary, inv.argv0] + inv.argv
        executable = tools.envexec
        popen_env = {}
    if inv.trace:
        # strace leads the session; the binary under test is its child (E5-E7 traces).
        require_class_i("a traced run")
        if not tools.strace:
            raise RuntimeError("a traced run needs --strace")
        argv = trace.strace_argv(tools.strace, inv.trace, inv.trace_calls) + [inv.binary] + inv.argv
        executable = tools.strace
    started = time.monotonic()
    try:
        proc = procs.start(
            argv,
            executable=executable,
            stdin=stdin_arg,
            stdout=out_w,
            stderr=err_w,
            env=popen_env,
            cwd=inv.cwd,
            start_new_session=True,
            umask=inv.umask,
            close_fds=True,
            preexec_fn=child_setup if (inv.tty or inv.ctty or inv.ignore_signals) else None,
        )
    finally:
        # A controlling terminal that is nobody's stdin stays open here: on macOS it is gone when nobody holds it.
        for fd in (out_w, err_w, in_r, None if inv.ctty else slave):
            if fd is not None:
                os.close(fd)

    out, err, tty = bytearray(), bytearray(), bytearray()
    sel = selectors.DefaultSelector()
    streams = {fd: buf for fd, buf, dead in ((out_r, out, inv.dead_stdout), (err_r, err, inv.dead_stderr)) if not dead}
    status = None
    exited_at = None
    ended_wall = None
    at_deadline = None
    step_failures: list[str] = []
    pipes_held = False
    stdin_fd = in_w
    pending_in = (inv.stdin or b"") if in_w is not None else b""

    def close_stdin():
        nonlocal stdin_fd
        if stdin_fd is not None:
            try:
                os.close(stdin_fd)
            except OSError:
                pass
            stdin_fd = None

    def pump(timeout):
        for key, _ in sel.select(timeout):
            fd = key.fd
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                continue
            except OSError as e:  # EIO on a pty whose slave side is gone
                if e.errno != errno.EIO:
                    raise
                chunk = b""
            if chunk:
                streams[fd].extend(chunk)
                if fd == master:
                    # Answer terminal queries the way a terminal would: cursor
                    # position reports and device attributes.
                    for q in re.findall(rb"\x1b\[6n|\x1b\[c|\x1b\[0c", chunk):
                        os.write(master, b"\x1b[1;1R" if q == b"\x1b[6n" else b"\x1b[?1;2c")
            else:
                sel.unregister(fd)

    held_err = err_r if (inv.full_stderr and err_r in streams) else None

    def watch(fd):
        os.set_blocking(fd, False)
        sel.register(fd, selectors.EVENT_READ)

    def echo():
        """Whether the terminal still echoes what is typed."""
        return bool(termios.tcgetattr(master)[3] & termios.ECHO)

    def said():
        """What the binary has written to stderr so far, with what still waits in the pipe. For a stopped
        binary that is all it wrote before it was stopped. A pipe that is not being read says nothing."""
        seen = -1
        while held_err is None and len(err) != seen:
            seen = len(err)
            pump(0)
        return bytes(err[prefill:])

    try:
        for fd in list(streams):
            if fd != held_err:
                watch(fd)
        if master is not None:
            os.set_blocking(master, False)
            sel.register(master, selectors.EVENT_READ)
            streams[master] = tty
        if stdin_fd is not None:
            os.set_blocking(stdin_fd, False)
        close_stdin_when_written = not inv.keep_stdin_open
        deadline = started + inv.deadline
        steps = list(inv.steps)
        step_started = time.monotonic()
        while True:
            now = time.monotonic()
            if stdin_fd is not None and pending_in:
                try:
                    n = os.write(stdin_fd, pending_in[:65536])
                    pending_in = pending_in[n:]
                except BlockingIOError:
                    pass
                except BrokenPipeError:
                    pending_in = b""
                    close_stdin()
            if stdin_fd is not None and not pending_in and close_stdin_when_written:
                close_stdin()

            # Interaction steps, one at a time.
            if steps and status is None:
                step = steps[0]
                done = False
                try:
                    if step.kind == "send_stdin":
                        pending_in += step.arg
                        done = True
                    elif step.kind == "drain_stderr":
                        if held_err is not None:
                            watch(held_err)
                            held_err = None
                        done = True
                    elif step.kind == "stdin_drained":
                        # Everything sent was written, stdin is closed, and the binary has read it all.
                        left = bytearray(4)
                        if probe is not None:
                            fcntl.ioctl(probe, termios.FIONREAD, left)
                        done = (stdin_fd is None and not pending_in and probe is not None
                                and struct.unpack("i", bytes(left))[0] == 0)
                    elif step.kind == "echo_off":
                        done = not echo()
                    elif step.kind == "answer_tty":
                        # An answer made from what the terminal shows; asked again until there is one.
                        made = step.arg(bytes(tty))
                        if made is not None:
                            os.write(master, made)
                            done = True
                    elif step.kind == "call_said":
                        # Like call_pid, for an action that also needs what the binary has written so far.
                        step.arg(proc.pid, said)
                        done = True
                    else:
                        done = _try_step(step, proc, root, err, tty, master)
                except StepFailed as e:
                    step_failures.append(str(e))
                    steps.clear()
                if done:
                    steps.pop(0)
                    step_started = time.monotonic()
                    if step.kind == "close_stdin":
                        close_stdin()
                elif now - step_started > step.timeout:
                    step_failures.append("step %s %r timed out" % (step.kind, step.arg))
                    steps.clear()

            if status is None:
                rc = proc.poll()
                if rc is not None:
                    status = ("exit", rc) if rc >= 0 else ("signal", -rc)
                    exited_at, ended_wall = time.monotonic(), time.time()
                elif now > deadline:
                    at_deadline = procs.stuck(proc.pid)
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                    status = ("timeout", None)
                    exited_at, ended_wall = time.monotonic(), time.time()
            if status is not None:
                if held_err is not None:
                    watch(held_err)
                    held_err = None
                if not sel.get_map():
                    break
                if time.monotonic() - exited_at > inv.drain_after_exit:
                    break
            pump(0.01)
        if [st for st in steps if not st.optional]:
            # A step list that did not run to its end proves nothing about the steps it skipped.
            step_failures.append("steps not reached before the binary ended: %s" % [(st.kind, st.arg) for st in steps])
        echo_at_end = echo() if master is not None else None
        pipes_held = bool(sel.get_map()) and any(k.fd != master for k in sel.get_map().values())
        if after_exit is not None:
            after_exit()
    finally:
        # Every exit path, exceptions included: the binary is ended, the
        # descriptors closed, and every process of the run accounted for.
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            # On macOS a program does not end while its terminal has output that nobody reads.
            while proc.poll() is None:
                if master is not None:
                    try:
                        os.read(master, 65536)
                    except OSError:
                        pass
                time.sleep(0.01)
        for key in list(sel.get_map().values()):
            sel.unregister(key.fd)
        sel.close()
        close_stdin()
        if probe is not None:
            os.close(probe)
        for fd in [f for f, dead in ((out_r, inv.dead_stdout), (err_r, inv.dead_stderr), (master, False), (slave, not inv.ctty)) if not dead]:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        lost: list = []
        pending, leftovers, survivors = account(root, proc.pid, settle=settle if status is not None else 0.0,
                                                grace=pending_grace if status is not None else 0.0, lost=lost)
    elapsed = (exited_at or time.monotonic()) - started
    if prefill:
        if bytes(err[:prefill]) != b"#" * prefill:
            step_failures.append("full_stderr: the filler did not come back intact")
        err = err[prefill:]
    return Result(status, bytes(out), bytes(err), bytes(tty), proc.pid, elapsed, ended_wall or time.time(),
                  pipes_held, step_failures, pending, leftovers, survivors, stdio_ids, lost, echo_at_end, at_deadline)


def _try_step(step: Step, proc, root: Root, err: bytearray, tty: bytearray, master) -> bool:
    k = step.kind
    if k == "wait_stderr":
        return re.search(step.arg, bytes(err)) is not None
    if k == "wait_tty":
        return re.search(step.arg, bytes(tty)) is not None
    if k == "send_tty":
        os.write(master, step.arg)
        return True
    if k == "close_stdin":
        return True
    if k == "signal":
        os.kill(proc.pid, step.arg)
        return True
    if k == "wait_hold":
        return bool(glob.glob(os.path.join(root.sub, "holding", glob.escape(step.arg) + ".*")))
    if k == "release":
        with open(os.path.join(root.sub, "release", step.arg), "wb"):
            pass
        return True
    if k == "call":
        step.arg()
        return True
    if k == "call_pid":
        # A harness action that needs the binary's process id (it may block, polling under its own deadline).
        step.arg(proc.pid)
        return True
    if k == "until":
        # Polled once per loop round until it returns true, within the step's timeout.
        return bool(step.arg(proc.pid))
    if k == "sleep":
        time.sleep(step.arg)
        return True
    raise StepFailed("unknown step " + k)


def markers(root: Root) -> list[bytes]:
    return [b"HOME=" + root.pb("home"), b"TMPDIR=" + root.pb("tmp")]


def belongs(p: procs.ProcInfo, root: Root, binary_pid: int) -> bool:
    """A process of this run: it carries the run's HOME or TMPDIR, is in the
    binary's session or process group, executes a file inside the run root
    (the binary under test is run from a copy there, and so is its cleaner),
    or names the run root in its arguments (every substitute does)."""
    m = markers(root)
    if any(item in m for item in p.env):
        return True
    if binary_pid in (p.sid, p.pgid):
        return True
    prefix = root.b + b"/"
    if p.exe and p.exe.startswith(prefix):
        return True
    return any(prefix in a for a in p.argv)


def _ours(root: Root, binary_pid: int) -> list[procs.ProcInfo]:
    me = os.getpid()
    found = []
    for pid in procs.all_pids():
        if pid == me:
            continue
        p = procs.info(pid)
        if p is not None and belongs(p, root, binary_pid):
            found.append(p)
    return found


def account(root: Root, binary_pid: int, settle: float = 0.0, grace: float = 0.0,
            lost: list | None = None) -> tuple[list[dict], list[dict], list[dict]]:
    """Processes of this run still alive now, or after up to `grace` seconds
    for ones that end at once (pending); after waiting up to `settle` seconds
    for them to end, the ones still alive (leftovers), which are then killed
    by process id; and any that survive that kill (survivors, always a
    failure)."""
    first = _ours(root, binary_pid)
    end_grace = time.monotonic() + grace
    while first and time.monotonic() < end_grace:
        time.sleep(0.02)
        first = _ours(root, binary_pid)
    pending = [describe(p) for p in first]
    end = time.monotonic() + settle
    t0 = time.monotonic()
    alive = first
    known = {p.pid: p.argv for p in first}
    hidden: list[int] = []
    while (alive or hidden) and time.monotonic() < end:
        time.sleep(0.05)
        alive = _ours(root, binary_pid)
        known.update({p.pid: p.argv for p in alive})
        hidden = []
        if not alive:
            # The listing can miss a process for a moment (one being exec'd is
            # unreadable): the settling ends only when the kernel no longer has
            # any process seen before; such a moment is noted, not failed.
            hidden = [pid for pid in known if procs.alive(pid)]
            if hidden and lost is not None:
                lost.append((round(time.monotonic() - t0, 3), hidden,
                             [[a.decode("utf-8", "replace") for a in known[pid]] for pid in hidden]))
    seen = {p.pid for p in alive}
    confirmed, unconfirmed = confirm_ours(root, binary_pid, [pid for pid in hidden if pid not in seen], known)
    alive += confirmed
    leftovers = [describe(p) for p in alive] + unconfirmed
    # SIGKILL only to processes just read and found to be the run's (SAFE-7):
    # the latest listing and the re-read hidden ones; never a pid from memory.
    for p in alive:
        try:
            os.kill(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    survivors = list(unconfirmed)  # never signalled: they fail the scenario
    if alive:
        t = time.monotonic() + 5
        rest = _ours(root, binary_pid)
        while rest and time.monotonic() < t:
            time.sleep(0.05)
            rest = _ours(root, binary_pid)
        survivors += [describe(p) for p in rest]
    return pending, leftovers, survivors


def confirm_ours(root: Root, binary_pid: int, pids: list, known: dict) -> tuple[list, list]:
    """A pid remembered as the run's but missing from the latest
    listing is read again; it counts as the run's (and may be signalled) only
    if it still passes the accounting's own test. One that cannot be read or
    no longer belongs is reported, never signalled."""
    confirmed, unconfirmed = [], []
    for pid in pids:
        p = procs.info(pid)
        if p is not None and belongs(p, root, binary_pid):
            confirmed.append(p)
        elif procs.alive(pid):
            unconfirmed.append({"pid": pid, "argv": [a.decode("utf-8", "replace") for a in known.get(pid, [])],
                                "unconfirmed": "unreadable" if p is None else "no longer the run's"})
    return confirmed, unconfirmed


def describe(p: procs.ProcInfo) -> dict:
    d = p.summary()
    d["env"] = [e.decode("utf-8", "backslashreplace") for e in p.env]
    d["sigblk"] = p.sigblk
    d["sigign"] = p.sigign
    return d
