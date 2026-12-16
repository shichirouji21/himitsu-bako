"""System-call traces of a run (class I only, the Linux sandbox): strace
output parsed into events attributed to programs, and the shape checks of
E5 (W1), E6 (W2) and E7 (3).

strace runs with -f into one file; lines split by another thread ("<unfinished
...>" / "<... resumed>") are joined. Each event is attributed to the program
its process was running: the binary under test, age, age-keygen, or a
harness substitute (whose own files are the harness's business)."""

from __future__ import annotations

import os
import re

SYSCALLS = ("execve,clone,clone3,fork,vfork,open,openat,openat2,creat,rename,renameat,renameat2,link,linkat,"
            "symlink,symlinkat,unlink,unlinkat,rmdir,mkdir,mkdirat,mknod,mknodat,truncate,ftruncate,fsync,"
            "fdatasync,memfd_create")


def strace_argv(strace: str, out: str, extra: tuple = ()) -> list[str]:
    """extra: further system calls for one scenario; with them, each line carries its time."""
    calls = SYSCALLS + "".join("," + c for c in extra)
    return [strace, "-f", "-qq", "-s", "4096"] + (["-ttt"] if extra else []) + ["-o", out, "-e", "trace=" + calls, "--"]


LINE = re.compile(r"^(\d+) +(?:(\d+\.\d+) +)?(.*)$")
CALL = re.compile(r"^([a-z0-9_]+)\((.*)\) += (-?\d+|\?)(?: (\w+) \(.*\))?$")
UNFINISHED = re.compile(r"^(.*) <unfinished \.\.\.>$")
RESUMED = re.compile(r"^<\.\.\. ([a-z0-9_]+) resumed>(.*)$")
STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _unescape(s: str) -> bytes:
    out = bytearray()
    i = 0
    while i < len(s):
        c = s[i]
        if c != "\\":
            out += c.encode("utf-8", "surrogateescape")
            i += 1
            continue
        n = s[i + 1]
        if n == "x":
            out.append(int(s[i + 2:i + 4], 16))
            i += 4
        elif n in "01234567":
            j = i + 1
            while j < len(s) and j < i + 4 and s[j] in "01234567":
                j += 1
            out.append(int(s[i + 1:j], 8))
            i = j
        else:
            out += {"n": b"\n", "t": b"\t", "r": b"\r", "v": b"\v", "f": b"\f", '"': b'"', "\\": b"\\"}.get(n, n.encode())
            i += 2
    return bytes(out)


def parse(text: str) -> list[dict]:
    """Events in file order: {pid, call, args (raw), strings (bytes paths),
    ret, err}. Split lines are joined first."""
    pending: dict[int, str] = {}
    events = []
    for raw in text.splitlines():
        m = LINE.match(raw)
        if not m:
            continue
        pid, t, rest = int(m.group(1)), (float(m.group(2)) if m.group(2) else None), m.group(3)
        if rest.startswith("+++") or rest.startswith("---"):
            continue
        u = UNFINISHED.match(rest)
        if u:
            pending[pid] = u.group(1)
            continue
        r = RESUMED.match(rest)
        if r:
            rest = pending.pop(pid, r.group(1) + "(") + r.group(2)
        c = CALL.match(rest)
        if not c:
            continue
        name, args, ret, err = c.group(1), c.group(2), c.group(3), c.group(4)
        events.append({"pid": pid, "call": name, "args": args, "strings": [_unescape(s) for s in STRING.findall(args)],
                       "ret": None if ret == "?" else int(ret), "err": err, "t": t})
    return events


def attribute(events: list[dict], first_pid: int | None = None) -> list[dict]:
    """Add "prog" to each event: the path the process had executed when it
    made the call (inherited from the parent before its own execve)."""
    parent: dict[int, int] = {}
    for e in events:
        if e["call"] in ("clone", "clone3", "fork", "vfork") and e["ret"] and e["ret"] > 0:
            parent[e["ret"]] = e["pid"]
    first_exec: dict[int, bytes] = {}
    for e in events:
        if e["call"] == "execve" and e["ret"] == 0 and e["pid"] not in first_exec:
            first_exec[e["pid"]] = e["strings"][0]
    current: dict[int, bytes | None] = {}

    def inherited(pid, depth=0):
        if depth > 1000:
            return None
        p = parent.get(pid)
        if p is None:
            return None
        # The parent's program at the time is approximated by its final one:
        # a parent that clones and then executes is not something these runs do.
        return current.get(p) or first_exec.get(p) or inherited(p, depth + 1)

    for e in events:
        pid = e["pid"]
        if pid not in current:
            current[pid] = inherited(pid)
        e["prog"] = current[pid]
        if e["call"] == "execve" and e["ret"] == 0:
            current[pid] = e["strings"][0]
            e["prog"] = current[pid]
    return events


def load(path: str) -> list[dict]:
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        return attribute(parse(f.read()))


# ------------------------------------------------------------------ shapes

WRITE_FLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND", "O_TMPFILE")


def flags_of(e: dict) -> set[str]:
    m = re.search(r"\b(O_[A-Z_|]+)", e["args"])
    return set(m.group(1).split("|")) if m else set()


def writes(e: dict) -> bool:
    """A call that creates, changes or removes a name, or opens for writing."""
    c = e["call"]
    if c in ("open", "openat", "openat2"):
        return bool(flags_of(e) & set(WRITE_FLAGS))
    return c in ("creat", "rename", "renameat", "renameat2", "link", "linkat", "symlink", "symlinkat", "unlink",
                 "unlinkat", "rmdir", "mkdir", "mkdirat", "mknod", "mknodat", "truncate", "ftruncate", "memfd_create")


def targets(e: dict) -> list[bytes]:
    """The names a call acts on (both names of a rename or link)."""
    return list(e["strings"])


def of(events, progs: set[bytes]):
    return [e for e in events if e.get("prog") in progs]


def created_0600(e: dict) -> bool:
    """The creating open passed mode 0600 (strace prints it as the last argument)."""
    return e["args"].rstrip().endswith("0600")


def is_sync_of(e: dict, fd) -> bool:
    return e["call"] in ("fsync", "fdatasync") and e["args"].split(",")[0].strip() == str(fd)


def w1_problems(events: list[dict], binary: bytes, target: bytes) -> list[str]:
    """E5: one exclusive create of a uniquely named temporary file, its
    synchronisation, one rename onto the target, no truncation, removal or
    write-open of the target; the temporary file opened again only read-only."""
    mine = of(events, {binary})
    probs = []
    secrets = os.path.dirname(target)
    tmp_re = re.compile(re.escape(secrets) + rb"/\.hb-new-[A-Za-z0-9]{16}$")
    creates = [e for e in mine if e["call"] in ("open", "openat", "openat2") and e["strings"]
               and tmp_re.match(e["strings"][0]) and {"O_CREAT", "O_EXCL"} <= flags_of(e)]
    if len(creates) != 1:
        probs.append("W1: %d exclusive creates of a temporary file, expected 1" % len(creates))
        return probs
    tmp, fd = creates[0]["strings"][0], creates[0]["ret"]
    if not ({"O_WRONLY", "O_NOFOLLOW"} <= flags_of(creates[0])):
        probs.append("W1: temporary file opened with %s" % sorted(flags_of(creates[0])))
    if not created_0600(creates[0]):
        probs.append("W1: temporary file not created with mode 0600: %s" % creates[0]["args"][-40:])
    renames = [e for e in mine if e["call"] in ("rename", "renameat", "renameat2") and e["strings"][:2] == [tmp, target]]
    if len(renames) != 1 or renames[0]["ret"] != 0:
        probs.append("W1: %d renames of the temporary file onto the target, expected 1" % len(renames))
    else:
        between = mine[mine.index(creates[0]) + 1:mine.index(renames[0])]
        if not any(is_sync_of(e, fd) for e in between):
            probs.append("W1: the temporary file (fd %s) is not synchronised before the rename" % fd)
    for e in mine:
        if target in e["strings"] and writes(e) and e not in renames:
            probs.append("W1: %s touches the target: %s(%s)" % (e["call"], e["call"], e["args"][:200]))
    reopen = [e for e in events if e["call"] in ("open", "openat", "openat2") and e["strings"] and e["strings"][0] == tmp
              and e is not creates[0]]
    if not reopen:
        probs.append("W1: the temporary file was not opened again for the verification")
    for e in reopen:
        if flags_of(e) & set(WRITE_FLAGS):
            probs.append("W1: temporary file reopened for writing by %r: %s" % (e.get("prog"), e["args"][:200]))
    return probs


def w2_problems(events: list[dict], binary: bytes, identity: bytes) -> list[str]:
    """E6: an exclusive create of a uniquely named temporary file, one hard
    link (or no-replace rename) to identity.txt, and no truncating open, plain
    rename or removal of identity.txt."""
    mine = of(events, {binary})
    probs = []
    tmp_re = re.compile(re.escape(os.path.dirname(identity)) + rb"/\.hb-identity-[A-Za-z0-9]{16}$")
    creates = [e for e in mine if e["call"] in ("open", "openat", "openat2") and e["strings"]
               and tmp_re.match(e["strings"][0]) and {"O_CREAT", "O_EXCL"} <= flags_of(e)]
    if len(creates) != 1:
        probs.append("W2: %d exclusive creates of a temporary identity file, expected 1" % len(creates))
    tmp = creates[0]["strings"][0] if creates else None
    publish = [e for e in mine if (e["call"] in ("link", "linkat") or
                                   (e["call"] == "renameat2" and "RENAME_NOREPLACE" in e["args"]))
               and e["strings"][-1:] == [identity]]
    if len(publish) != 1 or (tmp is not None and publish[0]["strings"][0] != tmp):
        probs.append("W2: %d publications of identity.txt by link or no-replace rename, expected 1 from the temporary file"
                     % len(publish))
    if creates:
        fd = creates[0]["ret"]
        if not created_0600(creates[0]):
            probs.append("W2: temporary identity not created with mode 0600: %s" % creates[0]["args"][-40:])
        reopened = [e for e in events if e["call"] in ("open", "openat", "openat2") and e["strings"][:1] == [tmp]
                    and e is not creates[0]]
        if reopened:
            probs.append("W2: the temporary identity was opened again (%d times)" % len(reopened))
        if len(publish) == 1:
            between = mine[mine.index(creates[0]) + 1:mine.index(publish[0])]
            if not any(is_sync_of(e, fd) for e in between):
                probs.append("W2: the temporary identity (fd %s) is not synchronised before the link" % fd)
    for e in mine:
        if identity in e["strings"] and writes(e) and e not in publish:
            probs.append("W2: %s touches identity.txt: %s(%s)" % (e["call"], e["call"], e["args"][:200]))
    return probs


def e7_problems(events: list[dict], progs: set[bytes], allowed) -> list[str]:
    """E7 (3): no process of the given programs creates, removes or opens for
    writing anything for which allowed(call, path) is false; anonymous files
    (memfd_create, O_TMPFILE) are never allowed."""
    probs = []
    for e in of(events, progs):
        if not writes(e) or (e["ret"] is not None and e["ret"] < 0):
            continue
        if e["call"] == "memfd_create" or "O_TMPFILE" in flags_of(e):
            probs.append("E7: anonymous file by %s: %s(%s)" % (os.path.basename(e["prog"] or b"?").decode(), e["call"], e["args"][:160]))
            continue
        for p in targets(e):
            if not allowed(e["call"], p):
                probs.append("E7: %s %s %r" % (os.path.basename(e["prog"] or b"?").decode(), e["call"], p))
    return probs


# ------------------------------------------------------------------ the command's own end (C2)

EXIT_CALLS = ("rt_sigaction", "write", "exit_group")
ENDING = ("SIGINT", "SIGTERM", "SIGHUP")
NEW_ACTION = re.compile(r"\s*(SIG\w+),\s*(NULL|\{[^}]*\})")


def exit_reset_problems(events: list[dict], binary: bytes, wait_s: float = 0.004) -> list[str]:
    """C2 at the command's own end: after the binary's last write to stdout or
    stderr and before its exit_group, the kernel's disposition of SIGINT,
    SIGTERM and SIGHUP is set to the default, at least wait_s before the exit
    (the final wait follows the reset), and nothing sets a handler again."""
    mine = of(events, {binary})
    out = [i for i, e in enumerate(mine) if e["call"] == "write" and e["args"].split(",")[0].strip() in ("1", "2")]
    ends = [i for i, e in enumerate(mine) if e["call"] == "exit_group"]
    if not out or not ends:
        return ["the trace holds no %s of the binary" % ("write to stdout or stderr" if not out else "exit_group")]
    last, end = out[-1], ends[-1]
    probs, reset = [], {}
    for e in mine[last + 1:end]:
        m = NEW_ACTION.match(e["args"]) if e["call"] == "rt_sigaction" else None
        if not m or m.group(1) not in ENDING or m.group(2) == "NULL":
            continue
        if "sa_handler=SIG_DFL" in m.group(2):
            reset.setdefault(m.group(1), e)
        elif m.group(1) in reset:
            probs.append("%s is given a handler again after its reset: %s" % (m.group(1), m.group(2)))
    missing = [s for s in ENDING if s not in reset]
    if missing:
        probs.append("no default disposition for %s between the last write and the exit" % ", ".join(missing))
    elif mine[end]["t"] is None:
        probs.append("the trace has no times")
    else:
        gap = mine[end]["t"] - max(e["t"] for e in reset.values())
        if gap < wait_s:
            probs.append("the reset comes %.2f ms before the exit, not before the final wait" % (gap * 1000))
    return probs
