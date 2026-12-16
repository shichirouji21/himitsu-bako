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

from . import procs
from .sandbox import Root, Tools, safe4_check


@dataclass
class Step:
    kind: str  # wait_stderr | wait_tty | send_tty | send_stdin | close_stdin | signal | wait_hold | release | call | sleep
    arg: object = None
    timeout: float = 10.0


@dataclass
class Invocation:
    binary: str
    argv: list[bytes]
    env: dict[bytes, bytes]
    cwd: str
    argv0: bytes = b"himitsu-bako"
    stdin: bytes | None = b""  # None: the null device
    keep_stdin_open: bool = False
    umask: int = 0o022
    tty: bool = False
    steps: list[Step] = field(default_factory=list)
    deadline: float = 30.0
    drain_after_exit: float = 1.0
    allow_fzf: bool = False  # pinned fzf on PATH (pty tests)
    skip_safe4: bool = False  # class I only


@dataclass
class Result:
    status: tuple  # ("exit", n) | ("signal", n) | ("timeout", None)
    stdout: bytes
    stderr: bytes
    tty: bytes
    pid: int
    elapsed: float
    pipes_held: bool  # stdout/stderr still open after exit (a child kept them)
    step_failures: list[str]
    pending: list[dict]  # processes of the run alive right after the binary ended
    leftovers: list[dict]  # processes still alive after the settle time, then killed
    stdio_ids: dict  # (dev, ino) of the pipes and terminal the binary was given


class StepFailed(Exception):
    pass


def run(inv: Invocation, root: Root, tools: Tools, *, settle: float = 0.0, after_exit=None) -> Result:
    if not inv.skip_safe4:
        safe4_check(root, tools, inv.env, os.fsencode(inv.cwd), allow_fzf=inv.allow_fzf)

    master = slave = None
    if inv.tty:
        master, slave = os.openpty()
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))

    def child_setup():
        if inv.tty:
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    # Pipes made here, so that the child-side ends can be identified: on macOS
    # the two ends of a pipe have different inode numbers.
    in_r = in_w = None
    if inv.tty:
        stdin_arg = slave
    elif inv.stdin is None:
        stdin_arg = subprocess.DEVNULL
    else:
        in_r, in_w = os.pipe()
        stdin_arg = in_r
    out_r, out_w = os.pipe()
    err_r, err_w = os.pipe()
    stdio_ids = {}
    for label, fd in (("stdin", in_r), ("stdout", out_w), ("stderr", err_w), ("tty", slave)):
        if fd is not None:
            st = os.fstat(fd)
            stdio_ids[(st.st_dev, st.st_ino)] = "binary-" + label
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            [inv.argv0] + inv.argv,
            executable=inv.binary,
            stdin=stdin_arg,
            stdout=out_w,
            stderr=err_w,
            env=inv.env,
            cwd=inv.cwd,
            start_new_session=True,
            umask=inv.umask,
            close_fds=True,
            preexec_fn=child_setup if inv.tty else None,
        )
    finally:
        for fd in (out_w, err_w, in_r, slave):
            if fd is not None:
                os.close(fd)

    out, err, tty = bytearray(), bytearray(), bytearray()
    sel = selectors.DefaultSelector()
    streams = {out_r: out, err_r: err}
    for fd in list(streams):
        os.set_blocking(fd, False)
        sel.register(fd, selectors.EVENT_READ)
    if master is not None:
        os.set_blocking(master, False)
        sel.register(master, selectors.EVENT_READ)
        streams[master] = tty

    stdin_fd = None
    pending_in = b""
    if in_w is not None:
        stdin_fd = in_w
        os.set_blocking(stdin_fd, False)
        pending_in = inv.stdin or b""
    close_stdin_when_written = not inv.keep_stdin_open

    deadline = started + inv.deadline
    steps = list(inv.steps)
    step_started = time.monotonic()
    step_failures: list[str] = []
    status = None
    exited_at = None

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
                exited_at = time.monotonic()
            elif now > deadline:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                status = ("timeout", None)
                exited_at = time.monotonic()
        if status is not None:
            if not sel.get_map():
                break
            if time.monotonic() - exited_at > inv.drain_after_exit:
                break
        pump(0.01)

    pipes_held = bool(sel.get_map()) and any(k.fd != master for k in sel.get_map().values())
    for key in list(sel.get_map().values()):
        sel.unregister(key.fd)
    sel.close()
    close_stdin()
    os.close(out_r)
    os.close(err_r)
    if master is not None:
        os.close(master)
    elapsed = (exited_at or time.monotonic()) - started

    if after_exit is not None:
        after_exit()
    pending, leftovers = account(root, settle=settle)
    return Result(status, bytes(out), bytes(err), bytes(tty), proc.pid, elapsed, pipes_held,
                  step_failures, pending, leftovers, stdio_ids)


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
    if k == "sleep":
        time.sleep(step.arg)
        return True
    raise StepFailed("unknown step " + k)


def markers(root: Root) -> list[bytes]:
    return [b"HOME=" + root.pb("home"), b"TMPDIR=" + root.pb("tmp")]


def account(root: Root, settle: float = 0.0) -> tuple[list[dict], list[dict]]:
    """Processes of this run still alive now (pending), then after waiting up
    to `settle` seconds for them to end, the ones still alive (leftovers),
    which are then killed by process id."""
    first = procs.marked(markers(root))
    pending = [describe(p) for p in first]
    end = time.monotonic() + settle
    alive = first
    while alive and time.monotonic() < end:
        time.sleep(0.05)
        alive = procs.marked(markers(root))
    leftovers = [describe(p) for p in alive]
    for p in alive:
        try:
            os.kill(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if alive:
        t = time.monotonic() + 5
        while procs.marked(markers(root)) and time.monotonic() < t:
            time.sleep(0.05)
    return pending, leftovers


def describe(p: procs.ProcInfo) -> dict:
    d = p.summary()
    d["env"] = [e.decode("utf-8", "backslashreplace") for e in p.env]
    d["sigblk"] = p.sigblk
    d["sigign"] = p.sigign
    return d
