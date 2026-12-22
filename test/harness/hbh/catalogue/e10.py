"""E10 at substitute level: every row of the clipboard selection table,
with the three variables and the socket of D3, decided separately for the
reader (save) and the writer (reveal); every tool's arguments, environment
and stdio; and each condition of D15 a test can stage. The expected choice
is restated here from the text of D3 and D15, not taken from the code.

D15's ownership condition (a directory another user owns) cannot be staged
by a non-root run; it is shown on the pure decision (E1). TMPDIR unset is
refused by SAFE-4 in class S. The cleaner's clear (where D15 never applies)
is E8's (lifecycle.py, c12-backend-*)."""

import os
import subprocess

from . import scenario
from ..core import Call
from .. import expect as E
from .. import procs
from .tools import READ_ARGS, WRITE_ARGS

AGE = ("age", "age-keygen")
NAMES = {"read": ("pbpaste", "wl-paste", "xclip", "xsel"), "write": ("pbcopy", "wl-copy", "xclip", "xsel")}


def choice(role, present, wayland_display, display, socket, side):
    """D3: the baseline order (pb, wl, xclip, xsel), except that the port
    uses the X11 tool (xclip, else xsel) when the wl tool and an X11 tool are
    both available, WAYLAND_DISPLAY is unset or empty, DISPLAY is non-empty
    and no wayland-0 socket exists; pb keeps first priority."""
    names = NAMES[role]
    have = [n in present for n in names]
    order = [n for n, ok in zip(names, have) if ok]
    if not order:
        return None
    if side == "baseline" or have[0]:
        return order[0]
    x11 = "xclip" if have[2] else ("xsel" if have[3] else None)
    if have[1] and x11 and not wayland_display and display and not socket:
        return x11
    return order[0]


def make_socket(ctx, d):
    """A real Unix socket named wayland-0 in d, bound by a short-lived helper
    from inside d (a socket path under the run root may exceed sun_path)."""
    p = procs.start([ctx.tools.python, "-I", "-c",
                     "import socket; s = socket.socket(socket.AF_UNIX); s.bind('wayland-0'); s.close()"],
                    cwd=d, env={}, stdin=subprocess.DEVNULL)
    try:
        p.wait(timeout=30)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    if p.returncode != 0:
        raise RuntimeError("the helper that binds wayland-0 ended with status %d" % p.returncode)


STATES = {None: "unset", "": "empty", "hb-fake-wayland": "set", ":1999": "set"}  # made-up values (SAFE-4)


def d3_row(tools_label, present, wd, disp, sock):
    def setup(ctx):
        ctx.standard_store(names=(b"alpha",))
        ctx.clipboard(ctx.canary)
        if sock:
            make_socket(ctx, ctx.path("run"))

    env = {"WAYLAND_DISPLAY": wd, "DISPLAY": disp}

    def calls(ctx):
        return [Call([b"-s"], stdin=b"saved\n", subst=present + AGE, env=env),
                Call([b"--timeout=0", b"alpha"], subst=present + AGE, env=env)]

    def expect(ctx, obs):
        flags = (bool(wd), bool(disp), sock)
        for i, (o, role) in enumerate(zip(obs, ("read", "write"))):
            E.exit_ok(ctx, o, i)
            want = choice(role, present, *flags, side=ctx.side)
            kids = [c for c in o["children"] if c["tool"] not in AGE]
            if [k["tool"] for k in kids] != [want]:
                ctx.fail("call %d (%s): tools %r, expected %s" % (i, role, [k["tool"] for k in kids], want))
                continue
            k = kids[0]
            args = (READ_ARGS if role == "read" else WRITE_ARGS)[want]
            io = ("null", "fifo", "binary-stderr") if role == "read" else ("fifo", "binary-stdout", "binary-stderr")
            if k["args"] != args or (k["stdin"], k["stdout"], k["stderr"]) != io or k["extra_fds"]:
                ctx.fail("call %d: %s args %r stdio %r extra %r" % (i, want, k["args"],
                                                                   (k["stdin"], k["stdout"], k["stderr"]), k["extra_fds"]))
            if (k["session"], k["pgroup"]) != ("binary", "binary"):
                ctx.fail("call %d: %s session %s group %s" % (i, want, k["session"], k["pgroup"]))
            d15 = ctx.side == "port" and role == "write" and want == "wl-copy"
            if k["env_delta"] != (["~TMPDIR"] if d15 else []):
                ctx.fail("call %d: %s environment %r" % (i, want, k["env_delta"]))
        E.records(ctx, obs[0], {b"alpha": ctx.value(b"alpha"), b"saved": ctx.canary}, 0)
        E.clipboard(ctx, obs[1], ctx.value(b"alpha"), 1)

    name = "e10-d3-%s-wd-%s-display-%s-%s" % (tools_label, STATES[wd], STATES[disp], "socket" if sock else "nosocket")
    scenario(name, setup=setup, calls=calls, expect=expect, tags=("E10", "D3"))


BOTH = [
    ("wl-xclip", ("wl-copy", "wl-paste", "xclip")),
    ("wl-xsel", ("wl-copy", "wl-paste", "xsel")),
    ("wl-xclip-xsel", ("wl-copy", "wl-paste", "xclip", "xsel")),
    ("reader-wl-xclip-writer-xclip", ("wl-paste", "xclip")),
    ("reader-xsel-writer-wl-xsel", ("wl-copy", "xsel")),
]
ONE = [
    ("wl-only", ("wl-copy", "wl-paste")),
    ("xclip-only", ("xclip",)),
    ("pb-wl-xclip", ("pbcopy", "pbpaste", "wl-copy", "wl-paste", "xclip")),
]

for label, present in BOTH:
    for wd in (None, "", "hb-fake-wayland"):
        for disp in (None, "", ":1999"):
            for sock in (False, True):
                d3_row(label, present, wd, disp, sock)
for label, present in ONE:
    # The state in which D3 would apply if the tools allowed it.
    d3_row(label, present, None, ":1999", False)


# ------------------------------------------------------------ D15

def d15_row(label, applies, env=None, prepare=None, value=None):
    """wl-copy writing a secret: TMPDIR is the runtime directory exactly when
    it is an absolute path to a directory the user owns and can write, the
    secret is non-empty, and the tool is wl-copy (never the reader)."""
    def setup(ctx):
        ctx.make_store(ctx.ident.file_bytes)
        ctx.secret(b"alpha", ctx.value(b"alpha") if value is None else value, "Fixt0001")
        ctx.clipboard(ctx.canary)
        if prepare:
            prepare(ctx)

    def calls(ctx):
        e = env(ctx) if callable(env) else (env or {})
        return [Call([b"-s"], stdin=b"saved\n", subst=("wl-copy", "wl-paste") + AGE, env=e),
                Call([b"--timeout=0", b"alpha"], subst=("wl-copy", "wl-paste") + AGE, env=e)]

    def expect(ctx, obs):
        r, w = obs
        E.exit_ok(ctx, r, 0)
        E.exit_ok(ctx, w, 1)
        reader = [c for c in r["children"] if c["tool"] == "wl-paste"]
        writer = [c for c in w["children"] if c["tool"] == "wl-copy"]
        if len(reader) != 1 or reader[0]["env_delta"] != []:
            ctx.fail("wl-paste environment %r (D15 is for the writer only)" % [c["env_delta"] for c in reader])
        want = ["~TMPDIR"] if (applies and ctx.side == "port") else []
        if len(writer) != 1 or writer[0]["env_delta"] != want:
            ctx.fail("wl-copy environment %r, expected %r" % ([c["env_delta"] for c in writer], want))
        E.clipboard(ctx, w, ctx.value(b"alpha") if value is None else value, 1)

    scenario("e10-d15-" + label, setup=setup, calls=calls, expect=expect, tags=("E10", "D15"))


def mkdir_runtime(ctx, name, mode=0o700):
    p = ctx.path(name)
    os.makedirs(p, exist_ok=True)
    os.chmod(p, mode)
    return p


d15_row("runtime-owned-writable", True)
d15_row("runtime-unset", False, env={"XDG_RUNTIME_DIR": None})
d15_row("runtime-empty", False, env={"XDG_RUNTIME_DIR": ""})
d15_row("runtime-relative", False, env={"XDG_RUNTIME_DIR": "rundir"},
        prepare=lambda ctx: mkdir_runtime(ctx, "cwd/rundir"))
d15_row("runtime-missing", False, env=lambda ctx: {"XDG_RUNTIME_DIR": ctx.path("nowhere")})
d15_row("runtime-a-file", False, env=lambda ctx: {"XDG_RUNTIME_DIR": ctx.path("runfile")},
        prepare=lambda ctx: ctx.write(ctx.path("runfile"), b""))
d15_row("runtime-not-writable", False, env=lambda ctx: {"XDG_RUNTIME_DIR": ctx.path("run-ro")},
        prepare=lambda ctx: mkdir_runtime(ctx, "run-ro", 0o500))
d15_row("runtime-link-to-own-dir", True, env=lambda ctx: {"XDG_RUNTIME_DIR": ctx.path("run-link")},
        prepare=lambda ctx: os.symlink(ctx.path("run"), ctx.path("run-link")))
