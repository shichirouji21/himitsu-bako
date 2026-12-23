"""Read-only views of the process table: which processes exist, and their
arguments, environment, session, process group and open descriptors.

Linux reads /proc. macOS uses libproc and the KERN_PROCARGS2 sysctl through
ctypes, so no system tool is started. Only processes of the current user can
be read; that is all the harness needs.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import fcntl
import os
import signal
import struct
import subprocess
import sys
import termios
import threading
from dataclasses import dataclass, field

IS_DARWIN = sys.platform == "darwin"


# Scenarios run in threads. Between its fork and its exec a child has a copy of every file this process has
# open, and Linux does not execute a file that is open for writing ("text file busy"). So every process is
# started under this lock, and `start` returns only when the child runs its own program. When a scenario's
# program starts, no other child is between the two, so whatever the scenario wrote and closed before is open
# for writing nowhere. That rests on nothing executable being written while a program of the scenario runs:
# the runner has ended every process of one call before the files of the next are written. The writers of
# the stand-ins and of the staged program take the lock as well.
NO_FORK = threading.Lock()


def start(*args, **kwargs) -> subprocess.Popen:
    """subprocess.Popen, the harness's one way to start a process. It returns when the child runs its own
    program, so by then the child's copies are closed."""
    with NO_FORK:
        return subprocess.Popen(*args, **kwargs)


@dataclass
class ProcInfo:
    pid: int
    ppid: int | None = None
    pgid: int | None = None
    sid: int | None = None
    exe: bytes | None = None
    argv: list[bytes] = field(default_factory=list)
    env: list[bytes] = field(default_factory=list)
    fds: list[tuple[int, str, bytes]] = field(default_factory=list)  # (fd, kind, path)
    sigblk: int | None = None  # Linux only
    sigign: int | None = None  # Linux only

    def env_value(self, name: bytes) -> bytes | None:
        prefix = name + b"="
        for item in self.env:
            if item.startswith(prefix):
                return item[len(prefix):]
        return None

    def summary(self) -> dict:
        return {
            "pid": self.pid,
            "ppid": self.ppid,
            "pgid": self.pgid,
            "sid": self.sid,
            "exe": _b(self.exe),
            "argv": [_b(a) for a in self.argv],
            "fds": [[fd, kind, _b(path)] for fd, kind, path in self.fds],
        }


def _b(value: bytes | None) -> str | None:
    if value is None:
        return None
    return value.decode("utf-8", "backslashreplace")


# --------------------------------------------------------------------- Linux


def _linux_pids() -> list[int]:
    return [int(n) for n in os.listdir("/proc") if n.isdigit()]


def _linux_info(pid: int) -> ProcInfo | None:
    base = f"/proc/{pid}"
    try:
        with open(f"{base}/stat", "rb") as f:
            stat = f.read()
        with open(f"{base}/environ", "rb") as f:
            env = [e for e in f.read().split(b"\0") if e]
        with open(f"{base}/cmdline", "rb") as f:
            argv = [a for a in f.read().split(b"\0")]
        if argv and argv[-1] == b"":
            argv.pop()
    except OSError:
        return None
    rest = stat[stat.rfind(b")") + 2:].split()
    if rest[0] in (b"Z", b"X"):
        return None  # a zombie: it has ended and only waits to be reaped
    info = ProcInfo(pid=pid, ppid=int(rest[1]), pgid=int(rest[2]), sid=int(rest[3]), argv=argv, env=env)
    try:
        info.exe = os.fsencode(os.readlink(f"{base}/exe"))
    except OSError:
        pass
    try:
        with open(f"{base}/status", "rb") as f:
            for line in f:
                if line.startswith(b"SigBlk:"):
                    info.sigblk = int(line.split()[1], 16)
                elif line.startswith(b"SigIgn:"):
                    info.sigign = int(line.split()[1], 16)
    except OSError:
        pass
    try:
        for name in os.listdir(f"{base}/fd"):
            try:
                target = os.fsencode(os.readlink(f"{base}/fd/{name}"))
            except OSError:
                continue
            kind = "pipe" if target.startswith(b"pipe:") else "sock" if target.startswith(b"socket:") else "vnode"
            info.fds.append((int(name), kind, target))
        info.fds.sort()
    except OSError:
        pass
    return info


# --------------------------------------------------------------------- macOS

_libc = None


def _darwin_libc():
    global _libc
    if _libc is None:
        _libc = ctypes.CDLL(ctypes.util.find_library("c") or "/usr/lib/libSystem.B.dylib", use_errno=True)
    return _libc


def _darwin_pids() -> list[int]:
    libc = _darwin_libc()
    count = libc.proc_listallpids(None, 0)
    buf = (ctypes.c_int * (count + 64))()
    n = libc.proc_listallpids(buf, ctypes.sizeof(buf))
    return [buf[i] for i in range(n) if buf[i] > 0]


_ARGMAX = None


def _darwin_procargs(pid: int) -> tuple[bytes, list[bytes], list[bytes]] | None:
    global _ARGMAX
    libc = _darwin_libc()
    if _ARGMAX is None:
        value = ctypes.c_int()
        size = ctypes.c_size_t(ctypes.sizeof(value))
        mib = (ctypes.c_int * 2)(1, 8)  # CTL_KERN, KERN_ARGMAX
        libc.sysctl(mib, 2, ctypes.byref(value), ctypes.byref(size), None, 0)
        _ARGMAX = value.value
    buf = ctypes.create_string_buffer(_ARGMAX)
    size = ctypes.c_size_t(_ARGMAX)
    mib = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
    if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
        return None
    raw = buf.raw[: size.value]
    argc = struct.unpack("i", raw[:4])[0]
    rest = raw[4:]
    end = rest.find(b"\0")
    exe = rest[:end]
    rest = rest[end:]
    rest = rest.lstrip(b"\0")
    items = rest.split(b"\0")
    argv = items[:argc]
    env = []
    for item in items[argc:]:
        # The kernel's strings (executable_path=, pfz=, ptr_munge=, ...) follow
        # the environment, not always after an empty string (padding): every
        # one of them begins with a lowercase letter, and no name the harness
        # gives a command does (build_env refuses one), so the first such
        # string ends the environment.
        if item == b"" or item[:1].islower():
            break
        env.append(item)
    return exe, argv, env





def _darwin_info(pid: int) -> ProcInfo | None:
    libc = _darwin_libc()
    got = _darwin_procargs(pid)
    if got is None:
        return None
    exe, argv, env = got
    info = ProcInfo(pid=pid, exe=exe, argv=argv, env=env)
    bsd = ctypes.create_string_buffer(136)
    if libc.proc_pidinfo(pid, 3, 0, bsd, 136) == 136:  # PROC_PIDTBSDINFO
        if struct.unpack_from("I", bsd.raw, 4)[0] == 5:  # pbi_status SZOMB
            return None
        info.ppid = struct.unpack_from("I", bsd.raw, 16)[0]
    try:
        info.pgid = os.getpgid(pid)
        info.sid = os.getsid(pid)
    except OSError:
        pass
    need = libc.proc_pidinfo(pid, 1, 0, None, 0)  # PROC_PIDLISTFDS
    if need > 0:
        fdbuf = ctypes.create_string_buffer(need + 8 * 32)
        got_bytes = libc.proc_pidinfo(pid, 1, 0, fdbuf, len(fdbuf))
        kinds = {1: "vnode", 2: "sock", 6: "pipe"}
        for off in range(0, max(got_bytes, 0), 8):
            fd, ftype = struct.unpack_from("iI", fdbuf.raw, off)
            path = b""
            if ftype == 1:
                vbuf = ctypes.create_string_buffer(1200)
                # PROC_PIDFDVNODEPATHINFO: struct vnode_fdinfowithpath; the path starts at 176.
                if libc.proc_pidfdinfo(pid, fd, 2, vbuf, 1200) == 1200:
                    path = vbuf.raw[176:].split(b"\0", 1)[0]
            info.fds.append((fd, kinds.get(ftype, f"type{ftype}"), path))
        info.fds.sort()
    return info


# ------------------------------------------------------------------- portable


def all_pids() -> list[int]:
    return _darwin_pids() if IS_DARWIN else _linux_pids()


def alive(pid: int) -> bool:
    """The process exists and has not ended (a zombie has ended). Asked of
    the kernel directly, without reading anything else of the process."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    if not IS_DARWIN:
        try:
            with open("/proc/%d/stat" % pid, "rb") as f:
                stat = f.read()
            return stat[stat.rfind(b")") + 2:][:1] not in (b"Z", b"X")
        except OSError:
            return False
    # PROC_PIDTBSDINFO: a live process of this user always answers in full; a
    # zombie (ended, not yet reaped) answers with nothing, or with SZOMB.
    bsd = ctypes.create_string_buffer(136)
    if _darwin_libc().proc_pidinfo(pid, 3, 0, bsd, 136) != 136:
        return False
    return struct.unpack_from("I", bsd.raw, 4)[0] != 5  # pbi_status SZOMB: ended


def disposition(pid: int, signum: int) -> str | None:
    """What the kernel does with this signal for the process now: "default" (its default action),
    "caught", "ignored" or, where it can be read (Linux), "blocked" by the main thread. On macOS
    "exiting" when the kernel is already ending the process: it says so with a flag, and then marks
    every signal ignored, which must not be taken for the program's doing. None when the state cannot
    be read. The scenario lt-disposition-reading shows the answers right on known states."""
    bit = 1 << (signum - 1)
    if IS_DARWIN:
        # struct kinfo_proc begins with extern_proc: p_flag at 32, p_pid at 40, p_sigignore at 232, p_sigcatch at 236.
        buf = ctypes.create_string_buffer(648)
        size = ctypes.c_size_t(648)
        mib = (ctypes.c_int * 4)(1, 14, 1, pid)  # CTL_KERN, KERN_PROC, KERN_PROC_PID
        if _darwin_libc().sysctl(mib, 4, buf, ctypes.byref(size), None, 0) != 0 or size.value != 648 \
                or struct.unpack_from("i", buf.raw, 40)[0] != pid:
            return None
        if struct.unpack_from("I", buf.raw, 32)[0] & 0x2000:  # P_WEXIT
            return "exiting"
        ignored, caught = struct.unpack_from("II", buf.raw, 232)
        blocked = 0
    else:
        masks = {}
        try:
            with open("/proc/%d/status" % pid, "rb") as f:
                for line in f:
                    if line.startswith((b"SigBlk:", b"SigIgn:", b"SigCgt:")):
                        masks[line[:6]] = int(line.split()[1], 16)
        except (OSError, ValueError):
            return None
        if len(masks) != 3:
            return None
        blocked, ignored, caught = masks[b"SigBlk"], masks[b"SigIgn"], masks[b"SigCgt"]
    return "caught" if caught & bit else "ignored" if ignored & bit else "blocked" if blocked & bit else "default"


def unread_stdin(pid: int) -> int | None:
    """How many bytes wait unread in the pipe that is this process's stdin; None when that cannot be read
    (it is no pipe, or the process is gone). On Linux the pipe is opened a second time for the reading: for
    that instant it has one reader more, so this is not for a moment in which a writer waits to see its
    last reader go."""
    if IS_DARWIN:
        buf = ctypes.create_string_buffer(184)  # struct pipe_fdinfo; its pipe_stat.vst_size, at 112, is the fill
        if _darwin_libc().proc_pidfdinfo(pid, 0, 6, buf, 184) != 184:  # PROC_PIDFDPIPEINFO
            return None
        return struct.unpack_from("q", buf.raw, 112)[0]
    try:
        fd = os.open("/proc/%d/fd/0" % pid, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        count = bytearray(4)
        fcntl.ioctl(fd, termios.FIONREAD, count)
        return struct.unpack("i", bytes(count))[0]
    except OSError:
        return None
    finally:
        os.close(fd)


def stuck(pid: int) -> dict:
    """What the kernel says of a process that should have ended, for the report: what it does with the three
    signals, its children with their state and unread input, and where its threads are (macOS: the system's
    `sample`; Linux: each thread's state, system call and wait channel). A reading that fails is left out."""
    said: dict = {"signals": {s: disposition(pid, int(getattr(signal, s))) for s in ("SIGINT", "SIGTERM", "SIGHUP")},
                  "children": [], "threads": ""}
    for c in children(pid):
        p = info(c)
        said["children"].append({"pid": c, "argv": [_b(a) for a in p.argv] if p else None, "state": halted(c),
                                 "unread_stdin": unread_stdin(c)})
    try:
        if IS_DARWIN:
            p = start(["/usr/bin/sample", str(pid), "1", "10", "-mayDie", "-file", "/dev/stdout"], stdin=subprocess.DEVNULL,
                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={})
            try:
                said["threads"] = p.communicate(timeout=30)[0].decode("utf-8", "replace").split("Binary Images")[0][:20000]
            finally:
                if p.poll() is None:
                    p.kill()
                    p.communicate()
        else:
            for tid in sorted(os.listdir("/proc/%d/task" % pid), key=int):
                where = []
                for name in ("stat", "syscall", "wchan"):
                    with open("/proc/%d/task/%s/%s" % (pid, tid, name)) as f:
                        text = f.read().strip()
                    where.append(text.rpartition(")")[2].split()[0] if name == "stat" else text.split(" ")[0])
                said["threads"] += "%s: state %s, system call %s, in %s\n" % (tid, *where)
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired) as e:
        said["threads"] += "not read further: %r" % e
    return said


def halted(pid: int) -> str:
    """After a SIGSTOP: "stopped" when the process can run none of its code before it is continued,
    "ended" when it is exiting or has ended (it never stops then), else "running". The first two last."""
    if IS_DARWIN:
        buf = ctypes.create_string_buffer(648)
        size = ctypes.c_size_t(648)
        mib = (ctypes.c_int * 4)(1, 14, 1, pid)
        if _darwin_libc().sysctl(mib, 4, buf, ctypes.byref(size), None, 0) != 0 or size.value != 648:
            return "ended"
        if struct.unpack_from("I", buf.raw, 32)[0] & 0x2000 or buf.raw[36] == 5:  # P_WEXIT; SZOMB
            return "ended"
        return "stopped" if buf.raw[36] == 4 else "running"  # SSTOP
    threads = []
    try:
        for tid in os.listdir("/proc/%d/task" % pid):
            with open("/proc/%d/task/%s/stat" % (pid, tid)) as f:
                fields = f.read().rpartition(")")[2].split()
            threads.append((fields[0], bool(int(fields[6]) & 0x4)))  # PF_EXITING
    except OSError:
        return "running" if alive(pid) else "ended"
    return halted_threads(threads)


def halted_threads(threads: list[tuple[str, bool]]) -> str:
    """What the threads of a Linux process say about the whole of it: each with its state letter and
    whether the kernel has marked it as exiting. A thread waiting for the disk (D) counts as stopped,
    since it stops before it returns to the program's code. An exiting one can wait for the disk too, and
    never returns there: it is neither stopped nor ended, and the next reading tells. The same holds for a
    disk wait beside a thread that has ended, since the whole process may be on its way out."""
    here = [(state, exiting) for state, exiting in threads if state not in "ZX"]
    if not here:
        return "ended"
    if any(exiting for _, exiting in here) or (len(here) < len(threads) and ("D", False) in here):
        return "running"
    return "stopped" if all(state in "TtD" for state, _ in here) else "running"


def pending(pid: int, signum: int) -> bool | None:
    """Whether the kernel still holds this signal for the process, sent and not yet handed over. None when
    that cannot be read: the process is gone, or macOS, whose process record no longer carries it."""
    if IS_DARWIN:
        return None
    masks = []
    try:
        with open("/proc/%d/status" % pid, "rb") as f:
            for line in f:
                if line.startswith((b"SigPnd:", b"ShdPnd:")):
                    masks.append(int(line.split()[1], 16))
    except (OSError, ValueError):
        return None
    return any(m & (1 << (signum - 1)) for m in masks) if len(masks) == 2 else None


def children(pid: int) -> list[int]:
    """The process ids whose parent is `pid`, read without scanning every
    process (fast enough to poll in a tight loop)."""
    if IS_DARWIN:
        libc = _darwin_libc()
        buf = (ctypes.c_int * 4096)()
        n = libc.proc_listchildpids(pid, buf, ctypes.sizeof(buf))
        return [buf[i] for i in range(max(0, n)) if buf[i] > 0]
    found = []
    try:
        tids = os.listdir("/proc/%d/task" % pid)
    except OSError:
        return []
    for tid in tids:
        try:
            with open("/proc/%d/task/%s/children" % (pid, tid), "rb") as f:
                found += [int(x) for x in f.read().split()]
        except OSError:
            pass
    return found


def info(pid: int) -> ProcInfo | None:
    try:
        return _darwin_info(pid) if IS_DARWIN else _linux_info(pid)
    except Exception:  # a process that vanished while being read
        return None


def marked(markers: list[bytes]) -> list[ProcInfo]:
    """Every readable process whose environment holds one of the given
    NAME=VALUE items (or a value under one of the given NAME=PREFIX/ items)."""
    me = os.getpid()
    found = []
    for pid in all_pids():
        if pid == me:
            continue
        p = info(pid)
        if p is None:
            continue
        for item in p.env:
            if any(item == m or (m.endswith(b"/") and item.startswith(m)) for m in markers):
                found.append(p)
                break
    return found
