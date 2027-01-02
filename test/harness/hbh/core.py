"""Scenarios: setup, one or more invocations, a normalized observation, and
expectations written from the contract (docs/contract.md), not from the binary.
"""

from __future__ import annotations

import base64
import contextlib
import glob
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass, field
from typing import Callable

from . import fixtures, procs, runner, snapshot
from .sandbox import (FAKE_DISPLAY, Refusal, Root, Tools, base_env, fresh_root, install_substitutes,
                      remove_tree, require_class_i, safe4_check, set_clipboard, write_config)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def show(data: bytes) -> str:
    """Bytes as readable text for reports: printable ASCII kept, others escaped."""
    return data.decode("ascii", "backslashreplace").encode("ascii", "backslashreplace").decode() \
        if all(32 <= c < 127 or c in (9, 10) for c in data) else repr(data)[2:-1]


# --------------------------------------------------------------- the context


class Ctx:
    """Everything a scenario's setup and expectations may use."""

    def __init__(self, scenario: "Scenario", root: Root, tools: Tools, ident: fixtures.Identity,
                 other_ident: fixtures.Identity, canary: bytes, side: str):
        self.scenario = scenario
        self.root = root
        self.tools = tools
        self.ident = ident
        self.other_ident = other_ident
        self.canary = canary
        self.side = side
        self.failures: list[str] = []
        self.extra_dirs: list[str] = []  # harness-made directories beside the root, removed at teardown
        self.store = root.p("store")
        self.secrets = root.p("store", "secrets")
        self.notes: dict = {}

    # ---- setup helpers
    def path(self, *parts) -> str:
        return self.root.p(*parts)

    def make_store(self, identity: bytes | None = None, recipient=True, store=None):
        store = store or self.store
        os.makedirs(os.path.join(store, "secrets"), mode=0o700, exist_ok=True)
        os.chmod(store, 0o700)
        os.chmod(os.path.join(store, "secrets"), 0o700)
        if identity is not None:
            self.write(os.path.join(store, "identity.txt"), identity)
        if recipient:
            self.write(os.path.join(store, "recipient.txt"), self.ident.recipient + b"\n")

    def write(self, path: str, data: bytes, mode=0o600):
        with procs.NO_FORK if mode & 0o111 else contextlib.nullcontext(), open(path, "wb") as f:
            f.write(data)
        os.chmod(path, mode)

    def script(self, name: str, body: str) -> str:
        """An executable Python script beside the substitutes, for an action's "real" tool."""
        path = self.path("sub", name)
        self.write(path, ("#!%s -I\n%s" % (self.tools.python, body)).encode(), mode=0o700)
        return path

    def secret(self, name: bytes, value: bytes, token: str, ident: fixtures.Identity | None = None,
               store=None, armor=False, raw_payload: bytes | None = None) -> str:
        """Write secrets/secret.<token>.age holding name LF value (or raw_payload)."""
        store = store or self.store
        ident = ident or self.ident
        data = raw_payload if raw_payload is not None else fixtures.payload(name, value)
        ct = fixtures.encrypt(self.tools, ident.recipient, data, armor=armor)
        path = os.path.join(store, "secrets", "secret.%s.age" % token if "." not in token else token)
        self.write(path, ct)
        return path

    def standard_store(self, names=(b"alpha", b"bravo"), store=None):
        self.make_store(self.ident.file_bytes, store=store)
        paths = []
        for i, n in enumerate(names):
            paths.append(self.secret(n, self.value(n), "Fixt%04d" % (i + 1), store=store))
        return paths

    def value(self, name: bytes) -> bytes:
        """The canary-bearing value of a fixture secret."""
        return self.canary + b"-" + name.hex().encode()

    def clipboard(self, data: bytes | None):
        set_clipboard(self.root, data)

    def fail(self, msg: str):
        self.failures.append(msg)


# --------------------------------------------------------------- scenarios


@dataclass
class Call:
    argv: list[bytes]
    stdin: bytes | None = b""
    keep_stdin_open: bool = False
    env: dict | None = None  # changes: name -> value, or None to remove
    base_store: bool = True  # SECRET_STORE_DIR = <root>/store
    with_age: bool = True
    umask: int = 0o022
    steps: list = field(default_factory=list)
    tty: bool = False
    ctty: bool = False  # a controlling terminal beside the stdin given
    cwd: str | None = None
    settle: float = 0.0  # seconds to wait for detached processes to finish
    pending_grace: float = 0.0  # seconds a process may take to end before it counts as pending (a cleaner that ends at once)
    deadline: float = 30.0
    tools: dict = field(default_factory=dict)  # substitute behaviours
    extra_path: tuple = ()
    path_override: bytes | None = None  # a literal PATH (callers build it from the root)
    allow_fzf: bool = False
    skip_safe4: bool = False
    subst: tuple | None = None  # substitute names to install (default: all clipboard tools and fzf)
    stdin_path: str | None = None  # a path opened read-only as the binary's stdin
    after_exit: Callable | None = None  # harness action once the binary has ended, before settling
    argv0: bytes = b"himitsu-bako"
    trace: bool = False  # run under strace (class I); events in the observation's "_trace"
    trace_calls: tuple = ()  # further system calls to trace, with times (none that carries a secret)
    by: str | None = None  # interop scenarios (E4): "baseline" or "port" runs this call
    armed: Callable | None = None  # harness action after the snapshot and directly before the start (after_exit undoes it)
    before: Callable | None = None  # harness action before the call's own snapshot (E7 (1) locks the world)
    dead_stdout: bool = False  # D12: stdout's reader gone before the start
    dead_stderr: bool = False
    full_stderr: bool = False  # stderr's pipe full before the start (the notice blocks)
    broken: tuple = ()  # substitutes installed with an interpreter that does not exist (a start that fails)
    raw_env: tuple = ()  # extra environment entries passed verbatim through hb-envexec (an entry without '=')
    ignore_signals: tuple = ()  # signals the binary inherits as ignored


@dataclass
class Scenario:
    name: str
    setup: Callable[[Ctx], None]
    calls: Callable[[Ctx], list[Call]]
    expect: Callable[[Ctx, list[dict]], None]
    tags: tuple = ()
    sides: tuple = ("baseline", "port")
    machines: tuple = ("darwin", "linux")
    note: str = ""
    expect_port: Callable[[Ctx, list[dict]], None] | None = None


# --------------------------------------------------------------- observation


def parse_record(path: str) -> dict:
    rec = {"args": [], "env": [], "sig": {}, "fds": []}
    with open(path, "rb") as f:
        for line in f.read().splitlines():
            parts = line.split(b" ")
            key = parts[0].decode()
            if key in ("tool", "script", "cwd"):
                rec[key] = bytes.fromhex(parts[1].decode()) if len(parts) > 1 else b""
            elif key == "arg":
                rec["args"].append(bytes.fromhex(parts[1].decode()) if len(parts) > 1 else b"")
            elif key == "env":
                rec["env"].append(bytes.fromhex(parts[1].decode()) if len(parts) > 1 else b"")
            elif key in ("pid", "ppid", "pgid", "sid"):
                rec[key] = int(parts[1])
            elif key == "time":
                rec["time"] = float(parts[1])
            elif key == "tty":
                rec["tty"] = (int(parts[1]), int(parts[2]))
            elif key == "umask":
                rec["umask"] = parts[1].decode()
            elif key == "sig":
                rec["sig"][int(parts[1])] = (parts[2].decode(), parts[3] == b"1")
            elif key == "procsig":
                rec.setdefault("procsig", {})[parts[1].decode().rstrip(":")] = parts[2].decode() if len(parts) > 2 else ""
            elif key == "fd":
                rec["fds"].append({"fd": int(parts[1]), "cloexec": parts[2] == b"1", "acc": int(parts[3]),
                                   "type": parts[4].decode(), "dev": int(parts[5]), "ino": int(parts[6]),
                                   "path": bytes.fromhex(parts[7].decode()) if len(parts) > 7 else b""})
    out_path = path + ".out"
    if os.path.exists(out_path):
        with open(out_path) as f:
            rec["outcome"] = json.load(f)
    return rec


def child_view(rec: dict, binary_pid: int, command_env: dict[bytes, bytes], root: Root, stdio_ids=None) -> dict:
    """A child record reduced to what both binaries must agree on."""
    env = dict(e.split(b"=", 1) for e in rec["env"] if b"=" in e)
    env_delta = sorted(
        [("+" + k.decode("utf-8", "replace")) for k in env if k not in command_env]
        + [("-" + k.decode("utf-8", "replace")) for k in command_env if k not in env]
        + [("~" + k.decode("utf-8", "replace")) for k in env if k in command_env and env[k] != command_env[k]])

    def fdname(f):
        p = f["path"]
        # Pipe identities are reused (macOS recycles pipe inode numbers), so a
        # descriptor is the binary's own pipe only for a child in the binary's
        # session, started while those pipes were open.
        known = (stdio_ids or {}).get((f["dev"], f["ino"])) if rec["sid"] == binary_pid else None
        if known:
            return known
        if p == b"/dev/null":
            return "null"
        if f["type"] in ("fifo", "sock"):
            return f["type"]
        if p.startswith(root.b + b"/"):
            return "root:" + p[len(root.b) + 1:].decode("utf-8", "replace")
        return f["type"] + ":" + p.decode("utf-8", "replace")

    fds = {f["fd"]: f for f in rec["fds"]}
    view = {
        "tool": rec["tool"].decode(),
        "args": [a.decode("utf-8", "backslashreplace") for a in rec["args"]],
        "env_delta": env_delta,
        "stdin": fdname(fds[0]) if 0 in fds else "closed",
        "stdout": fdname(fds[1]) if 1 in fds else "closed",
        "stderr": fdname(fds[2]) if 2 in fds else "closed",
        "extra_fds": sorted(fdname(f) for n, f in fds.items() if n > 2),
        "parent_is_binary": rec["ppid"] == binary_pid,
        # The tool's parent leads the tool's session: a tool the cleaner started (CL2).
        "parent_leads_session": rec["sid"] == rec["ppid"],
        "session": "binary" if rec["sid"] == binary_pid else ("own" if rec["sid"] == rec["pid"] else "other"),
        "pgroup": "binary" if rec["pgid"] == binary_pid else ("own" if rec["pgid"] == rec["pid"] else "other"),
        "tty": bool(rec["tty"][0]),
        "foreground": rec["tty"][0] == 1 and rec["tty"][1] == rec["pgid"],
        "ignored": sorted(s for s, (d, _) in rec["sig"].items() if d == "ign"),
        "blocked": sorted(s for s, (_, b) in rec["sig"].items() if b),
        "umask": rec.get("umask"),
    }
    if "procsig" in rec:
        view["procsig"] = rec["procsig"]
    if view["tool"] in ("age", "age-keygen"):
        # The process id and the start of age children (A6's bound); E3 does not compare age children.
        view["pid"], view["t_start"] = rec["pid"], rec.get("outcome", {}).get("t_start")
    oc = rec.get("outcome", {})
    for k in ("role", "in_len", "in_sha256", "out_len", "out_sha256", "exit", "lines_hex", "chosen_hex", "call", "step"):
        if k in oc:
            view[k] = oc[k]
    return view


D18_LINE = b"himitsu-bako: interrupted\n"


def d18_outcome(o: dict, second: int | None = None) -> bool:
    """D18: a SIGINT met GHC's runtime while it was still starting.
    Exactly status 252 and the runtime's one line, nothing on stdout, and the
    run did nothing else: no child started, no change under the root, nothing
    left. Which signal was sent is the scenario's to check (SIGINT only).
    `second` is a SIGTERM or SIGHUP that followed while the runtime was still
    on its way out: it ends the command by that signal, and the line can be
    there, in part, or missing."""
    if o.get("status") == ["exit", 252]:
        said = o.get("stderr") == D18_LINE
    else:
        said = second is not None and o.get("status") == ["signal", second] and D18_LINE.startswith(o.get("stderr"))
    return (said and o.get("stdout") == b""
            and not o.get("children") and not any(o.get("diff", {}).values()) and not o.get("pending"))


def pending_cleaner_problems(o: dict, ctx: "Ctx") -> list[str]:
    """E7 (2) for the port's cleaner in every scenario, from the operating
    system: a pending copy of the binary has exactly the vector the design
    names (the running executable's path, then the hidden argument) and the
    command's own environment, byte for byte."""
    exe = [os.fsencode(p) for p in glob.glob(ctx.root.p("sub", "exe", "*")) if os.path.isfile(p)]
    exes = {e.decode("utf-8", "backslashreplace") for e in exe}
    probs = []
    for p in o["pending"]:
        if p.get("exe") not in exes and not (p["argv"] and p["argv"][0] in exes):
            continue
        if p["argv"][1:] != ["--internal-clipboard-cleaner"] or p["argv"][0] not in exes:
            probs.append("a pending copy of the binary with the vector %r" % p["argv"])
        if sorted(p["env"]) != sorted(o["command_env"]):
            probs.append("the pending cleaner's environment differs from the command's: %r"
                         % sorted(set(p["env"]) ^ set(o["command_env"]))[:6])
    return probs


AGE_RECIPIENT = re.compile(r"age1[02-9ac-hj-np-z]{58}")


def age_child_problems(c: dict, key_lines: list[bytes], protected: bool = False) -> list[str]:
    """E7 (2) and A2 for one age or age-keygen child: the fixed vector of its
    step (A1-A9), the command's own environment byte for byte, stdio on pipes
    (age's stderr captured, never passed through), no other descriptor, and on
    stdin nothing but a first key line of the store (by digest)."""
    t, a = c["tool"], c["args"]
    if t == "age":
        # The record's path as the store path makes it: relative stores and A9's
        # store beginning with "-" included ("--" ends age's options).
        decrypt = len(a) == 5 and a[:4] == ["-d", "-i", "-", "--"] and re.search(r"(^|/)secrets/[^/]+$", a[4]) is not None
        encrypt = len(a) == 3 and a[:2] == ["-e", "-r"] and AGE_RECIPIENT.fullmatch(a[2]) is not None
        # A backup of the identity: the passphrase is asked on the terminal, the file's name never read as an option.
        lock = protected and a == ["-p"]
        unlock = protected and len(a) == 3 and a[:2] == ["-d", "--"] and a[2].startswith(("/", "./"))
        ok = decrypt or encrypt or lock or unlock
        keyed = decrypt or lock
    elif t == "age-keygen":
        ok = a in ([], ["-y"])
        keyed = a == ["-y"]
    else:
        return []
    probs = []
    if not ok:
        probs.append("%s started with arguments %r" % (t, a))
    if c["env_delta"]:
        probs.append("%s environment differs from the command's: %r" % (t, c["env_delta"]))
    if (c["stdin"], c["stdout"], c["stderr"]) != ("fifo", "fifo", "fifo") or c["extra_fds"]:
        probs.append("%s descriptors %r" % (t, (c["stdin"], c["stdout"], c["stderr"], c["extra_fds"])))
    if c["parent_is_binary"] and (c["session"], c["pgroup"]) != ("binary", "binary"):
        probs.append("%s session %s, process group %s" % (t, c["session"], c["pgroup"]))
    if keyed and "in_sha256" in c and c["in_sha256"] not in [sha(k + b"\n") for k in key_lines]:
        probs.append("%s %r received %d bytes on stdin that are no first key line of the store" % (t, a[:2], c.get("in_len", -1)))
    return probs


def store_key_lines(ctx: Ctx, o: dict) -> list[bytes]:
    """The key lines a correct binary may hand to age in this scenario: the
    fixture identities and the first key line of every identity.txt present
    now under the root."""
    keys = [ctx.ident.key_line, ctx.other_ident.key_line]
    for dirpath, dirnames, filenames in os.walk(ctx.root.path):
        if "identity.txt" in filenames:
            try:
                with open(os.path.join(dirpath, "identity.txt"), "rb") as f:
                    k = fixtures.first_key_line(f.read())
                if k:
                    keys.append(k)
            except OSError:
                pass
        if "identity.enclave" in filenames:
            try:
                with open(os.path.join(dirpath, "identity.enclave"), "rb") as f:
                    keys.append(fixtures.unseal_stand_in(f.read()) or b"")
            except OSError:
                pass
    return keys + [k for k in ctx.notes.get("keys", ())]


GHC_TEXT = re.compile(rb"(^|\n)himitsu-bako: |CallStack \(from|\bPrelude\.|Non-exhaustive|<<loop>>|\*\*\* Exception"
                      rb"|\((No such file or directory|Permission denied|Broken pipe|Invalid argument|Resource busy)\)"
                      rb"|\b(openFile|hGetLine|hPutBuf|hGetContents|hClose|createProcess|waitForProcess):")


def ghc_exception_text(stderr: bytes) -> list[str]:
    """INV-07: texts of GHC's runtime or base library (an uncaught exception's
    "prog: " prefix, call stacks, IOError renderings) on the port's stderr."""
    return [m.group(0).decode("utf-8", "backslashreplace").strip() for m in GHC_TEXT.finditer(stderr)]


def identity_touched(o: dict, store_rel: bytes = b"store/identity.txt") -> list[str]:
    """W2 and E6: a call never changes or removes an existing identity.txt."""
    d = o["diff"]
    return ["identity.txt %s" % k for k in ("changed", "removed") if store_rel in d[k]]


def canary_forms(secret: bytes) -> list[bytes]:
    forms = [secret, secret.hex().encode(), secret.hex().upper().encode()]
    for pad in range(3):
        enc = base64.b64encode(b"\0" * pad + secret)
        # drop the characters that depend on the padding prefix and the tail
        start = (pad * 4 + 2) // 3 + 1
        core = enc[start: len(enc) - 4]
        if len(core) >= 8:
            forms.append(core)
    forms.append(repr(secret.decode("latin-1")).encode())
    return forms


def scan_for(needles: list[tuple[str, bytes]], root: Root, extra: dict[str, bytes], exclude: set[bytes]) -> list[str]:
    hits = []
    for path, data in snapshot.regular_files(root.b, exclude):
        for label, needle in needles:
            if needle in data:
                hits.append("%s in %s" % (label, path[len(root.b):].decode("utf-8", "replace")))
    for where, data in extra.items():
        for label, needle in needles:
            if needle in data:
                hits.append("%s in %s" % (label, where))
    return hits


def _recover_store(ctx, root, ident_path, sec):
    ident_bytes = None
    if os.path.lexists(ident_path) and os.path.isfile(ident_path):
        # The key is read through restricted permissions too (B3); a missing
        # identity is a fact of the store, an unreadable one is not "missing".
        real = os.path.realpath(ident_path)
        with snapshot.readable(real):
            with open(real, "rb") as f:
                ident_bytes = f.read()
    key = fixtures.first_key_line(ident_bytes) if ident_bytes else None
    sealed = os.path.join(os.path.dirname(ident_path), b"identity.enclave")
    if key is None and os.path.isfile(sealed) and os.access(sealed, os.R_OK):
        # What the stand-in sealed, the harness opens; a real one would stay closed.
        with open(sealed, "rb") as f:
            key = ident_bytes = fixtures.unseal_stand_in(f.read())
    recovered = {}
    if os.path.isdir(sec):
        with snapshot.readable(sec):
            entries = sorted(n for n in os.listdir(sec) if n.endswith(b".age"))
            rec = fixtures.recover_all(ctx.tools, key, [os.fsdecode(os.path.join(sec, n)) for n in entries])
        recovered = {os.fsdecode(os.path.relpath(os.fsencode(p), root.b)): v for p, v in rec.items()}

    return ident_bytes, recovered


def observe(ctx: Ctx, call: Call, result: runner.Result, env: dict[bytes, bytes], before: dict) -> dict:
    root = ctx.root
    after = snapshot.tree(root.b)
    records = []
    recdir = os.path.join(root.sub, "records")
    for name in sorted(os.listdir(recdir)):
        if name.endswith(".rec"):
            records.append(parse_record(os.path.join(recdir, name)))
    records.sort(key=lambda r: r["time"])
    children = [child_view(r, result.pid, env, root, result.stdio_ids) for r in records]

    clip_path = os.path.join(root.sub, "clipboard")
    clip = None
    if os.path.exists(clip_path):
        with open(clip_path, "rb") as f:
            clip = f.read()
    writes = []
    log = os.path.join(root.sub, "clipboard.log")
    if os.path.exists(log):
        with open(log) as f:
            writes = [json.loads(l) for l in f if l.strip()]

    # Store records recovered by the independent reader.
    if ctx.notes.get("store_dir"):
        store_dir = os.fsencode(ctx.notes["store_dir"])
    elif env.get(b"SECRET_STORE_DIR"):
        store_dir = os.path.join(os.fsencode(call.cwd or ctx.root.p("cwd")), env[b"SECRET_STORE_DIR"])
    else:
        store_dir = os.fsencode(ctx.store)
    sec = os.path.join(store_dir, b"secrets")
    ident_path = os.path.join(store_dir, b"identity.txt")
    ident_bytes = None
    recovered = {}
    with snapshot.reach(root.b, os.path.join(sec, b"x")) if store_dir.startswith(root.b + b"/") else contextlib.nullcontext():
        ident_bytes, recovered = _recover_store(ctx, root, ident_path, sec)

    needles = [("canary", f) for f in canary_forms(ctx.canary)]
    needles += [("key", f) for f in canary_forms(ctx.ident.key_line)]
    own_key = fixtures.first_key_line(ident_bytes) if ident_bytes else None
    if own_key and own_key != ctx.ident.key_line:
        # The store's own key line, when the binary made the identity (E7 (4)).
        needles += [("store key", f) for f in canary_forms(own_key)]
    # The substitute clipboard and identity.txt are where the value and the key belong.
    # identity.txt may be a link: whatever it resolves to is where the key is.
    ident_file = os.path.join(store_dir, b"identity.txt")
    exclude = {ident_file, os.path.realpath(ident_file), root.pb("sub", "clipboard")}
    # ... and the substitute writer's own staging file of that clipboard (clipboard.new.<pid>), which a
    # writer stopped between its write and its rename leaves behind: the harness's file, not the binary's.
    exclude |= {os.path.join(root.pb("sub"), n) for n in os.listdir(root.pb("sub")) if n.startswith(b"clipboard.new.")}
    extra = {"stdout": result.stdout, "stderr": result.stderr, "tty": result.tty}
    for i, p in enumerate(result.pending):
        # Processes still alive at the binary's exit: their arguments and environment.
        extra["pending %d argv" % i] = b"\0".join(a.encode("utf-8", "surrogateescape") for a in p.get("argv", []))
        extra["pending %d env" % i] = b"\0".join(e.encode("utf-8", "surrogateescape") for e in p.get("env", []))
    hits = scan_for(needles, root, extra, exclude)

    obs = {
        # The command's own environment, as the OS reports a process's (E7 (2) for the pending cleaner).
        "command_env": [(k + b"=" + v).decode("utf-8", "backslashreplace") for k, v in env.items()],
        "status": list(result.status),
        "stdout": result.stdout,
        "stderr": result.stderr,
        "tty_len": len(result.tty),
        "tty_tail": result.tty[-1500:],
        "elapsed": round(result.elapsed, 3),
        "pipes_held": result.pipes_held,
        "echo": result.echo,
        "step_failures": result.step_failures,
        "clipboard": None if clip is None else {"sha256": sha(clip), "len": len(clip)},
        "clipboard_writes": [{"len": w["len"], "sha256": w["sha256"]} for w in writes],
        "tree": after,
        "diff": snapshot.diff(before, after),
        "recovered": recovered,
        "children": children,
        "pending": result.pending,
        "leftovers": result.leftovers,
        "survivors": result.survivors,
        "at_deadline": result.at_deadline,
        "clipboard_write_times": [round(w["t"] - result.ended_wall, 3) for w in writes],
        # When each child started, counted from the binary's start (the random series' stage windows); not compared.
        "t_children": sorted((round(r["time"] - (result.ended_wall - result.elapsed), 4), r["tool"].decode(),
                              r.get("ppid") == result.pid) for r in records if "time" in r),
        "started_wall": round(result.ended_wall - result.elapsed, 4),
        "lost": result.lost,  # moments the listing missed a live process (the settling went on; not compared)
        "secret_hits": hits,
        "binary_pid": result.pid,
    }
    return obs


# --------------------------------------------------------------- running


@dataclass
class Outcome:
    scenario: str
    side: str
    observations: list[dict]
    failures: list[str]
    error: str | None
    seconds: float


def build_env(ctx: Ctx, call: Call) -> dict[bytes, bytes]:
    env = base_env(ctx.root, ctx.tools, with_age=call.with_age, extra_path=call.extra_path, store=call.base_store)
    if call.path_override is not None:
        env[b"PATH"] = call.path_override
    for k, v in (call.env or {}).items():
        kb = k if isinstance(k, bytes) else k.encode()
        if v is None:
            env.pop(kb, None)
        else:
            env[kb] = v if isinstance(v, bytes) else v.encode()
    # procs ends a macOS process's environment at the first name beginning
    # with a lowercase letter (the kernel's strings follow it): never give one.
    lower = [k for k in env if k[:1].islower()]
    if lower:
        raise RuntimeError("a command environment name begins with a lowercase letter: %r" % lower)
    return env


def run_aside(ctx: Ctx, call: Call, argv: list[bytes], stdin: bytes = b"", timeout: float = 30.0) -> dict:
    """A second invocation of the binary under test while the call's own one
    runs (E6's race), from a step. Same staged executable, the call's
    environment (SAFE-4 checked again), its own session; the run's SAFE-7
    accounting covers it through the run's markers. Returns status, stdout
    and stderr."""
    exe = [p for p in glob.glob(ctx.root.p("sub", "exe", "*")) if os.path.isfile(p)]
    if len(exe) != 1:
        raise RuntimeError("run_aside: expected one staged binary, found %r" % exe)
    env = build_env(ctx, call)
    cwd = call.cwd or ctx.root.p("cwd")
    safe4_check(ctx.root, ctx.tools, env, os.fsencode(cwd))
    p = procs.start([call.argv0] + argv, executable=exe[0], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=env, cwd=cwd, start_new_session=True, close_fds=True,
                    umask=call.umask)
    try:
        out, err = p.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, err = p.communicate()
        return {"status": ["timeout", None], "stdout": out, "stderr": err}
    rc = p.returncode
    return {"status": ["exit", rc] if rc >= 0 else ["signal", -rc], "stdout": out, "stderr": err}


SUITE_SALT = os.urandom(16)  # one per harness invocation: both sides of a scenario share its canary


MACHINE = "darwin" if sys.platform == "darwin" else "linux"


def stage_binary(root: Root, binary: str, sub: str = "") -> str:
    """The binary under test runs from a copy inside the run root, so that it
    and anything it re-executes (a cleaner) can be recognised by its
    executable path (SAFE-7). Its identity is the content hash."""
    d = root.p("sub", "exe", sub) if sub else root.p("sub", "exe")
    os.makedirs(d, mode=0o700, exist_ok=True)
    dest = os.path.join(d, os.path.basename(binary))
    with procs.NO_FORK:
        shutil.copyfile(binary, dest)
    os.chmod(dest, 0o500)
    return dest


def stage_stub(root: Root, tools: Tools) -> str:
    """A harness stub standing in for the binary under test where the run is
    meant to be refused: were the refusal ever to regress, the stub runs and
    records, and nothing under test starts."""
    return os.path.join(install_substitutes(root, tools, names=("hb-stub",), bindir=root.p("sub", "stub")), "hb-stub")


def run_scenario(sc: Scenario, side: str, binary: str, tools: Tools, work: str,
                 ident: fixtures.Identity, other: fixtures.Identity, keep=False, name_suffix="") -> Outcome:
    t0 = time.monotonic()
    if MACHINE not in sc.machines:
        raise Refusal("machine", "scenario %s does not list machine %s" % (sc.name, MACHINE))
    if "class_i" in sc.tags:
        require_class_i("class-I scenario " + sc.name)
    root = fresh_root(work, sc.name + name_suffix)
    canary = b"hbcanary" + hashlib.sha256(sc.name.encode() + SUITE_SALT).hexdigest()[:24].encode()
    ctx = Ctx(sc, root, tools, ident, other, canary, side)
    observations = []
    ctx.observations = observations  # a call list built lazily may look at the calls before it (the random series)
    error = None
    try:
        if isinstance(binary, dict):
            # E4: both binaries staged; each call names the one that runs it.
            staged = {k: stage_binary(root, v, sub=k) for k, v in binary.items()}
            ctx.notes["binary_sha256"] = {k: sha(open(v, "rb").read()) for k, v in binary.items()}
            exe = None
        else:
            exe = stage_stub(root, tools) if "stub" in sc.tags else stage_binary(root, binary)
            ctx.notes["binary_sha256"] = sha(open(binary, "rb").read())
        sc.setup(ctx)
        for call in sc.calls(ctx):
            shutil.rmtree(root.bindir, ignore_errors=True)
            # By default age and age-keygen are recording substitutes in front of
            # the pinned tools (E7 (2), A2); never where the call removes age.
            install_substitutes(root, tools, call.subst if call.subst is not None else
                                ("pbcopy", "pbpaste", "wl-copy", "wl-paste", "xclip", "xsel", "fzf")
                                + (("age", "age-keygen") if call.with_age else ()))
            for name in call.broken:
                # A tool that resolves (C13) but cannot be started: its interpreter is missing.
                bp = os.path.join(root.bindir, name)
                with open(bp, "w") as f:
                    f.write("#!%s\n" % root.p("sub", "no-such-interpreter"))
                os.chmod(bp, 0o700)
            write_config(root, tools, call.tools)
            for d in ("records", "calls", "holding", "release"):
                for n in os.listdir(os.path.join(root.sub, d)):
                    os.remove(os.path.join(root.sub, d, n))
            if os.path.exists(os.path.join(root.sub, "clipboard.log")):
                os.remove(os.path.join(root.sub, "clipboard.log"))
            if call.before is not None:
                call.before()
            env = build_env(ctx, call)
            before = snapshot.tree(root.b)
            if isinstance(binary, dict):
                if call.by not in staged:
                    raise RuntimeError("interop call without a valid 'by': %r" % call.by)
                call_exe = staged[call.by]
            else:
                call_exe = exe
            inv = runner.Invocation(binary=call_exe, argv=call.argv, argv0=call.argv0, env=env, cwd=call.cwd or root.p("cwd"),
                                    stdin=call.stdin, stdin_path=call.stdin_path, keep_stdin_open=call.keep_stdin_open,
                                    umask=call.umask, tty=call.tty, ctty=call.ctty, steps=call.steps, deadline=call.deadline,
                                    allow_fzf=call.allow_fzf, skip_safe4=call.skip_safe4,
                                    trace=root.p("sub", "trace.txt") if call.trace else None,
                                    trace_calls=call.trace_calls,
                                    dead_stdout=call.dead_stdout, dead_stderr=call.dead_stderr, raw_env=call.raw_env,
                                    full_stderr=call.full_stderr,
                                    ignore_signals=call.ignore_signals)
            if call.trace and os.path.exists(root.p("sub", "trace.txt")):
                os.remove(root.p("sub", "trace.txt"))
            if call.armed is not None:
                call.armed()
            try:
                result = runner.run(inv, root, tools, settle=call.settle, after_exit=call.after_exit,
                                    pending_grace=call.pending_grace)
            except Refusal as refusal:
                if "expect_refusal" not in sc.tags:
                    raise
                ran = [n for n in os.listdir(os.path.join(root.sub, "records")) if n.endswith(".rec")]
                observations.append({"refused": str(refusal), "refused_clause": refusal.clause, "records": len(ran)})
                continue
            o = observe(ctx, call, result, env, before)
            if call.trace:
                from . import trace as tr
                o["_trace"] = tr.load(root.p("sub", "trace.txt"))
                # Evidence that the trace covers each program: events per program.
                counts: dict = {}
                for e in o["_trace"]:
                    k = os.path.basename(e["prog"] or b"?").decode("utf-8", "backslashreplace")
                    counts[k] = counts.get(k, 0) + 1
                o["trace_summary"] = counts
            observations.append(o)
        expect = sc.expect_port if (side == "port" and sc.expect_port) else sc.expect
        expect(ctx, observations)
        if "expect_refusal" in sc.tags:
            for i, o in enumerate(observations):
                if "refused" not in o:
                    ctx.fail("call %d: expected a refusal, the run went ahead" % i)
        for i, o in enumerate(observations):
            if "refused" in o:
                continue
            if o["status"][0] == "timeout" and not (side == "baseline" and "baseline_timeout" in sc.tags):
                then = o["at_deadline"] or {}
                ctx.fail("call %d: the run hit its deadline; then: signals %s, children %s; the threads are in the report"
                         % (i, then.get("signals"), [(c["argv"], c["state"], c["unread_stdin"]) for c in then.get("children", [])]))
            if o["secret_hits"] and "allow_secret_hits" not in sc.tags:
                ctx.fail("call %d: secret material found: %s" % (i, o["secret_hits"]))
            if o["leftovers"] and "allow_leftovers" not in sc.tags:
                ctx.fail("call %d: processes left behind: %s" % (i, [l["argv"] for l in o["leftovers"]]))
            if o["survivors"]:
                ctx.fail("call %d: processes survived the final kill, or could not be confirmed as the run's and were "
                         "not signalled: %s" % (i, [(l["argv"], l.get("unconfirmed")) for l in o["survivors"]]))
            if o["step_failures"]:
                ctx.fail("call %d: steps failed: %s" % (i, o["step_failures"]))
            if side in ("port", "protected"):
                for t in pending_cleaner_problems(o, ctx):
                    ctx.fail("call %d: %s" % (i, t))
                for t in ghc_exception_text(o["stderr"]):
                    # INV-07's one exception (D18): only in the scenarios that send SIGINT at
                    # start-up (tag d18-line, which check the signal), and only for d18_outcome.
                    if "d18-line" in sc.tags and d18_outcome(o, ctx.notes.get("d18_second")):
                        continue
                    ctx.fail("call %d: GHC exception text on stderr: %r" % (i, t))
                if "identity_changes" not in sc.tags:
                    for t in identity_touched(o):
                        ctx.fail("call %d: %s" % (i, t))
            if side in ("baseline", "port", "protected"):
                # A7: every child the binary starts holds stdin, stdout
                # and stderr and nothing else (descriptor records in every scenario).
                for c in o["children"]:
                    if c["parent_is_binary"] and c["extra_fds"]:
                        ctx.fail("call %d: %s inherited extra descriptors %r" % (i, c["tool"], c["extra_fds"]))
            keys = None
            for c in o["children"]:
                if c["tool"] in ("age", "age-keygen"):
                    keys = keys if keys is not None else store_key_lines(ctx, o)
                    for prob in age_child_problems(c, keys, side == "protected"):
                        if ctx.notes.get("key_lost") and prob.startswith("age ['-p'] received 75 bytes"):
                            continue
                        if ctx.notes.get("aside") and prob.endswith("environment differs from the command's: ['~HB_SUBSTITUTE']"):
                            continue  # a child of the second process, whose stand-in has a directory of its own
                        ctx.fail("call %d: %s" % (i, prob))
    except Exception:
        error = traceback.format_exc()
    finally:
        for o in observations:
            o.pop("_trace", None)  # parsed traces stay out of reports
        if not keep:
            for d in [root.path] + ctx.extra_dirs:
                try:
                    remove_tree(d)
                except Exception:
                    error = (error or "") + "\nteardown: " + traceback.format_exc()
    return Outcome(sc.name, side, observations, ctx.failures, error, time.monotonic() - t0)
