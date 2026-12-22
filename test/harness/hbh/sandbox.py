"""Class-S run roots: a fresh directory per run, substitutes, an environment
built from nothing, and the SAFE-4 refusal.

Class S (docs/contract.md, Test safety): the environment is built from nothing. PATH names directories
the harness created, plus the store path of the pinned age unless the scenario
removes it and, in pseudo-terminal tests only, the pinned fzf. HOME,
XDG_CONFIG_HOME, XDG_RUNTIME_DIR, TMPDIR and SECRET_STORE_DIR lie inside the
fresh directory. DISPLAY and WAYLAND_DISPLAY are unset or hold made-up values.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
from dataclasses import dataclass, field

from . import procs

CLIPBOARD_TOOLS = ("pbcopy", "pbpaste", "wl-copy", "wl-paste", "xclip", "xsel")
ALL_SUBSTITUTES = CLIPBOARD_TOOLS + ("fzf",)
FAKE_DISPLAY = b":1999"
FAKE_WAYLAND = b"hb-fake-wayland"

PATH_VARS = (b"HOME", b"XDG_CONFIG_HOME", b"XDG_RUNTIME_DIR", b"TMPDIR", b"SECRET_STORE_DIR")


class Refusal(Exception):
    """A safety check refused to run. `clause` names the rule that refused."""

    def __init__(self, clause: str, message: str):
        super().__init__("%s [%s]" % (message, clause))
        self.clause = clause


@dataclass
class Tools:
    rec: str  # hb-rec binary
    python: str  # interpreter for the behaviours
    age_dir: str  # bin directory of the pinned age
    fzf_dir: str | None = None  # bin directory of the pinned fzf (pty tests only)
    strace: str | None = None  # strace, for traced runs (class I only)
    subst: str = field(default_factory=lambda: os.path.join(os.path.dirname(os.path.abspath(__file__)), "subst.py"))

    @property
    def envexec(self) -> str:
        """hb-envexec, built beside hb-rec (an environment entry by entry)."""
        return os.path.join(os.path.dirname(self.rec), "hb-envexec")

    def real_age(self) -> str:
        return os.path.join(self.age_dir, "age")

    def real_age_keygen(self) -> str:
        return os.path.join(self.age_dir, "age-keygen")


class Root:
    """The disposable directory of one run, at a fixed path for both binaries."""

    def __init__(self, path: str):
        self.path = os.path.realpath(path)
        self.b = os.fsencode(self.path)

    def p(self, *parts) -> str:
        return os.path.join(self.path, *[os.fsdecode(x) for x in parts])

    def pb(self, *parts) -> bytes:
        return os.fsencode(self.p(*parts))

    @property
    def sub(self) -> str:
        return self.p("sub")

    @property
    def bindir(self) -> str:
        return self.p("sub", "bin")


OWNED = ".hb-harness-owned"


def mark_owned(path: str) -> None:
    """Mark a directory the harness made; remove_tree removes nothing else."""
    with open(os.path.join(path, OWNED), "w") as f:
        f.write("made by the himitsu-bako test harness\n")


def owned(path: str) -> bool:
    return os.path.isfile(os.path.join(path, OWNED)) or os.path.isfile(os.path.join(path, "sub", OWNED))


def fresh_root(parent: str, name: str) -> Root:
    """Create <parent>/<name> afresh (removing an earlier one of ours)."""
    path = os.path.join(parent, name)
    if os.path.lexists(path):
        remove_tree(path)
    os.makedirs(path, mode=0o700)
    root = Root(path)
    for d in ("sub/bin", "sub/records", "sub/calls", "sub/holding", "sub/release", "home", "run", "tmp", "cwd"):
        os.makedirs(root.p(d), mode=0o700, exist_ok=True)
    os.chmod(root.p("run"), 0o700)
    # The ownership marker lives under sub/, which no snapshot reads.
    mark_owned(root.p("sub"))
    return root


def invocation_dir(work: str, label: str) -> str:
    """One work directory per invocation: <work>/<label>-<pid>."""
    d = os.path.join(os.path.realpath(work), "%s-%d" % (label, os.getpid()))
    os.makedirs(d, mode=0o700, exist_ok=False)
    return d


def remove_tree(path: str) -> None:
    """Remove a run root, first restoring permissions the scenario took away.
    Only a tree the harness marked as its own is removed."""
    if os.path.lexists(path) and not owned(path):
        raise RuntimeError("refusing to remove %s: it carries no harness ownership marker" % path)
    for dirpath, dirnames, filenames in os.walk(path, topdown=True, onerror=None, followlinks=False):
        for d in dirnames:
            full = os.path.join(dirpath, d)
            if not os.path.islink(full):
                try:
                    os.chmod(full, 0o700)
                except OSError:
                    pass
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    # A second pass for directories that could not be walked before their mode was fixed.
    for _ in range(3):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            for dirpath, dirnames, _ in os.walk(path):
                for d in dirnames:
                    try:
                        os.chmod(os.path.join(dirpath, d), 0o700)
                    except OSError:
                        pass
    shutil.rmtree(path)


def install_substitutes(root: Root, tools: Tools, names=ALL_SUBSTITUTES, bindir: str | None = None) -> str:
    """Write one substitute script per name; return the directory."""
    bindir = bindir or root.bindir
    os.makedirs(bindir, mode=0o700, exist_ok=True)
    body = "#!%s\n#exec %s %s\n" % (tools.rec, tools.python, tools.subst)
    for name in names:
        path = os.path.join(bindir, name)
        with procs.NO_FORK, open(path, "w") as f:
            f.write(body)
        os.chmod(path, 0o700)
    return bindir


def write_config(root: Root, tools: Tools, tool_actions: dict) -> None:
    config = {
        "real_age": tools.real_age(),
        "real_age_keygen": tools.real_age_keygen(),
        "tools": tool_actions,
    }
    with open(os.path.join(root.sub, "config.json"), "w") as f:
        json.dump(config, f)


def set_clipboard(root: Root, data: bytes | None) -> None:
    path = os.path.join(root.sub, "clipboard")
    if data is None:
        if os.path.exists(path):
            os.remove(path)
        return
    with open(path, "wb") as f:
        f.write(data)


def base_env(root: Root, tools: Tools, *, with_age=True, extra_path=(), store=True) -> dict[bytes, bytes]:
    path = [os.fsencode(root.bindir)] + [os.fsencode(p) for p in extra_path]
    if with_age:
        path.append(os.fsencode(tools.age_dir))
    env = {
        b"PATH": b":".join(path),
        b"HOME": root.pb("home"),
        b"XDG_RUNTIME_DIR": root.pb("run"),
        b"TMPDIR": root.pb("tmp"),
    }
    if store:
        env[b"SECRET_STORE_DIR"] = root.pb("store")
    return env


# ------------------------------------------------------------------- SAFE-4


def _inside(child: bytes, parent: bytes) -> bool:
    return child == parent or child.startswith(parent.rstrip(b"/") + b"/")


def _real(p: bytes) -> bytes:
    return os.fsencode(os.path.realpath(os.fsdecode(p)))


def look_path(name: bytes, env: dict[bytes, bytes], cwd: bytes) -> tuple[bytes | None, bool]:
    """Go's exec.LookPath: the first executable non-directory hit along PATH.
    Returns (path, relative) where relative says the hit came through a relative
    or empty entry (Go then refuses it)."""
    path = env.get(b"PATH")
    if not path:
        return None, False
    for entry in path.split(b":"):
        relative = not entry.startswith(b"/")
        base = entry if entry else b"."
        cand = os.path.join(base, name)
        full = cand if not relative else os.path.join(cwd, cand)
        try:
            st = os.stat(full)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode) or not (st.st_mode & 0o111):
            continue
        return full, relative
    return None, False


# Clauses switched off by the self-test only, one at a time, to show that each
# refusal control fails when its own clause is gone. Never set elsewhere.
DISABLED_CLAUSES: set = set()


def _refuse(clause: str, message: str) -> None:
    if clause in DISABLED_CLAUSES:
        return
    raise Refusal(clause, message)


def safe4_check(root: Root, tools: Tools, env: dict[bytes, bytes], cwd: bytes, *, allow_fzf=False) -> None:
    """Refuse a class-S run unless: PATH, HOME and TMPDIR are present, non-empty
    and (HOME, TMPDIR) absolute inside the run root; the working directory lies
    in the root; every PATH entry lies in the root or is one of the pinned tool
    directories; every clipboard tool resolves inside the root or not at all;
    fzf to a substitute, to nothing or (pty tests) to the pinned fzf; age to the
    pinned package, a substitute or nothing; the other location variables lie
    in the root; DISPLAY and WAYLAND_DISPLAY are unset or made up; no session
    variable is present. Each refusal names its clause."""
    rootb = root.b
    if not _inside(_real(cwd), rootb):
        _refuse("cwd", "SAFE-4: the working directory %r lies outside the run root" % cwd)
    for var in (b"PATH", b"HOME", b"TMPDIR"):
        if not env.get(var):
            _refuse("missing:" + var.decode(), "SAFE-4: %s is absent or empty in a class-S run" % var.decode())
    for var in (b"HOME", b"TMPDIR"):
        if env.get(var) and not env[var].startswith(b"/"):
            _refuse("relative:" + var.decode(), "SAFE-4: %s=%r is relative" % (var.decode(), env[var]))
    allowed_dirs = [_real(os.fsencode(tools.age_dir))]
    if allow_fzf and tools.fzf_dir:
        allowed_dirs.append(_real(os.fsencode(tools.fzf_dir)))
    for entry in (env[b"PATH"].split(b":") if env.get(b"PATH") else []):
        full = entry if entry.startswith(b"/") else os.path.join(cwd, entry or b".")
        real = _real(full)
        if not (_inside(real, rootb) or real in allowed_dirs):
            _refuse("path-entry", "SAFE-4: PATH entry %r lies outside the run root and the pinned tool directories" % entry)
    for name in CLIPBOARD_TOOLS:
        hit, _ = look_path(name.encode(), env, cwd)
        if hit is not None and not _inside(_real(hit), rootb):
            _refuse("clipboard-tool", "SAFE-4: clipboard tool %s resolves to %r outside the run root" % (name, hit))
    hit, _ = look_path(b"fzf", env, cwd)
    if hit is not None:
        real = _real(hit)
        if not (_inside(real, rootb) or (allow_fzf and tools.fzf_dir and _inside(real, _real(os.fsencode(tools.fzf_dir))))):
            _refuse("fzf", "SAFE-4: fzf resolves to %r" % hit)
    for name in (b"age", b"age-keygen"):
        hit, _ = look_path(name, env, cwd)
        if hit is not None:
            real = _real(hit)
            if not (_inside(real, rootb) or os.path.dirname(real) == _real(os.fsencode(tools.age_dir))):
                _refuse("age", "SAFE-4: %s resolves to %r" % (name.decode(), hit))
    for var in PATH_VARS:
        value = env.get(var)
        if value is None:
            continue
        full = value if value.startswith(b"/") else os.path.join(cwd, value)
        if not _inside(_real(full), rootb):
            _refuse("location:" + var.decode(), "SAFE-4: %s=%r lies outside the run root" % (var.decode(), value))
    if env.get(b"DISPLAY") not in (None, b"", FAKE_DISPLAY):
        _refuse("display", "SAFE-4: DISPLAY=%r is not the made-up value" % env.get(b"DISPLAY"))
    if env.get(b"WAYLAND_DISPLAY") not in (None, b"", FAKE_WAYLAND, b"wayland-0"):
        _refuse("wayland", "SAFE-4: WAYLAND_DISPLAY=%r is not a made-up value" % env.get(b"WAYLAND_DISPLAY"))
    if env.get(b"WAYLAND_DISPLAY") == b"wayland-0" and not _inside(_real(env.get(b"XDG_RUNTIME_DIR", b"/")), rootb):
        _refuse("wayland", "SAFE-4: WAYLAND_DISPLAY=wayland-0 needs XDG_RUNTIME_DIR inside the run root")
    for var in env:
        if var.startswith(b"SSH_") or var in (b"DBUS_SESSION_BUS_ADDRESS", b"XAUTHORITY"):
            _refuse("session-var", "SAFE-4: session variable %s present" % var.decode())


# ------------------------------------------------------------------- SAFE-9

# One list for both checks: this one and test/class-i/lib.sh.
_LIST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "safe9-host-paths.txt")
try:
    with open(_LIST) as _f:
        HOST_PATHS = tuple(line.strip() for line in _f if line.strip())
except OSError:
    HOST_PATHS = ()
# Entries without which the list cannot vouch for isolation.
ESSENTIAL = ("/home", "/root", "/run/user", "/run/current-system", "/usr/bin", "/tmp/.X11-unix")

_safe9_passed_in = None  # the process id that passed SAFE-9


def safe9_check(extra: tuple[str, ...] = (), paths: tuple[str, ...] | None = None) -> None:
    """Class I: refuse unless the host's homes, session sockets and tool
    directories are unreachable from here (inside a sandboxed Nix build).
    An empty list, or one without an essential entry, is a refusal. On
    success the pass is recorded for this process only."""
    global _safe9_passed_in
    paths = HOST_PATHS if paths is None else paths
    if not paths:
        raise Refusal("safe9-list", "SAFE-9: the host path list is empty or missing")
    for e in ESSENTIAL:
        if e not in paths:
            raise Refusal("safe9-list", "SAFE-9: the host path list lacks %s" % e)
    for p in tuple(paths) + tuple(extra):
        if os.path.lexists(p):
            raise Refusal("safe9-reachable", "SAFE-9: %s is reachable; this is not an isolated build" % p)
    if paths is HOST_PATHS and not extra:
        _safe9_passed_in = os.getpid()


def safe9_passed() -> bool:
    return _safe9_passed_in == os.getpid()


def require_class_i(what: str) -> None:
    if not safe9_passed():
        raise Refusal("class-i", "SAFE-3: %s needs a class-I run that passed SAFE-9 in this process" % what)
